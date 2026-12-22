"""Local, owner-only comparison of Standard and P16 on one frozen Studio draft."""

from collections import Counter
from contextlib import nullcontext
from functools import partial
from itertools import zip_longest
from secrets import token_hex
from threading import RLock
from types import SimpleNamespace

from discovery.model import IMDB_ID, RowResult
from discovery.storage import DiscoveryStore

from . import demo, preview, review
from .draft import InputError, media_card
from .dynamic_shelves import ForecastInventory
from .integrations import poster_url


# Bundled covers are presentation only. Never feed demo nominations into ranking.
_LOCAL_POSTERS = {(item["type"], item["id"]): item["poster"]
                  for kind in ("movie", "series") for item in demo.titles(kind)}
# A one-minute interval beside a yearly group must not trigger thousands of speculative passes.
MAX_INTERVENING = 8


def _summary(config, group, row, due):
    result = review.card(row)
    for item, original in zip(result["items"], row["items"]):
        item.update(id=original["id"], why=original.get("why"),
                    local_poster=_LOCAL_POSTERS.get((row["type"], original["id"])))
    return result | dict(id=row["id"], type=row["type"], mode=row["mode"], target=row.get("target"),
                         group=config["name"], group_id=config["id"], due=due, generation=group["generation"],
                         next_due=group["due"], hours=group["hours"], policy=group["policy"])


def _difference(before, after):
    left = [item["id"] for item in before["items"]]
    right = [item["id"] for item in after["items"]]
    return next((i for i, (a, b) in enumerate(zip_longest(left, right), 1) if a != b), None)


def _same_members(before, after):
    def entries(items):
        return [(i["id"], i["name"], str(i.get("year") or "")) for i in items]

    a, b = entries(before), entries(after)
    return a != b and Counter(a) == Counter(b)


def _candidate(card, result):
    evidence = result.provenance["dynamic_shelf"]
    items = [media_card(item.to_meta() | {"poster": poster_url(item.poster_path)}, card["type"]) | {"why": proof}
             for item, proof in zip(result.items, evidence["proofs"], strict=True)]
    direct = evidence.get("direct")
    if direct:
        seed = result.params.get("seed_title")
        if (direct not in {"reranked", "widened"} or result.recipe_id != "more_like"
                or card["name"] != result.title or not seed or not result.params.get("seed")
                or result.title not in {p + seed for p in ("Because You Watched ", "Because You Loved ", "More Like ")}
                or card.get("status") != result.status.value or result.status.value == "last_good"
                or any(not IMDB_ID.fullmatch(i["id"]) or not i["why"].startswith(f"Shared with {seed} · ")
                       for i in items)):
            raise InputError("The comparison changed a direct recommendation without evidence.")
    if direct == "reranked":
        if len(items) > card["target"] or not _same_members(card["items"], items):
            raise InputError("The reordered shelf must keep each original title.")
    elif len(items) != card["target"] or len(items) < len(card["items"]):
        raise InputError("The comparison changed a shelf’s size. Start a new comparison.")
    return card | dict(name=result.title, items=items, status=result.status.value,
                       explanation={"reason": result.provenance["theme"]["reason"]})


def _conflicts(changes, reserved):
    occupied = {(row["type"], item["id"]) for row in reserved for item in row["items"]}
    for result in changes.values():
        for item in result.items:
            aliases = {(item.key.media_type.value, identity) for identity in
                       (item.stremio_id, f"tmdb:{item.key.tmdb_id}")}
            if aliases & occupied:
                return True
            occupied.update(aliases)
    return False


