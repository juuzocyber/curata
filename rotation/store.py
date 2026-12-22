from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import re
import sqlite3


ADDON_ID = "dev.catalogdiscovery.p1"
SLUG = r"[a-z0-9][a-z0-9-]{0,63}"
IMDB_ID = re.compile(r"tt[0-9]{7,12}\Z")
TMDB_ID = re.compile(r"tmdb:[1-9][0-9]{0,14}\Z")
MEDIA_TYPES = ("movie", "series")
LOGGER = logging.getLogger(__name__)


class RotationError(Exception):
    pass


class Busy(RotationError):
    pass


@dataclass(frozen=True)
class Row:
    key: str
    type: str = "movie"
    allow_tmdb_ids: bool = False


@dataclass(frozen=True)
class Recipe:
    key: str
    policy: str
    rows: tuple[Row, ...]
    interval: int | None = None


def managed_id(key: str, media_type: str = "movie") -> str:
    if media_type not in MEDIA_TYPES:
        raise RotationError("Unsupported catalog media type.")
    return f"custom.{ADDON_ID.replace('.', '_')}.{media_type}.{key.replace('-', '_')}"


def validate_schedule(policy, interval):
    if (policy not in {"static", "interval", "manual"}
            or (policy == "interval" and (type(interval) is not int or interval < 1))
            or (policy != "interval" and interval is not None)):
        raise RotationError("Interval policies require positive seconds. Static and manual policies have no interval.")


