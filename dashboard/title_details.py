"""Title cards resolved only from the signed-in owner's visible recommendations."""
from contextlib import closing
from datetime import datetime, timezone
import re
import secrets
import threading
import time

from discovery import title_evidence
from discovery.model import MediaKey, MediaType, RowResult
from discovery.net import ProviderError, RetryPolicy
from discovery.semantic import runtime
from discovery.shelf_catalog import Catalog, _record
from discovery.vocab import genre_names
from . import integrations, title_feedback, trailers
from .draft import InputError
from .state import Conflict


def facts(work, snapshot):
    if not snapshot:
        return {}
    record, _ = _record(snapshot, work.item.key, work.item.year, work.identity.imdb_id)
    if not record or not title_evidence.verified_work(work, record):
        return {}
    source = record.get("facts") or {}
    details = {}
    for key, label in (("director", "Directed by"), ("language", "Language"), ("country", "Origin"),
                       ("subject", "Themes")):
        values = source.get(key)
        if not isinstance(values, list) or (key == "subject" and source.get("source_work")):
            continue
        names = [v for v in values if isinstance(v, str) and v.strip() and len(v) <= 72]
        if names:
            details[label] = ", ".join(names[:3])
    return details


def card(work, shelf, name, why, proof, snapshot, *, manual=False):
    item, identity = work.item, work.identity
    target = dict(key=str(item.key), imdb=identity.imdb_id, title=item.title,
                  year=item.year, language=item.original_language or "", genres=list(item.genre_ids),
                  shelf=shelf, name=name)
    labels = genre_names(item.key.media_type)
    metadata = facts(work, snapshot)
    target["subjects"] = metadata.get("Themes", "").casefold().split(", ") if "Themes" in metadata else []
    return {"target": target, "genres": [labels[g] for g in item.genre_ids if g in labels],
            "rating": item.vote_average if item.vote_count else None,
            "votes": item.vote_count, "runtime": identity.runtime, "manual": manual,
            "why": why, "proof": proof, "facts": metadata}


def shared_with_seed(work, seed, catalog, snapshot):
    """Name an actual overlap with a verified seed. Never infer a viewing from similarity."""
    if not seed or not isinstance(seed, str):
        return ""
    try:
        original = catalog.items.get(MediaKey.parse(seed))
    except (ValueError, KeyError):
        return ""
    if (not original or original.item.key == work.item.key
            or original.item.key.media_type != work.item.key.media_type):
        return ""
    labels = genre_names(work.item.key.media_type)
    common = [labels[g] for g in work.item.genre_ids if g in labels and g in original.item.genre_ids]
    if snapshot:
        base, pick = facts(original, snapshot), facts(work, snapshot)
        shared = set(base.get("Themes", "").split(", ")) & set(pick.get("Themes", "").split(", "))
        common.extend(sorted(s for s in shared if s and s not in common)[:2])
        if base.get("Directed by") and base["Directed by"] == pick.get("Directed by"):
            common.insert(0, "Directed by " + base["Directed by"])
    if common:
        return "Shared with " + original.item.title + " · " + " · ".join(common[:4])
    if work.item.key in catalog.edges.get(original.item.key, ()):
        return "TMDB also recommends this alongside " + original.item.title
    return ""


def evidence(result, position, external):
    if not result or position >= len(result.items) or result.items[position].stremio_id != external:
        return ""
    claim = result.provenance.get("dynamic_shelf") or {}
    proofs = claim.get("proofs", ())
    if len(proofs) == len(result.items) and isinstance(proofs[position], str):
        return proofs[position][:240]
    return ""


