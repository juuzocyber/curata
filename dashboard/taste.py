"""Owner-only local projection and a separate, bounded artwork request."""
from collections import Counter
from contextlib import closing
from datetime import date
from hashlib import blake2s
import json
import re
import secrets
import sqlite3
import threading
import time
import zlib

from discovery.interests import interests
from discovery.model import MediaType
from discovery.net import CancelToken, NotFound, ProviderError, RetryPolicy
from discovery.storage import DiscoveryStore, HARD_MAX_AGE
from discovery.tmdb import TMDBClient
from discovery.vocab import MOVIE_GENRES, TV_GENRES
from tracker.preferences import snapshot_signals
from tracker.favorites import applicable

from . import integrations
from .draft import InputError
from .integrations import poster_url, simkl_item_url
from .state import Conflict


_ART_KEY = secrets.token_bytes(32)
_SURFACES = {"taste": 5, "tracker": 6}


def _art_key(seed):
    # The key is outside the normal discovery detail namespace. A profile
    # poster alone is never evidence that this title is a discovery candidate.
    return f"profile-art-v1:{seed.key.media_type.tmdb_path}/{seed.key.tmdb_id}"


def _detail(seed, record, ids, *, nested=False, fresh=False):
    """Return a minimal public poster record, {} for missing art or None on conflict."""
    key = seed.key
    movie = key.media_type == MediaType.MOVIE
    title, date_field = ("title", "release_date") if movie else ("name", "first_air_date")
    if (not isinstance(record, dict) or type(record.get("id")) is not int or record["id"] != key.tmdb_id
            or record.get("media_type", key.media_type.tmdb_path) != key.media_type.tmdb_path
            or not isinstance(seed.title, str) or not seed.title.strip() or record.get(title) != seed.title
            or type(seed.year) is not int):
        return None
    try:
        released = date.fromisoformat(record.get(date_field))
        if released.year != seed.year or released.isoformat() != record[date_field]:
            return None
    except (TypeError, ValueError):
        return None
    external = record.get("external_ids", {})
    if not isinstance(external, dict):
        return None
    supplied = external.get("imdb_id"), record.get("imdb_id")
    if fresh and ids and not all(value in supplied for value in ids):
        return None
    for imdb in supplied:
        if imdb is not None:
            if not isinstance(imdb, str) or not re.fullmatch(r"tt[0-9]{7,10}", imdb):
                return None
            ids.add(imdb)
    if len(ids) > 1 or record.get("adult", False) is not False:
        return None
    art = record.get("profile_artwork") if nested else record
    if art is None or (not nested and "adult" not in art):
        return {}
    if not isinstance(art, dict) or art.get("adult") is not False:
        return None
    if art.get("poster_path") is None:
        return {}
    if not poster_url(art["poster_path"]):
        return None
    return {"id": key.tmdb_id, title: seed.title, date_field: record[date_field],
            "imdb_id": next(iter(ids), None), "profile_artwork": {"adult": False, "poster_path": art["poster_path"]}}


def _local_art(db, seed, now):
    key = seed.key
    identity = db.execute("SELECT status, imdb_id FROM identities WHERE media_type=? AND tmdb_id=? "
                          "AND checked_at BETWEEN ? AND ?", (key.media_type.value, key.tmdb_id,
                                                            now - HARD_MAX_AGE, now)).fetchone()
    if identity and identity[0] != "verified":
        return None, set()
    ids = {identity[1]} if identity and identity[1] else set()
    path = f"/{key.media_type.tmdb_path}/{key.tmdb_id}"
    names = [(TMDBClient.cache_key(path, {"language": "en-US", "append_to_response": "external_ids,credits"}), True),
             (TMDBClient.cache_key(path, {"language": "en-US"}), False), (_art_key(seed), True)]
    poster = {}
    for name, nested in names:
        row = db.execute("SELECT body, expires_at FROM http_cache WHERE key=? AND fetched_at BETWEEN ? AND ?",
                         (name, now - HARD_MAX_AGE, now)).fetchone()
        if row is None:
            continue
        try:
            detail = _detail(seed, json.loads(zlib.decompress(row[0])), ids, nested=nested)
        except (ValueError, TypeError, zlib.error):
            return None, ids
        if detail is None:
            return None, ids
        if detail and not poster and row[1] > now:
            poster = detail
    return poster, ids


def _cached_poster(db, seed, now):
    record, _ = _local_art(db, seed, now)
    return poster_url(record["profile_artwork"]["poster_path"]) if record else ""