class _Simulation(preview.Preview):
    """Run the real draft and prepare_group paths. Nothing here can open a provider or save a job."""

    def __init__(self, app, profile, account, draft):
        self.user = profile, account
        self.key = token_hex(16)
        self.start = int(app.publication.clock())
        self.source = preview.discovery_source()
        self.revision = draft["revision"]
        self.configs = {g["id"]: g for g in draft["draft"]["groups"]}
        if not any(g["rows"] for g in self.configs.values()):
            raise InputError("Add at least one shelf and save the draft before comparing.")
        tracker = app.connections.tracker_store(profile) if account else None
        snapshot = tracker.snapshot(profile) if tracker else None
        if account and not snapshot:
            raise InputError("Refresh the connected account before comparing.")
        watched = tracker.watched_titles(profile) if tracker else frozenset()
        frozen = SimpleNamespace(snapshot=lambda _: snapshot, watched_titles=lambda _: watched)
        # Use the displayed page, excluding a saved preview's speculative one-event history.
        latest = app.state.latest(profile, "preview", self.revision, status="done", standard_only=True)
        if latest:
            page = latest["payload"]
            visible = {g["id"]: g["generation"] for g in page["draft"]["groups"]}
            page["history"] = [r for r in page.get("history", [])
                               if r["profile"] == profile and r["generation"] <= visible.get(r["group"], -1)]
        state = SimpleNamespace(latest=lambda *args, **kw: latest, draft_at=app.state.draft_at)
        super().__init__(state, SimpleNamespace(tracker_store=lambda _: frozen), app.snapshots, homepage=app.homepage)
        self.draft = draft
        self.frames = []
        self.prepared = {}
        self.candidate = {}
        self.candidate_history = {}
        self.pending = {}
        path = app.state.private_dir(profile) / "discovery.sqlite3"
        if path.resolve() != path.absolute():
            raise InputError("Unexpected cache location.")
        if app.evaluation == "synthetic" and not path.is_file() and app.preview.cache_source:
            path = app.preview.cache_source
        self.cache = DiscoveryStore.frozen(path)
        self.inventory = ForecastInventory(self.cache)

    def open_cache(self, profile):
        return nullcontext(self.cache)

    def _providers(self, profile):
        return None, bool(self.user[1])

    def ai_runtime(self, profile, *, for_planning=False):
        return preview.AIRuntime.resolve(None)

    def capture_standard(self, group, rows, cards, generated, slots, choices, ai_rows, preferences,
                         history, refs, generation, now):
        # Wait until every group is visible before reserving titles for the new shelves.
        from .dynamic_shelves import improve
        apply = partial(improve, group, rows, cards, generated, slots, choices, ai_rows, preferences,
                        self.inventory, generation=generation, now=now)
        self.pending[group["id"]] = apply, history, refs, generated

    def initial(self):
        page = self.run(self.user[0], self.draft, "draft", None, None, lambda *_: None, now=self.start)
        self.standard = {group["id"]: group for group in page["draft"]["groups"]}
        self.history = {key: [] for key in self.configs}
        for raw in page["history"]:
            record = RowResult.from_json(raw)
            self.history[record.group].append(record)
        self.events = review.schedule(self.configs.values(), self.start, self.standard.values())

    def prepare(self, index):
        if index in self.prepared:
            return self.prepared[index]
        when, due = self.events[index]
        previous = self.prepared.get(index-1)
        groups = (previous[0] if previous else self.standard).copy()
        history = (previous[1] if previous else self.history).copy()
        self.pending = {}
        for key in due:
            group, records = self.prepare_group(self.user[0], self.configs[key], groups[key], history, [0], when)
            groups[key] = group | {"due": when + round(group["hours"] * 3600)}
            history[key] = records
        self.prepared[index] = groups, history, self.pending
        return self.prepared[index]

    def reservations(self, index, key):
        """Every Standard pass that might appear while this group holds, before its next interval."""
        if self.configs[key]["settings"]["policy"] == "static":
            return []
        stop = index + 1
        while stop < len(self.events) and key not in self.events[stop][1]:
            if stop - index > MAX_INTERVENING:
                return None
            stop += 1
        reserved = []
        for event in range(index + 1, stop):
            groups, _, _ = self.prepare(event)
            reserved.extend(row for group in self.events[event][1] for row in groups[group]["rows"])
        return reserved

    def advance(self):
        index = len(self.frames)
        if not index:
            self.initial()
            pending = self.pending
        else:
            self.standard, self.history, pending = self.prepare(index)
            del self.prepared[index]
        when, due = self.events[index]
        targets = due if index else list(self.configs)
        following = self.events[index + 1] if index + 1 < len(self.events) else None
        for key in targets:
            self.candidate[key] = self.standard[key]
        diagnostics = {}
        deferred = {}
        for key in targets:
            if key not in pending:
                continue
            apply, history, refs, standard = pending[key]
            group = self.standard[key]
            if index:
                history = [row for records in self.candidate_history.values() for row in records]
                refs = preview.page_references(self.configs.values(), self.candidate, self.candidate_history)
            peers = [r for k, g in self.candidate.items() if k != key for r in g["rows"]]
            future = self.reservations(index, key)
            callbacks = []
            kwargs = {"defer_direct": callbacks} if any(r.recipe_id == "more_like" for r in standard) else {}
            results = apply(history=history, refs=refs, peer_cards=peers, next_cards=future or [],
                            diagnostics=diagnostics, **kwargs)
            changes = {r.row_key: r for r in results if "dynamic_shelf" in r.provenance}
            siblings = [r for r in group["rows"] if r["id"] not in changes]
            if changes and (future is None or _conflicts(changes, peers + siblings + future)):
                # Revert together. Restoring just one Standard row can conflict with another replacement.
                reason = ("Too many other rotations to check before this group refreshes." if future is None else
                          "Kept Standard to avoid repeating titles on another shelf.")
                for row in changes:
                    diagnostics[row].update(decision="fallback", reason=reason)
                    if "direct" in diagnostics[row]:
                        diagnostics[row]["direct"].update(action="kept", added=0)
                results, changes = standard, {}
            elif callbacks and future is not None:
                deferred[key] = callbacks[0], future
            self.candidate[key] = group | {"rows": [
                _candidate(row, changes[row["id"]]) if row["id"] in changes else row for row in group["rows"]]}
            if not index:
                self.candidate_history[key] = [r for r in self.history[key] if r.generation < group["generation"]]
            self.candidate_history[key] = [r for r in self.candidate_history.get(key, []) + results
                                           if r.generation >= group["generation"] - 11]
        # Only now are all ordinary rows final, including later groups. Each direct
        # choice can use the remaining inventory without displacing a settled shelf.
        for key, (finish, future) in deferred.items():
            group = self.candidate[key]
            peers = [r for k, g in self.candidate.items() if k != key for r in g["rows"]]
            changes = finish(peers)
            if not changes:
                continue
            siblings = [r for r in group["rows"] if r["id"] not in changes]
            if _conflicts(changes, peers + siblings + future):
                for row in changes:
                    diagnostics[row].update(decision="fallback", reason="Kept Standard to avoid repeating titles.")
                    diagnostics[row]["direct"].update(action="kept", added=0)
                continue
            self.candidate[key] = group | {"rows": [
                _candidate(row, changes[row["id"]]) if row["id"] in changes else row for row in group["rows"]]}
            self.candidate_history[key] = [
                changes.get(r.row_key, r) if r.generation == group["generation"] else r
                for r in self.candidate_history[key]]
        left, right = [], []
        for key, config in self.configs.items():
            group = self.standard[key]
            for old, new in zip(group["rows"], self.candidate[key]["rows"], strict=True):
                before = _summary(config, group, old, key in due)
                after = _summary(config, group, new, key in due)
                info = diagnostics.get(old["id"], {})
                held = key not in targets
                reason = ("This group is not due yet. Both pages keep their previous shelves." if held else
                          info.get("reason") or old.get("message") or "This shelf keeps its configured titles.")
                after.update(decision="held" if held else info.get("decision", "protected"),
                             reason=reason, first_difference=_difference(before, after), diagnostics=info)
                left.append(before)
                right.append(after)
        self.frames.append(dict(key=self.key, index=index, at=when, hours=round((when-self.start)/3600, 2),
                                next=round((following[0]-self.start)/3600, 2) if following else None,
                                revision=self.revision, source=self.source, due=[self.configs[k]["name"] for k in due],
                                pages=[left, right]))
        if not following:
            self.inventory.clear()