def _index(app, profile):
    latest = app.state.latest(profile, "preview", status="done")
    payload = latest["payload"] if latest else {}
    payload = payload or {}
    history = {}
    for data in payload.get("history", ()):
        result = RowResult.from_json(data)
        if result.profile == profile:
            history[result.group, result.row_key, result.generation] = result
    home = app.homepage.read(profile)
    active = {}
    if home.get("release") is None:
        home = app.snapshots.read()
    else:
        for batch in app.homepage.history(home["release"]).values():
            for data in batch:
                result = RowResult.from_json(data)
                if result.profile == profile:
                    active[result.group, result.row_key, result.generation] = result
    index = {}
    for section, source in (("draft", payload), ("next", payload), ("current", home), ("prepared", home)):
        preview = source is payload
        groups = ((source.get(section) or {}).get("groups", ()) if preview else
                  source.get("groups" if section == "current" else section, ()))
        for group in groups:
            for row in group["rows"]:
                result = (history if preview else active).get((group["id"], row["id"], group.get("generation")))
                seed = result.params.get("seed") if result and result.recipe_id == "more_like" else None
                for pos, item in enumerate(row["items"]):
                    ref = (row["id"], row["type"], item["id"], row["name"])
                    expected = result.items[pos] if result and pos < len(result.items) else None
                    if expected and expected.stremio_id != item["id"]:
                        continue
                    why = (row.get("explanation") or {}).get("reason") or row.get("why") or ""
                    index.setdefault(ref, (item, expected.key if expected else None, why,
                                           evidence(result, pos, item["id"]),
                                           row.get("mode") in {"pinned", "manual"}, seed))
    return index


def _validated(raw, target, key):
    if not isinstance(raw, dict) or raw.get("id") != key.tmdb_id or raw.get("adult") is True:
        return False
    ids = raw.get("external_ids") or {}
    if not isinstance(ids, dict):
        return False
    asserted = [value for value in (raw.get("imdb_id"), ids.get("imdb_id")) if value]
    if not asserted or any(value != target["imdb"] for value in asserted):
        return False
    date = raw.get("release_date" if key.media_type is MediaType.MOVIE else "first_air_date") or ""
    return not target["year"] or str(date)[:4] == str(target["year"])


def online(cache, credential, target, language="en"):
    """Explicit title view only. Never put provider responses in the recommendation cache."""
    key = MediaKey.parse(target["key"])
    client = integrations.tmdb_client(cache, credential, budget=1)
    client.retry = RetryPolicy(max_attempts=1)
    client.timeout = 4
    path = f"/{key.media_type.tmdb_path}/{key.tmdb_id}"
    allowed = trailers.languages(language, target["language"])
    raw = client.get(path, {"append_to_response": "external_ids,videos",
                            "include_video_language": ",".join(allowed)}, ttl=None).data
    if not _validated(raw, target, key):
        return {}
    data = {}
    videos = trailers.select(raw, key, allowed)
    if videos:
        data["trailers"] = videos
        data["originalLanguage"] = target["language"]
    if isinstance(raw.get("overview"), str) and raw["overview"].strip():
        data["synopsis"] = raw["overview"].strip()[:1800]
    minutes = raw.get("runtime")
    if key.media_type is MediaType.SERIES:
        durations = raw.get("episode_run_time")
        minutes = durations[0] if isinstance(durations, list) and durations else None
    if type(minutes) is int and 0 < minutes < 2000:
        data["runtime"] = minutes
    if type(raw.get("vote_average")) in (int, float) and type(raw.get("vote_count")) is int:
        if 0 <= raw["vote_average"] <= 10 and raw["vote_count"] > 0:
            data.update(rating=raw["vote_average"], votes=raw["vote_count"])
    return data