def _visible_examples(signals):
    groups = {kind: [s for s in signals.seeds if s.key.media_type == kind][:5] for kind in MediaType}
    # Same interleaving as examples() in taste.js.
    ordered = [items[i] for i in range(5) for items in groups.values() if i < len(items)]
    return groups, ordered


def _can_show(app, status):
    tracker = status.get(status["active_tracker"], {})
    allowed = (not app.evaluation or app.evaluation == "personal" or
               (app.evaluation == "synthetic" and app.evaluation_artwork is True))
    return (allowed and tracker.get("connected") and not tracker.get("reauthorize") and not tracker.get("pending_store")
            and status["tmdb"].get("connected") and not status["tmdb"].get("reauthorize")
            and not app.state.recovery_pending())


def _posters(app, profile, status, seeds):
    if not _can_show(app, status):
        return {}
    path = app.state.root / profile / "discovery.sqlite3"
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        return {}
    try:
        now = time.time()
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.15)) as db:
            db.execute("BEGIN")
            return {seed.key: url for seed in seeds if (url := _cached_poster(db, seed, now))}
    except (OSError, sqlite3.Error):
        # Artwork is optional. A missing or busy cache must not block the profile.
        return {}


def _binding(app, profile):
    """Read the active account and credential revision together, without decrypting any key."""
    with app.state.db() as db:
        row = db.execute("""SELECT p.settings, s.sealed FROM profiles p JOIN secrets s
                          ON s.profile=p.id AND s.name='tmdb' WHERE p.id=?""", (profile,)).fetchone()
    if not row:
        return None
    settings = json.loads(row["settings"])
    source = settings.get("active_tracker", "trakt")
    return [source, settings.get(source), settings.get("tracker_revision"), settings.get("tmdb"),
            blake2s(row["sealed"], key=_ART_KEY).hexdigest()]


def _artwork_token(app, profile, status, data, ordered):
    """Bind the visible list to this owner and server instance without returning history IDs."""
    source = status["active_tracker"]
    tracker = status.get(source, {})
    if (app.evaluation not in (None, False, "personal") or not _can_show(app, status)
            or not ordered or not tracker.get("synced_at") or data.get("provider") != source
            or data.get("as_of") != tracker["synced_at"]):
        return None
    binding = _binding(app, profile)
    if not binding or binding[0] != source:
        return None
    signature = [profile, binding, tracker["synced_at"],
                 [(str(seed.key), seed.title, seed.year) for seed in ordered]]
    return blake2s(json.dumps(signature).encode(), key=_ART_KEY).hexdigest()


def _current_examples(app, profile, token):
    status = app.connections.status(profile)
    if (app.stopping.is_set() or not _can_show(app, status)
            or any((app.state.latest(profile, name) or {}).get("status") in ("queued", "running")
                   for name in ("trakt-sync", "trakt-device"))):
        raise Conflict("Refresh your tracker connection before loading artwork.")
    data = app.connections.tracker_store(profile).snapshot(profile)
    if not data or "coverage" not in data:
        raise Conflict("Refresh your Taste Profile before loading artwork.")
    _, ordered = _visible_examples(snapshot_signals(data))
    if token != _artwork_token(app, profile, status, data, ordered):
        raise Conflict("Refresh your Taste Profile before loading artwork.")
    return ordered