class Comparison:
    """One private comparison per loopback workspace. Requests cannot address a different owner or draft."""

    def __init__(self):
        self.lock = RLock()
        self.session = None

    def close(self):
        with self.lock:
            if self.session:
                self.session.inventory.clear()
                self.session.cache.close()
                self.session = None

    def run(self, app, profile, form):
        with self.lock, app.connections.guard:
            try:
                account = review.binding(app, profile)
                draft = app.state.draft(profile)
            except Exception:
                self.close()
                raise
            action = form.get("action")
            index = form.get("index", 0)
            session = self.session
            if session and (session.user != (profile, account) or draft["revision"] != session.revision):
                self.close()
                session = None
            if action == "start":
                if type(form.get("revision")) is not int or form["revision"] != draft["revision"]:
                    raise InputError("Save the current draft before comparing.")
                if type(index) is not int or index != 0:
                    raise InputError("Advance one scheduled event at a time.")
                self.close()
                self.session = session = _Simulation(app, profile, account, draft)
            elif not session or session.key != form.get("key") or action not in ("end", "view"):
                raise InputError("Start a new comparison for this account and draft.")
            if action == "end":
                self.close()
                return {"closed": True}
            if type(index) is not int or not 0 <= index <= len(session.frames) or (
                    index and index >= len(session.events)):
                raise InputError("Advance one scheduled event at a time.")
            try:
                if index == len(session.frames):
                    session.advance()
                if session.source != preview.discovery_source():
                    raise InputError("The local library changed. Start a new comparison.")
                return session.frames[index]
            except Exception:
                self.close()
                raise
