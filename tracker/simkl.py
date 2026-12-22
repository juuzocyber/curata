"""Read-only SIMKL tracker. See https://api.simkl.org/guides/sync.

A SIMKL delta replaces an item's entire list state, not a window of play
events. The server's activity snapshot is the only safe high-water mark.
"""
from __future__ import annotations

from datetime import datetime
import json
import re
from urllib.parse import urlencode

from dashboard import RELEASE
from discovery.model import IMDB_ID, MediaType
from discovery.net import RateLimiter, SystemClock
from .http import TrackerError, UrllibTrackerTransport
from .model import Feed, MediaRef, Record


_TYPES = {"shows": "tv_shows", "movies": "movies", "anime": "anime"}
_SECTIONS = {"shows": "tv", "movies": "movies", "anime": "anime"}
_LISTS = ("plantowatch", "completed", "dropped")
_EXTRA = ("watching", "hold")
_FLAGS = {"extended": "full,full_seasons_tmdb", "episode_watched_at": "yes",
          "include_all_episodes": "original"}
_PATHS = {"/users/settings", "/sync/activities", "/sync/playback", "/sync/ratings", "/sync/all-items"}
for _kind in _TYPES:
    _PATHS.add(f"/sync/all-items/{_kind}")
    _PATHS.add(f"/sync/ratings/{_kind}")
    for _status in _LISTS + (() if _kind == "movies" else _EXTRA):
        _PATHS.add(f"/sync/all-items/{_kind}/{_status}")

_SLUG = re.compile(r"[a-z0-9-]{1,350}")


class SimklUnauthorized(TrackerError):
    """SIMKL requires fresh read access."""


class SimklRateLimited(TrackerError):
    def __init__(self, retry_after=None):
        super().__init__("SIMKL has limited requests. Please try again later.")
        value = str(retry_after)
        self.retry_after = max(1, min(int(value), 86400)) if len(value) <= 10 and value.isdecimal() else 60


class _TooLarge(TrackerError):
    def __init__(self):
        super().__init__("SIMKL could not return this many items in one response. No changes were saved.")


def _number(value, *, minimum=1):
    if type(value) is not int or not minimum <= value < 2**63:
        raise TrackerError("SIMKL returned an invalid identifier or count.")
    return value


def _external(value):
    if value in (None, ""):
        return None
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,18}", value):
        value = int(value)
    return _number(value)


def _time(value, *, optional=False):
    if optional and value is None:
        return 0
    try:
        date = datetime.fromisoformat(value)
        if date.tzinfo is not None:
            at = date.timestamp()
            # SIMKL's "very long time ago" sentinel is not a real date.
            return 0 if at == 1 else at
    except (TypeError, ValueError, OSError, OverflowError):
        pass
    raise TrackerError("SIMKL returned an invalid activity timestamp.")


def simkl_url(media):
    section = media.simkl_section
    if section not in ("tv", "movies", "anime") or type(media.simkl) is not int or media.simkl < 1:
        return None
    slug = media.simkl_slug
    suffix = "/" + slug if isinstance(slug, str) and _SLUG.fullmatch(slug) else ""
    return f"https://simkl.com/{section}/{media.simkl}{suffix}"


def _media(kind, row, *, ids_only=False):
    field = "movie" if kind == "movies" else "show"
    title = row.get(field)
    if kind == "anime" and title is None:
        title = row.get("anime")
    if ids_only and title is None:
        title = row
    if not isinstance(title, dict) or not isinstance(title.get("ids"), dict):
        raise TrackerError("SIMKL omitted the title's identity.")
    ids = title["ids"]
    source = _number(ids.get("simkl"))
    if ids_only:
        return source
    name = title.get("title")
    if not isinstance(name, str) or not name.strip():
        raise TrackerError("SIMKL omitted a title.")
    year = title.get("year")
    slug = ids.get("slug")
    imdb = ids.get("imdb") or None
    if imdb is not None and (not isinstance(imdb, str) or not IMDB_ID.fullmatch(imdb)):
        raise TrackerError("SIMKL returned an invalid IMDb ID.")
    tmdb, tvdb = _external(ids.get("tmdb")), _external(ids.get("tvdb"))
    anime_type = row.get("anime_type") or title.get("anime_type")
    movie = kind == "movies" or (kind == "anime" and anime_type == "movie")
    if kind == "anime":
        # Some anime films link to the parent TV series' TMDB number. A number
        # alone cannot distinguish that from an unrelated movie. Resolve films
        # by a typed IMDb lookup and keep ambiguous specials unresolved.
        if movie:
            tmdb = None
        elif anime_type != "tv":
            tmdb = tvdb = imdb = None
    return MediaRef(MediaType.MOVIE if movie else MediaType.SERIES, name.strip(),
                    year if type(year) is int and 0 < year <= 9999 else None,
                    tmdb, imdb, None if movie else tvdb, source,
                    slug if isinstance(slug, str) and _SLUG.fullmatch(slug) else None,
                    _SECTIONS[kind])