def hydrate_artwork(app, profile, form):
    """Fill visible gaps only. Never accept a title, provider URL or item ID from a browser."""
    if (not isinstance(form, dict) or form.keys() != {"artwork_token", "surface", "approve_reads"}
            or not isinstance(form["artwork_token"], str) or form["approve_reads"] is not True
            or not isinstance(form["surface"], str) or form["surface"] not in _SURFACES):
        raise InputError("Choose artwork for the current profile.")
    if not app.artwork_guard.acquire(blocking=False):
        return {"updated": False}
    try:
        with app.connections.guard:
            ordered = _current_examples(app, profile, form["artwork_token"])
            tracker = form["surface"] == "tracker"
            if tracker and app.connections.status(profile)["active_tracker"] == "simkl":
                data = app.connections.tracker_store(profile).snapshot(profile)
                ordered = [s for s in ordered if simkl_item_url(data, s.key)]
            seeds = ordered[:_SURFACES[form["surface"]]]
            credential = app.state.secret(profile, "tmdb")
            binding = _binding(app, profile)
        if not credential or not seeds:
            return {"updated": False}
        path = app.state.root / profile / "discovery.sqlite3"
        if path.is_symlink() or path.parent.is_symlink():
            return {"updated": False}

        def current():
            if (app.stopping.is_set() or app.state.recovery_pending() or _binding(app, profile) != binding):
                raise Conflict("Refresh your Taste Profile before loading artwork.")

        # Keep failed attempts short lived. No response bodies or credentials in this map.
        retry = app.artwork_retry
        now = time.monotonic()
        for key in list(retry):
            if retry[key] <= now or key[0] != form["artwork_token"]:
                del retry[key]
        updated = False
        with closing(DiscoveryStore(path)) as cache, closing(sqlite3.connect(
                path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.15)) as db:
            client = integrations.tmdb_client(cache, credential, budget=len(seeds))
            client.retry = RetryPolicy(max_attempts=1)
            client.timeout = 3
            cancel = CancelToken()
            timer = threading.Timer(10, cancel.cancel)
            timer.start()
            try:
                for seed in seeds:
                    marker = form["artwork_token"], seed.key
                    if (marker in retry or type(seed.year) is not int or not isinstance(seed.title, str)
                            or not seed.title.strip()
                            or type(seed.key.tmdb_id) is not int or seed.key.tmdb_id <= 0):
                        continue
                    with app.connections.guard:
                        current()
                        found, _ = _local_art(db, seed, time.time())
                    if found != {}:  # A valid poster or a conflicting local record.
                        continue
                    retry[marker] = time.monotonic() + 300
                    try:
                        path_id = f"/{seed.key.media_type.tmdb_path}/{seed.key.tmdb_id}"
                        response = client.get(path_id, {"append_to_response": "external_ids"}, ttl=None, cancel=cancel)
                    except NotFound:
                        continue
                    except ProviderError:
                        # A rate limit, outage or revoked key applies to the whole
                        # list. Another render must not retry on a different seed.
                        for item in ordered:
                            retry[form["artwork_token"], item.key] = time.monotonic() + 300
                        break
                    if response.origin != "network":
                        continue
                    with app.connections.guard:
                        current()
                        found, ids = _local_art(db, seed, time.time())
                        if found != {}:
                            continue
                        valid = _detail(seed, response.data, ids, fresh=True)
                        if valid:
                            cache.cache_put(_art_key(seed), valid, time.time(), 7 * 86400)
                            updated = True
            finally:
                timer.cancel()
        with app.connections.guard:
            _current_examples(app, profile, form["artwork_token"])
        return {"updated": updated}
    except (OSError, sqlite3.Error, ProviderError):
        return {"updated": False}
    finally:
        app.artwork_guard.release()


def _example(seed, data, posters):
    item = {"title": seed.title, "year": seed.year, "source": seed.reason}
    if seed.key in posters:
        item["poster"] = posters[seed.key]
    url = simkl_item_url(data, seed.key)
    if url:
        item["simkl_url"] = url
    return item


def _interest(group, data):
    item = {"titles": group.titles(), "works": group.works, "recent": group.emerging}
    if data.get("provider") == "simkl":
        # Interest.titles() takes the first matching member when a title repeats.
        keys = {}
        for key, title, _ in group.members:
            keys.setdefault(title, key)
        item["simkl_urls"] = [simkl_item_url(data, keys[title]) for title in item["titles"]]
    return item


def _facets(rows, kind, limit):
    values = []
    for item in rows.get(kind, ()):
        if item["score"] <= 0 or item["titles"] < (3 if kind == "media_languages" else 2):
            continue
        label = item["label"]
        if kind == "genres":
            medium, _, key = item["key"].partition("/")
            if not key.isdigit():
                continue
            movie = medium == "movie"
            label = (MOVIE_GENRES if movie else TV_GENRES).get(int(key))
            if not label:
                continue
            label += " · Movies" if movie else " · Series"
        values.append({"label": label, "count": item["titles"]})
    return values[:limit]


def _summary(page):
    diagnostic = page.get("diagnostics") or {}
    return {"at": page.get("at"), "seconds": diagnostic.get("seconds"),
            "requests": sum(g["requests"] for g in diagnostic.get("groups", ())), "groups": [
        {"name": g["name"], "rows": [
            {"name": row["name"], "items": [i["name"] for i in row["items"][:5]]}
            for row in g["rows"]]} for g in page["groups"]]}


