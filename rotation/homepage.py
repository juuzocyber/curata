"""Immutable Curata homepage releases served by the existing catalog HTTP router."""

from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

from discovery import TMDB_ATTRIBUTION

from .store import MEDIA_TYPES, SLUG, RotationError, Row, Store, validate_schedule, validate_snapshot

ADDON = "dev.curata.homepage"
SHELF_CHANGE_HELD = (
    "Curata held a shelf name, theme or identity change because clients may still have the previous shelf cached."
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS home_profiles (
    profile TEXT PRIMARY KEY, target TEXT UNIQUE, origin TEXT, active INTEGER, previous INTEGER,
    remote_release INTEGER, sync_enabled INTEGER NOT NULL DEFAULT 0, updated INTEGER
);
CREATE TABLE IF NOT EXISTS home_links (
    profile TEXT NOT NULL REFERENCES home_profiles(profile), scope TEXT NOT NULL,
    digest BLOB UNIQUE, sealed BLOB, PRIMARY KEY(profile,scope)
);
CREATE TABLE IF NOT EXISTS home_releases (
    id INTEGER PRIMARY KEY, profile TEXT NOT NULL REFERENCES home_profiles(profile),
    revision INTEGER NOT NULL, created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS home_groups (
    id INTEGER PRIMARY KEY, profile TEXT NOT NULL REFERENCES home_profiles(profile), key TEXT NOT NULL,
    details TEXT NOT NULL, signature TEXT NOT NULL, history TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS home_catalogs (
    group_id INTEGER NOT NULL REFERENCES home_groups(id), position INTEGER NOT NULL,
    key TEXT NOT NULL, kind TEXT NOT NULL, mode TEXT NOT NULL, name TEXT NOT NULL, metas TEXT NOT NULL,
    PRIMARY KEY (group_id,key), UNIQUE (group_id,position)
);
CREATE INDEX IF NOT EXISTS home_catalog_key ON home_catalogs(key,kind);
CREATE TABLE IF NOT EXISTS home_release_groups (
    release INTEGER NOT NULL REFERENCES home_releases(id), position INTEGER NOT NULL,
    group_id INTEGER NOT NULL REFERENCES home_groups(id),
    PRIMARY KEY (release,position), UNIQUE(release,group_id)
);
CREATE INDEX IF NOT EXISTS home_released_group ON home_release_groups(group_id);
CREATE TABLE IF NOT EXISTS home_schedule (
    profile TEXT NOT NULL REFERENCES home_profiles(profile), key TEXT NOT NULL,
    current_group INTEGER NOT NULL REFERENCES home_groups(id), due INTEGER,
    prepared_group INTEGER REFERENCES home_groups(id), retry_at INTEGER NOT NULL DEFAULT 0, error TEXT,
    PRIMARY KEY (profile,key)
);
CREATE TABLE IF NOT EXISTS home_batches (
    id INTEGER PRIMARY KEY, profile TEXT NOT NULL REFERENCES home_profiles(profile),
    mode TEXT NOT NULL, previous_snapshot INTEGER, next_snapshot INTEGER NOT NULL,
    status TEXT NOT NULL, base_version INTEGER, before_digest TEXT, after_digest TEXT, saved_version INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS home_open_batch ON home_batches(profile)
    WHERE status IN ('ready','sending','blocked');
-- A switch is part of the ordinary publication journal. Keep the staged feed separate
-- from the live link until the remote write is verified. Retain only a receipt after.
CREATE TABLE IF NOT EXISTS home_switches (
    batch INTEGER PRIMARY KEY REFERENCES home_batches(id),
    previous_target TEXT NOT NULL, previous_origin TEXT NOT NULL, previous_digest TEXT,
    target TEXT NOT NULL, origin TEXT NOT NULL, digest BLOB UNIQUE, sealed BLOB
);
CREATE UNIQUE INDEX IF NOT EXISTS home_switch_target ON home_switches(target) WHERE digest IS NOT NULL;
CREATE INDEX IF NOT EXISTS home_last_switch ON home_batches(profile,id)
    WHERE mode='switch' AND status='published';
"""


def serialize(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def addon_id(profile):
    return f"{ADDON}.{profile}"


def catalog_id(profile, key, kind):
    namespace = re.sub(r"[^a-z0-9]", "_", addon_id(profile))
    return f"custom.{namespace}.{kind}.{key.replace('-', '_')}"


def display_meta(item):
    poster = item.pop("previewPoster", None) or item.get("poster", "")
    return item | {"poster": poster, "year": item.get("releaseInfo", "")}


class HomepageStore(Store):
    def __init__(self, path, *, hold_shelf_changes=False):
        super().__init__(path)
        self.hold_shelf_changes = hold_shelf_changes
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        with self.db(write=True) as db:
            columns = {row["name"] for row in db.execute("PRAGMA table_info(home_profiles)")}
            if "remote_release" not in columns:
                db.execute("ALTER TABLE home_profiles ADD COLUMN remote_release INTEGER")
                db.execute("ALTER TABLE home_profiles ADD COLUMN sync_enabled INTEGER NOT NULL DEFAULT 0")
                db.execute("ALTER TABLE home_profiles ADD COLUMN updated INTEGER")
                db.execute("UPDATE home_profiles SET remote_release=active,sync_enabled=1 WHERE target IS NOT NULL")
                db.execute("UPDATE home_profiles SET updated=(SELECT created FROM home_releases WHERE id=active)")

    def link(self, profile, scope):
        with self.db() as db:
            return db.execute("SELECT sealed FROM home_links WHERE profile=? AND scope=?", (profile, scope)).fetchone()

    def save_link(self, profile, scope, digest, sealed):
        with self.db(write=True) as db:
            db.execute("INSERT OR IGNORE INTO home_profiles(profile) VALUES (?)", (profile,))
            db.execute("INSERT OR IGNORE INTO home_links VALUES (?,?,?,?)", (profile, scope, digest, sealed))
            return db.execute("SELECT sealed FROM home_links WHERE profile=? AND scope=?", (profile, scope)).fetchone()[0]

    def linked_profile(self, scope, digest):
        with self.db() as db:
            row = db.execute("SELECT profile FROM home_links WHERE scope=? AND digest=?", (scope, digest)).fetchone()
            return row[0] if row else None

    def staged_profile(self, digest, group):
        """Only the release sent to the candidate can be read during verification."""
        with self.db() as db:
            row = db.execute("""SELECT b.profile FROM home_switches s JOIN home_batches b ON b.id=s.batch
                JOIN home_release_groups g ON g.release=b.next_snapshot
                WHERE s.digest=? AND b.mode='switch' AND b.status IN ('sending','blocked') AND g.group_id=?""",
                             (digest, group)).fetchone()
            return row[0] if row else None

    def pending_switch(self, profile):
        with self.db() as db:
            return db.execute("""SELECT s.* FROM home_switches s JOIN home_batches b ON s.batch=b.id
                WHERE b.profile=? AND b.mode='switch' AND b.status IN ('ready','sending','blocked')""",
                              (profile,)).fetchone()

    def prior_registration(self, profile, target):
        """Only the last verified handoff from this destination can prove its existing rows."""
        with self.db() as db:
            return db.execute("""SELECT s.previous_digest, b.previous_snapshot FROM home_switches s
                JOIN home_batches b ON b.id=s.batch
                WHERE b.profile=? AND b.status='published' AND s.previous_target=?
                ORDER BY b.id DESC LIMIT 1""", (profile, target)).fetchone()

    def disable_sync(self, profile):
        with self.db(write=True) as db:
            if self._batch(db, profile):
                raise RotationError("Resolve the pending publication before disconnecting AIOMetadata.")
            db.execute("UPDATE home_profiles SET sync_enabled=0 WHERE profile=?", (profile,))
            # A failed first write can have reserved a target and feed, but there is no
            # published homepage to transfer. Never do this for a pending or verified write.
            cleared = db.execute("""UPDATE home_profiles SET target=NULL,origin=NULL WHERE profile=?
                AND active IS NULL AND remote_release IS NULL AND NOT EXISTS
                (SELECT 1 FROM home_batches WHERE profile=? AND status='published')""", (profile, profile))
            if cleared.rowcount:
                db.execute("DELETE FROM home_links WHERE profile=? AND scope='s'", (profile,))

    def revoke_feed(self, profile):
        """Offline only. Retain the remote binding for the next verified, explicit synchronization."""
        with self.worker_lock(), self.db(write=True) as db:
            if self._batch(db, profile):
                raise RotationError("Resolve the pending publication before revoking the feed.")
            binding = self._profile(db, profile)
            if not binding or not binding["origin"]:
                raise RotationError("No published feed was found for this owner.")
            if urlsplit(binding["origin"]).path != "/s":
                raise RotationError("This feed uses a legacy direct address. Keep the catalog listener isolated.")
            db.execute("PRAGMA secure_delete=ON")
            deleted = db.execute("DELETE FROM home_links WHERE profile=? AND scope='s'", (profile,))
            if deleted.rowcount != 1:
                raise RotationError("No private feed link is currently stored.")
            db.execute("UPDATE home_profiles SET sync_enabled=0 WHERE profile=?", (profile,))

    def discard_preparations(self, profile):
        """Forget unpublished choices after a tracker change. Preserve releases, exposure and due times."""
        with self.worker_lock(), self.db(write=True) as db:
            if self._batch(db, profile):
                raise RotationError("Resolve the pending publication before changing trackers.")
            db.execute("""UPDATE home_schedule SET prepared_group=NULL, retry_at=0, error=NULL
                          WHERE profile=?""", (profile,))

    @staticmethod
    def _profile(db, profile):
        return db.execute("SELECT * FROM home_profiles WHERE profile=?", (profile,)).fetchone()

    @staticmethod
    def _batch(db, profile):
        return db.execute("""SELECT * FROM home_batches WHERE profile=?
            AND status IN ('ready','sending','blocked')""", (profile,)).fetchone()

    def open_batch(self, profile):
        with self.db() as db:
            return self._batch(db, profile)

    @staticmethod
    def _groups(db, release):
        return db.execute("""SELECT g.* FROM home_release_groups r JOIN home_groups g ON g.id=r.group_id
            WHERE r.release=? ORDER BY r.position""", (release,)).fetchall()

    @staticmethod
    def _rows(db, group):
        return db.execute("SELECT * FROM home_catalogs WHERE group_id=? ORDER BY position", (group,)).fetchall()

    @staticmethod
    def _themes(generation, history):
        return {row["row_key"]: (row["recipe_id"], row["params"], row["title"]) for row in history
                if row["generation"] == generation}

    @classmethod
    def _shelf_definitions(cls, db, groups):
        definitions = {}
        for group_id in groups:
            group = db.execute("SELECT details,history FROM home_groups WHERE id=?", (group_id,)).fetchone()
            generation = json.loads(group["details"])["generation"]
            themes = cls._themes(generation, json.loads(group["history"]))
            for row in db.execute("SELECT kind,key,name FROM home_catalogs WHERE group_id=?", (group_id,)):
                definitions[row["kind"], row["key"]] = (row["name"], themes.get(row["key"]))
        return definitions

    def _changes_existing_shelf(self, db, current, following):
        if not self.hold_shelf_changes:
            return False
        previous = self._shelf_definitions(db, current)
        future = self._shelf_definitions(db, following)
        return any(future.get(key) != definition for key, definition in previous.items())

    def _rotation_held(self, db, schedule):
        prepared = schedule["prepared_group"]
        return prepared is not None and self._changes_existing_shelf(db, [schedule["current_group"]], [prepared])

    def _group(self, db, profile, group, configuration, reusable=None):
        key = group["id"]
        if not re.fullmatch(SLUG, key) or not group["rows"]:
            raise RotationError("Every published group needs a valid identity and at least one catalog.")
        options = configuration["settings"]
        interval = round(options["hours"] * 3600) if options["policy"] == "interval" else None
        validate_schedule(options["policy"], interval)
        headers = {name: group[name] for name in ("id", "name", "policy", "hours", "generation")}
        if group.get("standalone"):
            headers["standalone"] = True
        if group.get("ai"):
            headers["ai"] = group["ai"]
        if group.get("notices"):
            headers["notices"] = group["notices"]
        if group.get("explanations"):
            headers["explanations"] = group["explanations"]
        if group.get("source"):
            headers["source"] = group["source"]          # P11.9: the release and library that generated it
        pins = [row["id"] for row in configuration.get("rows", ()) if row.get("position_pinned")]
        if pins:
            headers["position_pins"] = pins
        headers["interval"] = interval
        rows = group["rows"]
        payload = {row["id"]: {"name": row["name"], "metas": row["metas"]} for row in rows}
        if len(payload) != len(rows) or any(not re.fullmatch(SLUG, key) for key in payload):
            raise RotationError("Published catalogs need distinct valid identities.")
        validate_snapshot(tuple(Row(row["id"], row["type"], True) for row in rows), payload)
        # Planner diagnostics can change while the underlying catalog version stays identical.
        # Recipe parameters are part of the shelf definition, even with a custom display name.
        signature = sha256(serialize([{key: value for key, value in headers.items() if key not in {"ai", "explanations", "source"}}, rows,
                                      configuration]).encode()).hexdigest()
        generation = group["generation"]
        previous = (json.loads(reusable["details"]).get("source") or {}) if reusable else {}
        if (reusable and reusable["signature"] == signature
                and all(previous.get(k) == (headers.get("source") or {}).get(k)
                        for k in ("library", "retrieval", "page_selection", "tracker_revision"))
                and self._themes(generation, json.loads(reusable["history"])) == self._themes(generation, group["history"])):
            return reusable["id"]
        version = db.execute("INSERT INTO home_groups(profile,key,details,signature,history) VALUES (?,?,?,?,?)",
                             (profile, key, serialize(headers), signature, serialize(group["history"]))).lastrowid
        db.executemany("INSERT INTO home_catalogs VALUES (?,?,?,?,?,?,?)", (
            (version, i, row["id"], row["type"], row["mode"], row["name"], serialize(row["metas"]))
            for i, row in enumerate(rows)
        ))
        return version

    @staticmethod
    def _release(db, profile, revision, group_ids, now):
        release = db.execute("INSERT INTO home_releases(profile,revision,created) VALUES (?,?,?)",
                             (profile, revision, now)).lastrowid
        db.executemany("INSERT INTO home_release_groups VALUES (?,?,?)",
                       ((release, i, group_id) for i, group_id in enumerate(group_ids)))
        return release

    def create_batch(self, profile, mode, now, *, origin, revision=None, groups=(), group=None, expected=None,
                     switch=None):
        with self.db(write=True) as db:
            if self._batch(db, profile):
                raise RotationError("Resolve the pending publication before starting another.")
            db.execute("INSERT OR IGNORE INTO home_profiles(profile) VALUES (?)", (profile,))
            status = self._profile(db, profile)
            if mode == "switch":
                if (not switch or not status["target"] or switch["target"] == status["target"]
                        or switch["previous_target"] != status["target"] or status["sync_enabled"]
                        or not status["active"] or status["remote_release"] != status["active"]
                        or not origin.endswith("/s")
                        or status["origin"] not in (origin, origin[:-2] + "/profiles/" + profile)):
                    raise RotationError("The published homepage or its destination changed. Review the switch again.")
                self._check_target(db, profile, switch["target"])
            elif not origin or status["origin"] not in (None, origin):
                raise RotationError("This homepage is bound to a different catalog URL.")
            active = status["active"]
            if expected != active:
                raise RotationError("The published homepage changed. Refresh the workspace and review it again.")
            active_groups = self._groups(db, active)
            if mode == "publish":
                existing = {g["key"]: g for g in active_groups}
                ids = [self._group(db, profile, g, c, existing.get(g["id"])) for g, c in groups]
                if not ids:
                    raise RotationError("A published homepage needs at least one catalog.")
                following = self._release(db, profile, revision, ids, now)
            elif mode in {"sync", "switch"} and active is not None:
                following = active
            elif mode == "rollback":
                following = status["previous"]
                if following is None:
                    raise RotationError("There is no previous published homepage.")
            elif mode in {"rotate", "tick"}:
                revision = db.execute("SELECT revision FROM home_releases WHERE id=?", (active,)).fetchone()
                if revision is None:
                    raise RotationError("Publish a homepage before rotating it.")
                ready = db.execute("""
                    SELECT * FROM home_schedule WHERE profile=? AND prepared_group IS NOT NULL
                      AND ((?='tick' AND due<=?) OR (?='rotate' AND key=?))
                """, (profile, mode, now, mode, group)).fetchall()
                prepared = {row["key"]: row["prepared_group"] for row in ready if not self._rotation_held(db, row)}
                if not prepared:
                    if mode == "tick":
                        return None
                    if ready:
                        raise RotationError(SHELF_CHANGE_HELD)
                    raise RotationError("The selected group has no complete prepared rotation.")
                following = self._release(db, profile, revision[0],
                                          [prepared.get(g["key"], g["id"]) for g in active_groups], now)
            else:
                raise RotationError("Unknown homepage publication operation.")
            if (self.hold_shelf_changes and mode in {"publish", "rollback", "sync", "switch"}
                    and self._changes_existing_shelf(
                        db, [g["id"] for g in self._groups(db, status["remote_release"])],
                        [g["id"] for g in self._groups(db, following)])):
                raise RotationError(SHELF_CHANGE_HELD)
            batch = db.execute("""INSERT INTO home_batches(profile,mode,previous_snapshot,next_snapshot,status)
                VALUES (?,?,?,?,'ready')""", (profile, mode, active, following)).lastrowid
            if mode == "switch":
                db.execute("""INSERT INTO home_switches
                    (batch,previous_target,previous_origin,previous_digest,target,origin,digest,sealed)
                    VALUES (?,?,?,?,?,?,?,?)""", (batch, status["target"], status["origin"], switch["previous_digest"],
                                                  switch["target"], origin, switch["digest"], switch["sealed"]))
            else:
                db.execute("UPDATE home_profiles SET origin=? WHERE profile=?", (origin, profile))
            return self._batch(db, profile)

    @staticmethod
    def _check_target(db, profile, target):
        if (db.execute("SELECT 1 FROM home_profiles WHERE target=? AND profile<>?", (target, profile)).fetchone()
                or db.execute("""SELECT 1 FROM home_switches s JOIN home_batches b ON b.id=s.batch
                    WHERE s.target=? AND s.digest IS NOT NULL AND b.profile<>?""", (target, profile)).fetchone()):
            raise RotationError("This AIOMetadata configuration already belongs to another homepage.")

    @classmethod
    def _switch(cls, db, batch, status):
        staged = db.execute("SELECT * FROM home_switches WHERE batch=?", (batch["id"],)).fetchone()
        if (not staged or not staged["sealed"] or not staged["digest"]
                or status["target"] != staged["previous_target"] or status["origin"] != staged["previous_origin"]
                or status["sync_enabled"] or status["active"] != status["remote_release"]
                or status["active"] != batch["next_snapshot"] or batch["next_snapshot"] != batch["previous_snapshot"]):
            raise RotationError("The homepage changed while the switch was pending.")
        cls._check_target(db, batch["profile"], staged["target"])
        return staged

    def arm(self, batch, target, version, before, after):
        with self.db(write=True) as db:
            status = self._profile(db, batch["profile"])
            if batch["mode"] == "switch":
                if target != self._switch(db, batch, status)["target"]:
                    raise RotationError("This switch was prepared for another AIOMetadata configuration.")
            else:
                self._check_target(db, batch["profile"], target)
                if status["target"] not in (None, target):
                    raise RotationError("This homepage is bound to a different AIOMetadata configuration.")
                db.execute("UPDATE home_profiles SET target=? WHERE profile=?", (target, batch["profile"]))
            db.execute("""UPDATE home_batches SET status='sending',base_version=?,before_digest=?,after_digest=?,
                          saved_version=NULL WHERE id=?""", (version, before, after, batch["id"]))

    def binding(self, profile):
        with self.db() as db:
            return self._profile(db, profile)

    def mark(self, batch, status, saved_version=None):
        with self.db(write=True) as db:
            db.execute("UPDATE home_batches SET status=?,saved_version=? WHERE id=?", (status, saved_version, batch))
            if status == "failed":
                db.execute("DELETE FROM home_switches WHERE batch=? AND digest IS NOT NULL", (batch,))

    def finish(self, batch, saved_version, now):
        with self.db(write=True) as db:
            self._finish(db, batch, saved_version, now)

    def _finish(self, db, batch, saved_version, now):
        profile = batch["profile"]
        status = self._profile(db, profile)
        if status["active"] != batch["previous_snapshot"]:
            raise RotationError("The published homepage moved while verification was pending.")
        if batch["mode"] == "switch":
            if saved_version is None or batch["status"] not in {"sending", "blocked"}:
                raise RotationError("Verify the new AIOMetadata configuration before switching.")
            staged = self._switch(db, batch, status)
            # Replace the live capability and target in the same transaction as the
            # verified receipt. A crash can only leave the complete old or new state.
            db.execute("DELETE FROM home_links WHERE profile=? AND scope='s'", (profile,))
            db.execute("INSERT INTO home_links VALUES (?,'s',?,?)", (profile, staged["digest"], staged["sealed"]))
            db.execute("UPDATE home_profiles SET target=?,origin=? WHERE profile=?",
                       (staged["target"], staged["origin"], profile))
            db.execute("UPDATE home_switches SET digest=NULL,sealed=NULL WHERE batch=?", (batch["id"],))
        elif batch["mode"] != "sync":
            groups = self._groups(db, batch["next_snapshot"])
            existing = {item["key"]: item for item in db.execute("SELECT * FROM home_schedule WHERE profile=?", (profile,))}
            for group in groups:
                before = existing.pop(group["key"], None)
                if before and before["current_group"] == group["id"]:
                    continue
                interval = json.loads(group["details"])["interval"]
                db.execute("""INSERT OR REPLACE INTO home_schedule(profile,key,current_group,due)
                              VALUES (?,?,?,?)""",
                           (profile, group["key"], group["id"], now + interval if interval else None))
            db.executemany("DELETE FROM home_schedule WHERE profile=? AND key=?", ((profile, key) for key in existing))
            db.execute("UPDATE home_profiles SET active=?,previous=?,updated=? WHERE profile=?",
                       (batch["next_snapshot"], batch["previous_snapshot"], now, profile))
        if saved_version is not None:
            db.execute("UPDATE home_profiles SET remote_release=?,sync_enabled=1 WHERE profile=?", (batch["next_snapshot"], profile))
        db.execute("UPDATE home_batches SET status='published',saved_version=? WHERE id=?", (saved_version, batch["id"]))

    def rows_for_release(self, release):
        with self.db() as db:
            return [dict(row) for g in self._groups(db, release) for row in self._rows(db, g["id"])]

    def _display_group(self, db, group, due):
        card = json.loads(group["details"])
        notices = card.pop("notices", {})
        explanations = card.pop("explanations", {})
        pins = set(card.pop("position_pins", ()))
        return card | {
            "due": due, "rows": [{"id": row["key"], "type": row["kind"], "mode": row["mode"],
                                  "name": row["name"], "message": notices.get(row["key"], ""), "items": [display_meta(item)
                                                                 for item in json.loads(row["metas"])], "status": "snapshot"} |
                                 ({"explanation": explanations[row["key"]]} if row["key"] in explanations else {}) |
                                 ({"position_pinned": True} if row["key"] in pins else {})
                                 for row in self._rows(db, group["id"])],
        }

    def read(self, profile, *, cards=True):
        with self.db() as db:
            db.execute("BEGIN")
            owner = self._profile(db, profile)
            pending = self._batch(db, profile)
            state = {"release": None, "revision": None, "previous": None, "pending": pending["status"] if pending else None,
                     "groups": [], "prepared": [], "rotations": {}}
            if not owner or owner["active"] is None:
                return state
            release = owner["active"]
            revision = db.execute("SELECT revision FROM home_releases WHERE id=?", (release,)).fetchone()[0]
            schedule = {item["key"]: item for item in db.execute("SELECT * FROM home_schedule WHERE profile=?", (profile,))}
            for group in self._groups(db, release):
                item = schedule[group["key"]]
                if cards:
                    state["groups"].append(self._display_group(db, group, item["due"]))
                    if item["prepared_group"] is not None:
                        ready = db.execute("SELECT * FROM home_groups WHERE id=?", (item["prepared_group"],)).fetchone()
                        state["prepared"].append(self._display_group(db, ready, item["due"]))
                state["rotations"][group["key"]] = {"ready": item["prepared_group"] is not None, "error": item["error"],
                                                     "due": item["due"], "version": item["prepared_group"],
                                                     "policy": json.loads(group["details"])["policy"]}
                if self._rotation_held(db, item):
                    state["rotations"][group["key"]]["hold"] = SHELF_CHANGE_HELD
            return state | {"release": release, "revision": revision, "previous": owner["previous"],
                            "last_refresh": owner["updated"]}

    def history(self, release):
        with self.db() as db:
            return {g["key"]: json.loads(g["history"]) for g in self._groups(db, release)}

    def work(self, profile, now, *, force=False, group=None, include_peers=False):
        with self.db() as db:
            db.execute("BEGIN")
            owner = self._profile(db, profile)
            if not owner or owner["active"] is None or self._batch(db, profile):
                return None
            active = owner["active"]
            revision = db.execute("SELECT revision FROM home_releases WHERE id=?", (active,)).fetchone()[0]
            records = self._groups(db, active)
            histories = {g["key"]: json.loads(g["history"]) for g in records}
            schedule = {item["key"]: item for item in db.execute("SELECT * FROM home_schedule WHERE profile=?", (profile,))}
            selected = []
            visible, ready, ready_histories = {}, {}, {}
            for g in records:
                item = schedule[g["key"]]
                display = self._display_group(db, g, item["due"])
                if include_peers:
                    visible[g["key"]] = display
                    if item["prepared_group"] is not None and not self._rotation_held(db, item):
                        prepared = db.execute("SELECT * FROM home_groups WHERE id=? AND profile=?",
                                              (item["prepared_group"], profile)).fetchone()
                        ready[g["key"]] = self._display_group(db, prepared, item["due"])
                        ready_histories[g["key"]] = json.loads(prepared["history"])
                if display["policy"] == "static" or (group and group != g["key"]):
                    continue
                if item["prepared_group"] is None and (force or item["retry_at"] <= now):
                    selected.append((g["id"], display))
            peers = {"visible": visible, "ready": ready, "ready_histories": ready_histories} if include_peers else {}
            return {"revision": revision, "groups": selected, "histories": histories, **peers}

    def background_work(self, profile, now):
        with self.db() as db:
            db.execute("BEGIN")
            owner = self._profile(db, profile)
            if not owner or owner["active"] is None or self._batch(db, profile):
                return None
            schedule = db.execute("""SELECT s.*,json_extract(g.details,'$.policy') AS policy
                FROM home_schedule s JOIN home_groups g ON g.id=s.current_group WHERE s.profile=?""",
                                  (profile,)).fetchall()
            due = any(item["prepared_group"] is not None and item["due"] is not None and item["due"] <= now
                      and not self._rotation_held(db, item) for item in schedule)
            prepare = any(item["prepared_group"] is None and item["retry_at"] <= now and item["policy"] != "static"
                          for item in schedule)
            return owner["active"], due, prepare

    def record_preparation(self, profile, current, group, configuration, now, error=None):
        """Record the candidate and report whether it can inform the next group's preparation."""
        with self.db(write=True) as db:
            if not db.execute("""SELECT 1 FROM home_schedule WHERE profile=? AND current_group=?
                                 AND prepared_group IS NULL""", (profile, current)).fetchone():
                return False
            version = self._group(db, profile, group, configuration) if error is None else None
            db.execute("""UPDATE home_schedule SET prepared_group=?,error=?,retry_at=?
                          WHERE profile=? AND current_group=?""",
                       (version, error, now + 300 if error else 0, profile, current))
            return version is not None and not self._changes_existing_shelf(db, [current], [version])

    def manifest(self, profile):
        with self.db() as db:
            db.execute("BEGIN")
            status = self._profile(db, profile)
            rows = [row for g in self._groups(db, status["active"]) for row in self._rows(db, g["id"])] if status else []
        if not rows:
            return None
        return {"id": addon_id(profile), "version": "1.0.0", "name": "Curata", "description": TMDB_ATTRIBUTION,
                "resources": ["catalog"], "idPrefixes": ["tt", "tmdb:"],
                "types": [kind for kind in MEDIA_TYPES if any(row["kind"] == kind for row in rows)],
                "catalogs": [{"id": r["key"], "type": r["kind"], "name": r["name"],
                              "extra": [{"name": "skip", "isRequired": False}]} for r in rows]}

    def catalog(self, profile, key, version, media_type="movie"):
        with self.db() as db:
            if version is not None:
                # A switch grants access to the transferred release and subsequent
                # publications. A later explicit rollback grants that release again.
                row = db.execute("""SELECT c.metas FROM home_catalogs c JOIN home_groups g ON g.id=c.group_id
                    WHERE g.profile=? AND c.group_id=? AND c.key=? AND c.kind=?
                      AND EXISTS(SELECT 1 FROM home_release_groups r JOIN home_batches b ON b.next_snapshot=r.release
                                 WHERE r.group_id=c.group_id AND b.profile=g.profile
                                   AND b.status IN ('published','sending','blocked')
                                   AND b.id >= COALESCE((SELECT MAX(id) FROM home_batches
                                        WHERE profile=g.profile AND mode='switch' AND status='published'),0))""",
                                 (profile, version, key, media_type)).fetchone()
            else:
                row = db.execute("""SELECT c.metas FROM home_profiles p
                    JOIN home_release_groups r ON r.release=p.active JOIN home_catalogs c ON c.group_id=r.group_id
                    WHERE p.profile=? AND c.key=? AND c.kind=?""", (profile, key, media_type)).fetchone()
        if not row:
            return None
        metas = json.loads(row[0])
        for item in metas:
            item.pop("previewPoster", None)
        return metas