def _rating(row, media):
    if "user_rating" not in row:
        raise TrackerError("SIMKL omitted a personal rating field.")
    score = row["user_rating"]
    if score is None:
        return None
    if type(score) is not int or not 1 <= score <= 10:
        raise TrackerError("SIMKL returned an invalid personal rating.")
    return Record(str(media.simkl), media, _time(row.get("user_rated_at"), optional=True), rating=score / 10)


def _episode_numbers(part, season, *, anime=False):
    number = _number(part.get("number"))
    mapped = part.get("tmdb")
    if mapped is None and anime:
        mapped = part.get("tvdb")
        if mapped is None and ("tvdb_season" in part or "tvdb_number" in part):
            mapped = {"season": part.get("tvdb_season"), "episode": part.get("tvdb_number")}
    if mapped is not None:
        if not isinstance(mapped, dict):
            raise TrackerError("SIMKL returned an invalid episode mapping.")
        return _number(mapped.get("season"), minimum=0), _number(mapped.get("episode"))
    # Anime native numbering restarts at 1 for every cour. Never label that
    # as a TMDB episode when there is no cross-reference.
    return (None, None) if anime else (season, number)


def _history(kind, row, media):
    if "last_watched_at" not in row:
        raise TrackerError("SIMKL omitted the last watch field.")
    source = str(media.simkl)
    last = row["last_watched_at"]
    at = _time(last, optional=True)
    if media.type is MediaType.MOVIE:
        if row["status"] == "completed" and last is not None:
            yield Record(source, media, at)
        return
    count = _number(row.get("watched_episodes_count", 0), minimum=0)
    seasons = row.get("seasons", [])
    if not isinstance(seasons, list):
        raise TrackerError("SIMKL returned invalid season history.")
    seen = set()
    for group in seasons:
        if not isinstance(group, dict) or not isinstance(group.get("episodes"), list):
            raise TrackerError("SIMKL returned invalid episode history.")
        season = _number(group.get("number"), minimum=0)
        for part in group["episodes"]:
            if not isinstance(part, dict) or "watched_at" not in part:
                raise TrackerError("SIMKL omitted an episode's watch field.")
            s, e = _episode_numbers(part, season, anime=kind == "anime")
            key = f"{source}/{season}/{part['number']}"
            if key in seen:
                raise TrackerError("SIMKL repeated a watched episode.")
            seen.add(key)
            yield Record(key, media, _time(part["watched_at"], optional=True), season=s, episode=e)
    if not seen and count:
        # Bulk completion can have a legitimate total but no recorded episodes.
        # Retain only title-level evidence. Do not manufacture episode dates.
        yield Record(source, media, at)


def _playbacks(data):
    if not isinstance(data, list) or len(data) >= 10000:
        raise TrackerError("SIMKL returned incomplete playback information.")
    sessions = {}
    for row in data:
        if not isinstance(row, dict) or row.get("type") not in ("movie", "episode"):
            raise TrackerError("SIMKL returned invalid playback information.")
        key = str(_number(row.get("id")))
        if key in sessions:
            raise TrackerError("SIMKL repeated a playback session.")
        kind = "anime" if row.get("anime") else "movies" if row["type"] == "movie" else "shows"
        media = _media(kind, row)
        season = episode = None
        if media.type == MediaType.SERIES:
            part = row.get("episode")
            if not isinstance(part, dict):
                raise TrackerError("SIMKL omitted the paused episode.")
            season, episode = _episode_numbers(part, _number(part.get("season"), minimum=0), anime=kind == "anime")
        value = row.get("progress")
        if type(value) not in (int, float) or not 0 <= value <= 100:
            raise TrackerError("SIMKL returned invalid playback progress.")
        sessions[key] = Record(key, media, _time(row.get("paused_at")), progress=value / 100,
                               season=season, episode=episode)
    return list(sessions.values())

def _activities(data):
    """Retain only the timestamp fields used in authenticated media sync."""
    if not isinstance(data, dict) or "all" not in data:
        raise TrackerError("SIMKL omitted its activity snapshot.")
    result = {"all": data["all"]}
    _time(result["all"], optional=True)
    for name in ("settings", *_TYPES.values()):
        block = data.get(name)
        if not isinstance(block, dict):
            raise TrackerError("SIMKL omitted an activity group.")
        fields = ("all",)
        if name != "settings":
            fields += ("rated_at", "removed_from_list", "playback") + _LISTS
            if name != "movies":
                fields += _EXTRA
        result[name] = {}
        for field in fields:
            original = "notinteresting" if field == "dropped" and "dropped" not in block else field
            if original not in block:
                raise TrackerError("SIMKL omitted an activity marker.")
            value = block[original]
            _time(value, optional=True)
            result[name][field] = value
    return result