class Titles:
    def __init__(self, app):
        self.app = app
        self.lock = threading.RLock()
        self.tickets = {}
        self.last = None
        self.recent = {}

    def resolve(self, profile, ref, revision):
        app = self.app
        if hasattr(app, "review_title"):
            return app.review_title(profile, ref)
        lookup = _index(app, profile)
        if self.last and self.last[:2] == (profile, revision) and self.last[2] > time.monotonic():
            lookup = self.last[3] | lookup
        if ref not in lookup:
            raise Conflict("This preview changed. Generate a fresh preview and try again.")
        self.last = profile, revision, time.monotonic()+900, lookup
        item, expected, why, proof, manual, seed = lookup[ref]
        shelf, kind, external, name = ref
        now = app.publication.clock()
        with app.preview.open_cache(profile) as store:
            catalog = Catalog(store, now, datetime.fromtimestamp(now, timezone.utc).date())
        works = [work for k, work in catalog.items.items() if k.media_type.value == kind
                 and external in (work.identity.imdb_id, f"tmdb:{k.tmdb_id}")
                 and (not expected or k == expected)]
        if len(works) != 1 or (item.get("year") and str(works[0].item.year) != str(item["year"])):
            raise InputError("No verified details for this title yet. Refresh the preview to check again.")
        library = runtime.default()
        snapshot = library.snapshot() if library else None
        proof = proof or shared_with_seed(works[0], seed, catalog, snapshot)
        return card(works[0], shelf, name, why, proof, snapshot, manual=manual)

    def detail(self, profile, form):
        keys = ("shelf", "type", "item", "name")
        if set(form) != set(keys) or not all(isinstance(form[k], str) and 0 < len(form[k]) <= 512 for k in keys):
            raise InputError("Choose a title on a current shelf.")
        with self.lock, self.app.connections.guard:
            revision, entries = title_feedback.read(self.app.state, profile)
            data = self.resolve(profile, tuple(form[k] for k in keys), revision)
            if not data:
                raise InputError("Reopen the current preview to see this title.")
            target = data["target"]
            receipt = secrets.token_urlsafe(18)
            now = time.monotonic()
            self.tickets = {t: v for t,v in self.tickets.items() if v[2] > now and v[:2] == (profile, revision)}
            if len(self.tickets) >= 64:
                self.tickets.pop(next(iter(self.tickets)))
            self.tickets[receipt] = (profile, revision, now+900, target)
            available = (self.app.evaluation in (None, "personal") and
                         self.app.connections.status(profile)["tmdb"].get("connected") is True)
            return {k:v for k,v in data.items() if k != "target"} | {
                "title":target["title"], "key":target["key"], "year":target["year"],
                "shelf":target["shelf"], "name":target["name"], "ticket":receipt, "online":available,
                "feedback":title_feedback.public(revision, [e for e in entries if e["key"] == target["key"]])}

    def ticket(self, profile, form):
        token = form.get("ticket")
        value = self.tickets.get(token) if isinstance(token, str) else None
        if (not value or value[0] != profile or value[2] <= time.monotonic()
                or value[1] != (self.app.connections.tracker_revision(profile) or 0)):
            raise Conflict("This title view expired. Reopen the title and try again.")
        return value[3]

    def provider(self, profile, form):
        from discovery.storage import DiscoveryStore
        language = form.get("language", "en")
        if (set(form) not in ({"ticket"}, {"ticket", "language"}) or not isinstance(language, str)
                or not re.fullmatch("[a-z]{2}", language) or self.app.evaluation not in (None, "personal")):
            raise InputError("Provider reads are unavailable.")
        with self.lock:
            with self.app.connections.guard:
                target = self.ticket(profile, form)
                if self.app.state.recovery_pending() or not self.app.connections.status(profile)["tmdb"].get("connected"):
                    raise Conflict("Connect TMDB to load title details.")
                credential = self.app.state.secret(profile, "tmdb")
                if not credential:
                    raise Conflict("Connect TMDB to load title details.")
            now = time.monotonic()
            cache_key = profile, target["key"], target["imdb"], target["year"], language
            if cache_key in self.recent and self.recent[cache_key][0] > now:
                return self.recent[cache_key][1]
            try:
                with closing(DiscoveryStore()) as store:
                    data = online(store, credential, target, language)
            except (ProviderError, ValueError, TypeError, OSError):
                data = {}
            with self.app.connections.guard:
                self.ticket(profile, form)
                if credential != self.app.state.secret(profile, "tmdb"):
                    raise Conflict("Your connection changed. Open the title again.")
            if len(self.recent) >= 100:
                self.recent.pop(next(iter(self.recent)))
            self.recent[cache_key] = now + (900 if data else 30), data
            return data

    def update(self, profile, form):
        fields = {"action","revision","key","shelf"}
        undo = form.get("action") == "undo"
        from_card = "ticket" in form
        if undo and "remove" in form:
            fields.add("remove")
        if set(form) != (fields | {"ticket"} if from_card else fields) or not (from_card or undo):
            raise InputError("Choose an available feedback action.")
        with self.lock, self.app.connections.guard:
            target = self.ticket(profile, form) if from_card else None
            if target and (form["key"] != target["key"] or form["shelf"] not in ("", target["shelf"])):
                raise InputError("Choose a title on the current shelf.")
            revision = form["revision"]
            result = title_feedback.change(self.app, profile, revision, form["action"], form["key"], form["shelf"], target,
                                           remove=form.get("remove"))
            if self.last and self.last[:2] == (profile, revision):
                self.last = profile, result["revision"], *self.last[2:]
            token = form.get("ticket")
            if target:
                self.tickets[token] = profile, result["revision"], time.monotonic()+900, target
            return result