def validate_snapshot(rows: tuple[Row, ...], payload: dict) -> str:
    if not isinstance(payload, dict) or set(payload) != {row.key for row in rows}:
        raise RotationError("Snapshot must contain every group row exactly once.")
    for row in rows:
        value = payload[row.key]
        if not isinstance(value, dict) or set(value) != {"name", "metas"}:
            raise RotationError(f"Invalid snapshot row {row.key}.")
        name, items = value["name"], value["metas"]
        if not isinstance(name, str) or not name.strip() or not isinstance(items, list) or not items:
            raise RotationError(f"Snapshot row {row.key} requires a name and at least one item.")
        seen = set()
        for item in items:
            item_id = item.get("id") if isinstance(item, dict) else None
            if (
                not isinstance(item, dict)
                or row.type not in MEDIA_TYPES
                or item.get("type") != row.type
                or not isinstance(item_id, str)
                or not (IMDB_ID.fullmatch(item_id) or (row.allow_tmdb_ids is True and TMDB_ID.fullmatch(item_id)))
                or item_id in seen
                or not isinstance(item.get("name"), str)
                or not item["name"].strip()
            ):
                raise RotationError(f"Snapshot row {row.key} contains an invalid or duplicate {row.type} item.")
            seen.add(item_id)
    return json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    key TEXT PRIMARY KEY,
    target TEXT UNIQUE,
    manifest_description TEXT,
    prepared_only INTEGER NOT NULL DEFAULT 0 CHECK (prepared_only IN (0, 1)),
    synced INTEGER NOT NULL DEFAULT 0 CHECK (synced IN (0, 1))
);
CREATE TABLE IF NOT EXISTS catalog_groups (
    id INTEGER PRIMARY KEY,
    profile TEXT NOT NULL REFERENCES profiles(key),
    key TEXT NOT NULL,
    UNIQUE (profile, key),
    UNIQUE (profile, id)
);
CREATE TABLE IF NOT EXISTS catalog_rows (
    profile TEXT NOT NULL,
    group_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    position INTEGER NOT NULL,
    media_type TEXT NOT NULL DEFAULT 'movie' CHECK (media_type IN ('movie', 'series')),
    allow_tmdb_ids INTEGER NOT NULL DEFAULT 0 CHECK (allow_tmdb_ids IN (0, 1)),
    PRIMARY KEY (profile, key),
    FOREIGN KEY (profile, group_id) REFERENCES catalog_groups(profile, id)
);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES catalog_groups(id),
    generation INTEGER NOT NULL,
    payload TEXT NOT NULL CHECK (json_valid(payload)),
    created_at INTEGER NOT NULL,
    UNIQUE (group_id, id)
);
CREATE TRIGGER IF NOT EXISTS snapshots_no_update BEFORE UPDATE ON snapshots
BEGIN SELECT RAISE(ABORT, 'snapshots are immutable'); END;
CREATE TRIGGER IF NOT EXISTS snapshots_no_delete BEFORE DELETE ON snapshots
BEGIN SELECT RAISE(ABORT, 'snapshots are immutable'); END;
CREATE TABLE IF NOT EXISTS prepared_snapshots (
    group_id INTEGER PRIMARY KEY REFERENCES catalog_groups(id),
    previous_snapshot INTEGER NOT NULL,
    payload TEXT NOT NULL CHECK (json_valid(payload)),
    prepared_at INTEGER NOT NULL,
    FOREIGN KEY (group_id, previous_snapshot) REFERENCES snapshots(group_id, id)
);
CREATE TABLE IF NOT EXISTS rotation_schedules (
    group_id INTEGER PRIMARY KEY REFERENCES catalog_groups(id),
    policy TEXT NOT NULL CHECK (policy IN ('static', 'interval', 'manual')),
    interval_seconds INTEGER,
    next_due_at INTEGER,
    CHECK ((policy = 'interval' AND interval_seconds IS NOT NULL AND interval_seconds > 0)
        OR (policy != 'interval' AND interval_seconds IS NULL AND next_due_at IS NULL))
);
CREATE TABLE IF NOT EXISTS group_publication (
    group_id INTEGER PRIMARY KEY REFERENCES catalog_groups(id),
    active_snapshot INTEGER NOT NULL,
    published_at INTEGER NOT NULL,
    FOREIGN KEY (group_id, active_snapshot) REFERENCES snapshots(group_id, id)
);
CREATE TABLE IF NOT EXISTS publication_batches (
    id INTEGER PRIMARY KEY,
    profile TEXT NOT NULL REFERENCES profiles(key),
    mode TEXT NOT NULL CHECK (mode IN ('sync', 'rotate')),
    status TEXT NOT NULL CHECK (status IN ('ready', 'sending', 'blocked', 'failed', 'published')),
    created_at INTEGER NOT NULL,
    base_version INTEGER,
    before_digest TEXT,
    after_digest TEXT,
    saved_version INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_batch ON publication_batches(profile)
    WHERE status IN ('ready', 'sending', 'blocked');
CREATE TABLE IF NOT EXISTS publication_entries (
    batch_id INTEGER NOT NULL REFERENCES publication_batches(id),
    group_id INTEGER NOT NULL REFERENCES catalog_groups(id),
    previous_snapshot INTEGER NOT NULL,
    next_snapshot INTEGER NOT NULL,
    PRIMARY KEY (batch_id, group_id),
    FOREIGN KEY (group_id, previous_snapshot) REFERENCES snapshots(group_id, id),
    FOREIGN KEY (group_id, next_snapshot) REFERENCES snapshots(group_id, id)
);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()

    @contextmanager
    def db(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db
        finally:
            db.close()

    @contextmanager
    def worker_lock(self):
        # A different SQLite file serializes workers across processes while
        # allowing the HTTP database to remain readable during remote calls.
        lock = sqlite3.connect(f"{self.path}.worker-lock", timeout=0)
        try:
            try:
                lock.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as error:
                if error.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                    raise
                raise Busy("Another publication worker holds the lock.") from None
            yield
        finally:
            lock.close()

    def _initialize(self):
        with self.db() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA)
        with self.db(write=True) as db:
            profiles = {column["name"] for column in db.execute("PRAGMA table_info(profiles)")}
            if "manifest_description" not in profiles:
                db.execute("ALTER TABLE profiles ADD COLUMN manifest_description TEXT")
            if "prepared_only" not in profiles:
                db.execute("ALTER TABLE profiles ADD COLUMN prepared_only INTEGER NOT NULL DEFAULT 0 CHECK (prepared_only IN (0, 1))")
            columns = {column["name"] for column in db.execute("PRAGMA table_info(catalog_rows)")}
            if "media_type" not in columns:
                db.execute("""ALTER TABLE catalog_rows ADD COLUMN media_type TEXT NOT NULL
                    DEFAULT 'movie' CHECK (media_type IN ('movie', 'series'))""")
            if "allow_tmdb_ids" not in columns:
                db.execute("""ALTER TABLE catalog_rows ADD COLUMN allow_tmdb_ids INTEGER NOT NULL
                    DEFAULT 0 CHECK (allow_tmdb_ids IN (0, 1))""")
            db.execute("PRAGMA user_version = 3")

    def migrate(self):
        if not self.path.is_file():
            return
        with self.db() as db:
            current = db.execute("PRAGMA user_version").fetchone()[0]
        if current < 3:
            with self.worker_lock():
                self._initialize()

    def seed(self, profile, recipes, generator, now, *, description=None, prepared_only=False):
        if not re.fullmatch(SLUG, profile) or not recipes:
            raise RotationError("A valid profile and at least one group are required.")
        groups, keys = set(), set()
        for recipe in recipes:
            validate_schedule(recipe.policy, recipe.interval)
            row_keys = {row.key for row in recipe.rows}
            if (
                not re.fullmatch(SLUG, recipe.key) or recipe.key in groups
                or not row_keys or len(row_keys) != len(recipe.rows) or keys & row_keys
                or not all(re.fullmatch(SLUG, key) for key in row_keys)
                or any(row.type not in MEDIA_TYPES or type(row.allow_tmdb_ids) is not bool for row in recipe.rows)
            ):
                raise RotationError("Invalid profile group or row identity.")
            groups.add(recipe.key)
            keys.update(row_keys)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.worker_lock():
            self._initialize()
            with self.db(write=True) as db:
                if db.execute("SELECT 1 FROM profiles WHERE key = ?", (profile,)).fetchone():
                    current = self._groups(db, profile)
                    if [(g.key, g.rows) for g in current] != [(r.key, r.rows) for r in recipes]:
                        raise RotationError("Existing profile has a different group or row definition.")
                    if description is not None:
                        db.execute("UPDATE profiles SET manifest_description = ? WHERE key = ?", (description, profile))
                    if prepared_only:
                        db.execute("UPDATE profiles SET prepared_only = 1 WHERE key = ?", (profile,))
                    return
                db.execute("INSERT INTO profiles (key, manifest_description, prepared_only) VALUES (?, ?, ?)",
                           (profile, description, prepared_only))
                for recipe in recipes:
                    group = db.execute("INSERT INTO catalog_groups (profile, key) VALUES (?, ?)", (profile, recipe.key)).lastrowid
                    db.executemany("""INSERT INTO catalog_rows (profile, group_id, key, position, media_type, allow_tmdb_ids)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                        ((profile, group, row.key, pos, row.type, row.allow_tmdb_ids) for pos, row in enumerate(recipe.rows)))
                    db.execute("INSERT INTO rotation_schedules VALUES (?, ?, ?, NULL)", (group, recipe.policy, recipe.interval))
                    payload = validate_snapshot(recipe.rows, generator(recipe.key, 0, recipe.rows))
                    snapshot = db.execute("INSERT INTO snapshots (group_id, generation, payload, created_at) VALUES (?, 0, ?, ?)",
                                          (group, payload, now)).lastrowid
                    db.execute("INSERT INTO group_publication VALUES (?, ?, ?)", (group, snapshot, now))

    def schedule(self, profile, key, policy, interval, now):
        validate_schedule(policy, interval)
        with self.worker_lock(), self.db(write=True) as db:
            group = db.execute("""SELECT g.id, p.synced FROM catalog_groups g
                JOIN profiles p ON p.key = g.profile WHERE g.profile = ? AND g.key = ?""", (profile, key)).fetchone()
            if group is None:
                raise RotationError("Unknown rotation group.")
            pending = db.execute("""SELECT 1 FROM publication_entries e JOIN publication_batches b ON b.id = e.batch_id
                WHERE e.group_id = ? AND b.status IN ('ready', 'sending', 'blocked')""", (group["id"],)).fetchone()
            if pending:
                raise RotationError("Resolve the pending publication before changing this schedule.")
            due = now + interval if interval is not None and group["synced"] else None
            db.execute("UPDATE rotation_schedules SET policy = ?, interval_seconds = ?, next_due_at = ? WHERE group_id = ?",
                       (policy, interval, due, group["id"]))

    def profile(self, profile):
        with self.db() as db:
            row = db.execute("SELECT * FROM profiles WHERE key = ?", (profile,)).fetchone()
        if row is None:
            raise RotationError("Unknown rotation profile.")
        return row

    def groups(self, profile):
        with self.db() as db:
            return self._groups(db, profile)

    def _groups(self, db, profile):
        groups = db.execute("""
            SELECT g.id, g.key, r.policy, r.interval_seconds, r.next_due_at, s.id AS snapshot, s.generation
            FROM catalog_groups g JOIN rotation_schedules r ON r.group_id = g.id
            JOIN group_publication p ON p.group_id = g.id JOIN snapshots s ON s.id = p.active_snapshot
            WHERE g.profile = ? ORDER BY g.id
        """, (profile,)).fetchall()
        return [Group(g["id"], g["key"], g["policy"], g["interval_seconds"], g["next_due_at"],
                      g["snapshot"], g["generation"], tuple(Row(row["key"], row["media_type"], bool(row["allow_tmdb_ids"]))
                      for row in db.execute("""SELECT key, media_type, allow_tmdb_ids FROM catalog_rows
                          WHERE group_id = ? ORDER BY position""", (g["id"],))))
                for g in groups]

    def manifest(self, profile):
        with self.db() as db:
            rows = db.execute("""
                SELECT r.key, r.media_type, r.allow_tmdb_ids, f.manifest_description,
                    json_extract(s.payload, '$.' || r.key || '.name') AS name
                FROM catalog_rows r JOIN profiles f ON f.key = r.profile
                JOIN group_publication p ON p.group_id = r.group_id
                JOIN snapshots s ON s.id = p.active_snapshot WHERE r.profile = ? ORDER BY r.group_id, r.position
            """, (profile,)).fetchall()
        if not rows:
            return None
        types = {row["media_type"] for row in rows}
        id_prefixes = ["tt", "tmdb:"] if any(row["allow_tmdb_ids"] for row in rows) else ["tt"]
        description = rows[0]["manifest_description"] or ("Grouped movie catalogs" if types == {"movie"} else "Grouped media catalogs")
        return {
            "id": ADDON_ID, "version": "0.1.0", "name": "Catalog Discovery P1",
            "description": description,
            "resources": ["catalog"], "types": [kind for kind in MEDIA_TYPES if kind in types], "idPrefixes": id_prefixes,
            "catalogs": [{"id": r["key"], "type": r["media_type"], "name": r["name"],
                          "extra": [{"name": "skip", "isRequired": False}]} for r in rows],
        }

    def catalog(self, profile, key, version, media_type="movie"):
        with self.db() as db:
            row = db.execute("""
                SELECT json_extract(s.payload, '$.' || r.key || '.metas')
                FROM catalog_rows r JOIN group_publication p ON p.group_id = r.group_id
                JOIN snapshots s ON s.group_id = r.group_id AND s.id = COALESCE(?, p.active_snapshot)
                WHERE r.profile = ? AND r.key = ? AND r.media_type = ?
            """, (version, profile, key, media_type)).fetchone()
        return json.loads(row[0]) if row else None

    def open_batch(self, profile):
        with self.db() as db:
            return db.execute("""SELECT * FROM publication_batches WHERE profile = ?
                AND status IN ('ready', 'sending', 'blocked')""", (profile,)).fetchone()

    def drafts(self, profile):
        with self.db() as db:
            rows = db.execute("""
                SELECT d.group_id, d.payload, d.prepared_at, s.generation + 1 AS generation, g.key
                FROM prepared_snapshots d JOIN catalog_groups g ON g.id = d.group_id
                JOIN group_publication p ON p.group_id = g.id AND p.active_snapshot = d.previous_snapshot
                JOIN snapshots s ON s.id = p.active_snapshot WHERE g.profile = ?
            """, (profile,)).fetchall()
        return {row["group_id"]: row for row in rows}

    def stage(self, profile, generator, now, *, not_ready=()):
        unavailable = (RotationError, *not_ready)
        with self.worker_lock():
            self.profile(profile)
            ready = self.drafts(profile)
            staged = {}
            deferred = []
            for group in self.groups(profile):
                if group.policy == "static" or group.id in ready:
                    continue
                try:
                    payload = validate_snapshot(group.rows, generator(group.key, group.generation + 1, group.rows))
                except unavailable:
                    LOGGER.warning("Snapshot preparation is deferred for %s/%s", profile, group.key)
                    deferred.append(group.key)
                    continue
                staged[group] = payload
            if staged:
                with self.db(write=True) as db:
                    db.executemany("""INSERT INTO prepared_snapshots VALUES (?, ?, ?, ?)
                        ON CONFLICT(group_id) DO UPDATE SET previous_snapshot=excluded.previous_snapshot,
                        payload=excluded.payload, prepared_at=excluded.prepared_at""",
                        ((g.id, g.snapshot, payload, now) for g, payload in staged.items()))
            return {"prepared": {g.key: g.generation + 1 for g in staged}, "deferred": deferred}

    def prepare(self, profile, mode, groups, generator, now, *, not_ready=(), prepared_only=False):
        ready = self.drafts(profile) if mode != "sync" and prepared_only else {}
        selected = []
        for group in groups:
            if mode != "sync" and prepared_only:
                if group.id in ready:
                    selected.append((group, ready[group.id]["payload"]))
                continue
            try:
                payload = None if mode == "sync" else validate_snapshot(
                    group.rows, generator(group.key, group.generation + 1, group.rows)
                )
            except not_ready:
                LOGGER.warning("Snapshot generation is deferred for %s/%s", profile, group.key)
                continue
            selected.append((group, payload))
        if not selected:
            return False
        with self.db(write=True) as db:
            batch = db.execute("INSERT INTO publication_batches (profile, mode, status, created_at) VALUES (?, ?, 'ready', ?)",
                               (profile, mode, now)).lastrowid
            for group, payload in selected:
                version = group.snapshot
                if payload is not None:
                    version = db.execute("INSERT INTO snapshots (group_id, generation, payload, created_at) VALUES (?, ?, ?, ?)",
                                         (group.id, group.generation + 1, payload, now)).lastrowid
                db.execute("INSERT INTO publication_entries VALUES (?, ?, ?, ?)", (batch, group.id, group.snapshot, version))
        return True

    def changes(self, batch):
        with self.db() as db:
            rows = db.execute("""
                SELECT r.key, r.media_type, e.previous_snapshot, e.next_snapshot,
                    json_extract(old.payload, '$.' || r.key || '.name') AS old_name,
                    json_extract(new.payload, '$.' || r.key || '.name') AS new_name
                FROM publication_entries e JOIN catalog_rows r ON r.group_id = e.group_id
                JOIN snapshots old ON old.id = e.previous_snapshot JOIN snapshots new ON new.id = e.next_snapshot
                WHERE e.batch_id = ? ORDER BY e.group_id, r.position
            """, (batch,)).fetchall()
        return rows

    def arm(self, batch, target, version, before, after):
        with self.db(write=True) as db:
            owner = db.execute("SELECT key FROM profiles WHERE target = ?", (target,)).fetchone()
            if owner and owner["key"] != batch["profile"]:
                raise RotationError("That AIOMetadata configuration is already bound to another local profile.")
            db.execute("UPDATE profiles SET target = ? WHERE key = ? AND target IS NULL", (target, batch["profile"]))
            db.execute("""UPDATE publication_batches SET status = 'sending', base_version = ?,
                before_digest = ?, after_digest = ?, saved_version = NULL WHERE id = ?""", (version, before, after, batch["id"]))

    def mark(self, batch, status, saved_version=None):
        with self.db(write=True) as db:
            db.execute("UPDATE publication_batches SET status = ?, saved_version = ? WHERE id = ?",
                       (status, saved_version, batch))

    def finish(self, batch, saved_version, now):
        with self.db(write=True) as db:
            entries = db.execute("SELECT * FROM publication_entries WHERE batch_id = ?", (batch["id"],)).fetchall()
            for entry in entries:
                result = db.execute("""UPDATE group_publication SET active_snapshot = ?, published_at = ?
                    WHERE group_id = ? AND active_snapshot = ?""",
                    (entry["next_snapshot"], now, entry["group_id"], entry["previous_snapshot"]))
                if result.rowcount != 1:
                    raise RotationError("Local group publication changed while a batch was open.")
                db.execute("UPDATE rotation_schedules SET next_due_at = ? + interval_seconds WHERE group_id = ?",
                           (now, entry["group_id"]))
                if entry["next_snapshot"] != entry["previous_snapshot"]:
                    db.execute("DELETE FROM prepared_snapshots WHERE group_id = ? AND previous_snapshot = ?",
                               (entry["group_id"], entry["previous_snapshot"]))
            db.execute("UPDATE profiles SET synced = 1 WHERE key = ?", (batch["profile"],))
            db.execute("UPDATE publication_batches SET status = 'published', saved_version = ? WHERE id = ?",
                       (saved_version, batch["id"]))


@dataclass(frozen=True)
class Group:
    id: int
    key: str
    policy: str
    interval: int | None
    due: int | None
    snapshot: int
    generation: int
    rows: tuple[Row, ...]