def _check_markers(current, previous):
    if not previous:
        return
    changes = [(current["all"], previous["all"])]
    for group in ("settings", *_TYPES.values()):
        changes.extend((new, previous[group][key]) for key, new in current[group].items())
    for new, old in changes:
        if old and (not new or _time(new) < _time(old)):
            raise TrackerError("SIMKL activity moved backwards. The previous snapshot was kept.")


class SimklProvider:
    name = "simkl"
    verify_cached_account = True

    def __init__(self, client_id, access_token, *, transport=None, clock=None, verified_account=None):
        if any(not isinstance(v, str) or not 1 <= len(v) <= 4096 or not v.isascii()
               or not v.isprintable() or " " in v for v in (client_id, access_token)):
            raise SimklUnauthorized("Connect SIMKL with a valid application and access token.")
        if verified_account is not None and not (isinstance(verified_account, str)
                                                 and re.fullmatch("[1-9][0-9]{0,18}", verified_account)):
            raise SimklUnauthorized("Check the saved SIMKL account.")
        self._client = client_id
        self._token = access_token
        self._account = verified_account  # Previously verified and sealed together with this token.
        self.username = None
        self.clock = clock or SystemClock()
        self.transport = transport or UrllibTrackerTransport(max_bytes=64 * 1024 * 1024)
        self.limiter = RateLimiter(8, 1, self.clock)

    def _get(self, path, **params):
        if path not in _PATHS:
            raise TrackerError("Unsupported SIMKL request.")
        query = urlencode({**params, "client_id": self._client, "app-name": "curata", "app-version": RELEASE})
        headers = {"Authorization": "Bearer " + self._token, "Accept": "application/json",
                   "User-Agent": "Curata/" + RELEASE}
        for attempt in range(5):
            self.limiter.acquire()
            try:
                response = self.transport.request("GET", f"https://api.simkl.com{path}?{query}", headers, None, 30)
            except Exception:
                raise TrackerError("Could not read from SIMKL. Try again later.") from None
            if response.status in (401, 403):
                raise SimklUnauthorized("Reconnect SIMKL with permission to read the library.")
            if response.status == 429:
                fields = {k.lower(): v for k, v in response.headers.items()}
                raise SimklRateLimited(fields.get("retry-after"))
            if response.status in (500, 502, 503) and attempt < 4:
                self.clock.sleep(2 ** attempt)
                continue
            if response.status not in (200, 400):
                raise TrackerError("SIMKL could not complete the request.")
            try:
                data = json.loads(response.body)
            except (ValueError, TypeError, RecursionError):
                raise TrackerError("SIMKL returned invalid JSON.") from None
            if response.status == 400 and isinstance(data, dict) and data.get("error") == "max_items":
                raise _TooLarge()
            if response.status != 200 or (isinstance(data, dict) and ("error" in data or data.get("truncated"))):
                raise TrackerError("SIMKL did not return a complete response.")
            return data

    def _safe(self, value):
        if isinstance(value, str) and any(v in value for v in (self._token, self._client)):
            raise TrackerError("SIMKL returned invalid account or title details.")
        return value

    def account_details(self):
        data = self._get("/users/settings")
        if not isinstance(data, dict) or not isinstance(data.get("account"), dict):
            raise TrackerError("SIMKL omitted the account ID.")
        account = str(_number(data["account"].get("id")))
        if self._account and self._account != account:
            raise TrackerError("The SIMKL account changed during synchronization.")
        user = data.get("user")
        name = user.get("name") if isinstance(user, dict) else None
        self.username = self._safe(name) if isinstance(name, str) and name.isprintable() and len(name) <= 128 else None
        self._account = account
        return account, self.username

    def account(self):
        # The credential is fixed for this provider. SIMKL requires settings
        # to be cached until the account settings activity marker changes.
        if self._account is None:
            self.account_details()
        return self._account

    def _request_items(self, path, params, kind=None, status=None):
        suffix = ("/" + kind if kind else "") + ("/" + status if status else "")
        try:
            data = self._get(path + suffix, **params)
        except _TooLarge:
            if not kind:
                for bucket in _TYPES:
                    yield from self._request_items(path, params, bucket)
            elif not status and path == "/sync/all-items":
                for bucket in _LISTS + (() if kind == "movies" else _EXTRA):
                    yield from self._request_items(path, params, kind, bucket)
            else:
                raise
            return
        if not isinstance(data, dict) or set(data).difference(_TYPES):
            raise TrackerError("SIMKL returned an unexpected library response.")
        for group, rows in data.items():
            if not isinstance(rows, list) or (kind and group != kind):
                raise TrackerError("SIMKL returned an unexpected library group.")
            # SIMKL omits empty keys and returns {} for an empty library. Never
            # let an unrelated empty group authorize destructive reconciliation.
            if not rows and params.get("extended") == "simkl_ids_only":
                raise TrackerError("SIMKL returned an ambiguous empty ID group.")
            for row in rows:
                if not isinstance(row, dict) or (status and row.get("status", status) != status):
                    raise TrackerError("SIMKL returned an invalid library item.")
                yield group, row

    def _items(self, path, params, *, baseline=False, ids_only=False):
        seen = set()
        for bucket in (_TYPES if baseline else (None,)):
            for kind, row in self._request_items(path, params, bucket):
                media = _media(kind, row, ids_only=ids_only)
                source = media if ids_only else media.simkl
                if source in seen:
                    raise TrackerError("SIMKL repeated a library item.")
                seen.add(source)
                if not ids_only:
                    self._safe(media.title)
                    self._safe(media.simkl_slug)
                yield kind, row, media

    def sync_changes(self, feeds, revision, check_cancelled):
        """Stage all four feeds. TrackerSync commits the staged records and revision atomically."""
        previous = _activities(json.loads(revision)) if revision else None
        current = _activities(self._get("/sync/activities"))
        if current == previous:
            return revision, feeds
        since = previous and previous["all"]
        _check_markers(current, previous)
        if previous and current["settings"] != previous["settings"]:
            self.account_details()

        def changed(*fields):
            return any(current[group].get(field) != previous[group].get(field)
                       for group in _TYPES.values() for field in fields)

        baseline = not since
        staged = {feed: {} for feed in Feed}
        if not baseline:
            for feed in Feed:
                for record in feeds[feed]:
                    if not record.media.simkl:
                        raise TrackerError("Missing SIMKL source identity in cached activity.")
                    staged[feed].setdefault(record.media.simkl, []).append(record)
        check_cancelled()
        if baseline or changed(*_LISTS, *_EXTRA):
            params = dict(_FLAGS)
            if not baseline:
                params["date_from"] = since
            for kind, row, media in self._items("/sync/all-items", params, baseline=baseline):
                status = row.get("status")
                allowed = _LISTS + ("notinteresting",) + (() if kind == "movies" else _EXTRA)
                if status not in allowed:
                    raise TrackerError("SIMKL returned an unknown watch status.")
                source = media.simkl
                staged[Feed.HISTORY][source] = list(_history(kind, row, media))
                staged[Feed.WATCHLIST].pop(source, None)
                if status == "plantowatch":
                    added = _time(row.get("added_to_watchlist_at"), optional=True)
                    staged[Feed.WATCHLIST][source] = [Record(str(source), media, added)]
                rating = _rating(row, media)
                staged[Feed.RATINGS][source] = [rating] if rating else []
        check_cancelled()
        if not baseline and changed("rated_at"):
            # Rating-only edits (including removals) do not change list timestamps.
            for _, row, media in self._items("/sync/ratings", {"date_from": since}):
                rating = _rating(row, media)
                staged[Feed.RATINGS][media.simkl] = [rating] if rating else []
        check_cancelled()
        if not baseline and changed("removed_from_list"):
            # date_from never reports deletions. Compare the current source IDs,
            # including a completely empty library, only on this activity signal.
            inventory = self._items("/sync/all-items", {"extended": "simkl_ids_only"}, ids_only=True)
            visible = {source: _SECTIONS[kind] for kind, _, source in inventory}
            deleted_sections = {_SECTIONS[kind] for kind, group in _TYPES.items()
                                if current[group]["removed_from_list"] != previous[group]["removed_from_list"]}
            for feed in (Feed.HISTORY, Feed.WATCHLIST, Feed.RATINGS):
                for source, records in list(staged[feed].items()):
                    if not records:
                        continue
                    section = records[0].media.simkl_section
                    if source in visible:
                        if visible[source] != section:
                            raise TrackerError("SIMKL returned a conflicting ID group.")
                        continue
                    if section not in deleted_sections:
                        raise TrackerError("SIMKL omitted items from a group without any deletions.")
                    del staged[feed][source]
        check_cancelled()
        if (any(current[g]["playback"] for g in _TYPES.values()) if baseline else changed("playback")):
            # A cleared session has no tombstone, so re-read the bounded resume list.
            staged[Feed.PLAYBACK].clear()
            for record in _playbacks(self._get("/sync/playback")):
                self._safe(record.media.title)
                self._safe(record.media.simkl_slug)
                staged[Feed.PLAYBACK].setdefault(record.media.simkl, []).append(record)

        merged = {feed: sorted((item for records in groups.values() for item in records),
                               key=lambda item: (-item.at, item.key)) for feed, groups in staged.items()}
        return json.dumps(current, sort_keys=True, separators=(",", ":")), merged