def _comparison(state, profile):
    """Only opening choices. Never return underlying histories, diagnostics with IDs or job payloads."""
    revision = state.draft(profile)["revision"]
    with state.db() as db:
        rows = db.execute("""SELECT json_extract(payload,'$.draft') FROM jobs WHERE profile=? AND
            kind='preview' AND status='done' AND revision=? AND json_type(payload,'$.draft')='object'
            AND json_extract(payload,'$.draft.experimental') IS NULL ORDER BY rowid DESC LIMIT 16""",
                          (profile, revision))
        latest = prior = None
        for record in rows:
            page = json.loads(record[0])
            if not page.get("groups"):
                continue
            if not latest:
                latest = _summary(page)
            elif page.get("at") != latest["at"]:
                if prior is None:
                    prior = _summary(page)
                if not page.get("diagnostics"):
                    prior = _summary(page)
                    break
            if latest and prior and latest["seconds"] is None:
                break
    return [entry for entry in (latest, prior) if entry]


def describe(app, profile):
    with app.connections.guard:
        status = app.connections.status(profile)
        tracker = status.get(status["active_tracker"], {})
        if tracker.get("pending_store"):
            return {"state": "switching"}
        if not app.connections.has_synced_tracker(profile):
            return {"state": "unavailable"}
        data = app.connections.tracker_store(profile).snapshot(profile)
        if not data or "coverage" not in data:
            return {"state": "legacy", "as_of": tracker.get("synced_at"),
                    "can_update": _allowed(app, status)}
        comparison = _comparison(app.state, profile)
    signals = snapshot_signals(data)
    coverage = data["coverage"]
    session = app.library.runtime.session()
    kinds = {}
    examples, ordered = _visible_examples(signals)
    source = status["active_tracker"]
    synced = data.get("provider") == source and data.get("as_of") == tracker.get("synced_at")
    token = _artwork_token(app, profile, status, data, ordered)
    posters = _posters(app, profile, status, ordered) if synced and (token or app.evaluation == "synthetic") else {}
    for kind in MediaType:
        watched = [k for k in signals.watched if k.media_type == kind]
        media = "movie" if kind == MediaType.MOVIE else "tv"
        matched = (sum(loc is not None and session.snapshot.searchable_at(loc)
                       for k in watched for loc in [session.snapshot.locate(media, k.tmdb_id)])
                   if session else None)
        seeds = [s for s in signals.seeds if s.key.media_type == kind]
        kinds[kind.value] = {**coverage["by_type"][kind.value], "library": matched,
                             "sources": Counter(s.reason for s in seeds),
                             "examples": [_example(s, data, posters) for s in examples[kind]]}
    facets = data["affinities"]["long_term"]
    credits = [{"role": role, **person} for role, key in (("Director", "directors"), ("Creator", "creators"),
               ("Writer", "writers"), ("Cast", "actors"), ("Animation cast", "animation_cast"))
               for person in _facets(facets, key, 2)]
    favorites = applicable(data)
    return {"state": "ready", "as_of": data["as_of"], "kinds": kinds,
            **({"artwork_token": token} if token else {}),
            "source": status["active_tracker"], "synced_at": tracker.get("synced_at"),
            "favorites": len(favorites["items"]) if favorites else None,
            "favorites_at": favorites["at"] if favorites else None,
            "can_read": bool(status["active_tracker"] == "trakt" and tracker.get("connected")
                             and not tracker.get("reauthorize") and
                             not app.state.recovery_pending() and app.evaluation in (None, "personal")),
            "checked": coverage.get("last_pass_at"), "pending": coverage.get("pending", 0),
            "deferred": coverage.get("deferred", 0), "stopped": coverage.get("stopped"),
            "events": coverage["history_records"], "uncertain": coverage["unreliable_times"],
            "rated": len(signals.ratings), "watchlist": len(signals.watchlist), "can_update": _allowed(app, status),
            "genres": _facets(facets, "genres", 6), "languages": _facets(facets, "media_languages", 4),
            "recent": _facets(data["affinities"]["recent"], "genres", 4),
            "credits": sorted(credits, key=lambda x: -x["count"])[:6],
            "interests": [_interest(i, data) for i in interests(signals, session)[:4]], "comparison": comparison}


def _allowed(app, status):
    tracker = status.get(status["active_tracker"], {})
    return bool(status["tmdb"].get("connected") and tracker.get("connected")
                and not tracker.get("reauthorize") and not app.state.recovery_pending()
                and app.evaluation in (None, False, "personal"))
