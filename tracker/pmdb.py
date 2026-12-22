"""PublicMetaDB watch history, resume points and the owner's typed watchlist.

See https://publicmetadb.com/api-docs. Community ratings are not personal scores.
"""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from urllib.parse import urlencode

from discovery.model import MediaType
from discovery.net import RateLimiter, SystemClock
from .http import USER_AGENT, TrackerError, UrllibTrackerTransport
from .model import Feed, MediaRef, Record


API_KEY = re.compile(r"pm-[a-zA-Z0-9]{60}")
ROW_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")
PATHS = {Feed.HISTORY: "watched", Feed.PLAYBACK: "resume", Feed.WATCHLIST: "watchlist"}


class PublicMetaDBUnauthorized(TrackerError):
    """PublicMetaDB needs a valid owner key."""


class PublicMetaDBRateLimited(TrackerError):
    def __init__(self, retry_after=None):
        super().__init__("PublicMetaDB's request limit was reached. Please try again later.")
        value = str(retry_after)
        self.retry_after = min(int(value), 86400) if len(value) <= 10 and value.isdecimal() else 60


def key_identity(credential):
    """Local binding only. No account ID is documented, so a new key is a new source."""
    if not isinstance(credential, str) or not API_KEY.fullmatch(credential):
        raise PublicMetaDBUnauthorized("Enter a valid PublicMetaDB API key.")
    return sha256(b"curata/pmdb/key/v1\0" + credential.encode("ascii")).hexdigest()


def _integer(value, minimum=1):
    return type(value) is int and minimum <= value < 2**63


def _timestamp(value, *, optional=False):
    # An imported watch can have an explicitly unknown date. The learner treats
    # zero as unreliable for recency while retaining the title for exclusions.
    if optional and value in (None, ""):
        return 0
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        raise TrackerError("Invalid timestamp") from None


def _progress(row):
    value = row.get("progress")
    if type(value) not in (int, float) or not 0 <= value <= 100:
        raise TrackerError("Invalid resume percentage")
    if "position_ms" in row or "runtime_ms" in row:
        position, runtime = row.get("position_ms"), row.get("runtime_ms")
        if (not _integer(position, 0) or not _integer(runtime) or position > runtime
                or abs(position * 100 / runtime - value) > .5):
            raise TrackerError("Inconsistent resume position")
    return value / 100


def _record(feed, row):
    kind, tmdb = row.get("media_type"), row.get("tmdb_id")
    if kind not in ("movie", "tv") or not _integer(tmdb):
        raise TrackerError("Invalid media type or TMDB ID")
    movie = kind == "movie"
    # The documented endpoints supply the typed TMDB ID without a title.
    # CachedTMDB checks it against the local catalog and adds verified details.
    media = MediaRef(MediaType.MOVIE if movie else MediaType.SERIES, "", tmdb=tmdb)
    season, episode = row.get("season"), row.get("episode")
    if movie or feed is Feed.WATCHLIST:
        if any(v is not None and (type(v) is not int or v != 0) for v in (season, episode)):
            raise TrackerError("Unexpected episode coordinates")
        season = episode = None
    elif not _integer(season, 0) or not _integer(episode):
        raise TrackerError("Invalid season or episode")
    progress = None
    if feed is Feed.HISTORY:
        if "watched_at" not in row:
            raise TrackerError("Missing watched_at field")
        at = _timestamp(row["watched_at"], optional=True)
    elif feed is Feed.PLAYBACK:
        at = _timestamp(row.get("updated"))
        progress = _progress(row)
    else:
        at = _timestamp(row.get("created"), optional=True)
    return Record(row["id"], media, at, progress=progress, season=season, episode=episode)


def _error(source, page, message):
    # Only pass fixed rule descriptions. Response fields may contain private data.
    return TrackerError(f"PublicMetaDB {source} page {page} failed validation. {message}.")


class PublicMetaDBProvider:
    name = "pmdb"
    supported_feeds = frozenset(PATHS)
    windowed_history = False
    verify_cached_account = True

    def __init__(self, key, transport=None, *, page_size=500, max_pages=120):
        self._identity = key_identity(key)
        self._key = key
        if not _integer(page_size) or page_size > 500 or not _integer(max_pages):
            raise ValueError("Invalid PublicMetaDB pagination settings.")
        self.transport = transport or UrllibTrackerTransport(max_bytes=8 * 1024 * 1024)
        self.page_size = page_size
        self.max_pages = max_pages
        self._limiter = RateLimiter(20, 10, SystemClock())  # 300 requests per 10 seconds
        self._preflight = False
        self._lists_ready = False
        self._watchlist = None

    def _get(self, source, page):
        if source == "watchlist" and self._watchlist:
            path = f"lists/{self._watchlist}/items"
        elif source in ("lists", "watched", "resume"):
            path = source
        else:
            raise TrackerError("Unsupported PublicMetaDB request.")
        query = urlencode({"page": page, "perPage": self.page_size})
        url = f"https://publicmetadb.com/api/external/{path}?{query}"
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT, "Authorization": "Bearer " + self._key}
        self._limiter.acquire()
        try:
            response = self.transport.request("GET", url, headers, None, 15)
        except Exception:
            raise TrackerError("Could not read from PublicMetaDB. Try again later.") from None
        if response.status in (401, 403):
            raise PublicMetaDBUnauthorized("PublicMetaDB rejected this API key. Check it and reconnect.")
        if response.status == 429:
            fields = {k.lower(): v for k, v in response.headers.items()}
            raise PublicMetaDBRateLimited(fields.get("retry-after"))
        if response.status != 200:
            raise TrackerError("PublicMetaDB could not complete the request. Try again later.")
        try:
            payload = json.loads(response.body)
        except (ValueError, TypeError, RecursionError):
            raise _error(source, page, "Invalid JSON") from None
        if (not isinstance(payload, dict) or "error" in payload or payload.get("errors")
                or payload.get("truncated") or payload.get("success") is False):
            raise _error(source, page, "Expected a complete response")
        return payload

    def _pages(self, source):
        seen = set()
        dimensions = None
        for page in range(1, self.max_pages + 1):
            data = self._get(source, page)
            total, size, pages = data.get("total"), data.get("perPage"), data.get("totalPages")
            if not _integer(data.get("page")) or data["page"] != page:
                raise _error(source, page, "Unexpected page number")
            if not _integer(total, 0) or not _integer(size) or size > 500 or not _integer(pages, 0):
                raise _error(source, page, "Invalid pagination fields")
            if pages != (total + size - 1) // size and not (total == 0 and pages == 1):
                raise _error(source, page, "Page count conflicts with total")
            if pages > self.max_pages:
                raise _error(source, page, "Page limit exceeded")
            if dimensions is not None and dimensions != (total, size, pages):
                raise _error(source, page, "Pagination changed during sync")
            dimensions = total, size, pages
            rows = data.get("items")
            if not isinstance(rows, list) or len(rows) != min(size, total - len(seen)):
                raise _error(source, page, "Incomplete or oversized page")
            if source == "watchlist":
                info = data.get("list")
                if (not isinstance(info, dict) or info.get("id") != self._watchlist
                        or info.get("type", "watchlist") != "watchlist"):
                    raise _error(source, page, "Watchlist identity mismatch")
            for row in rows:
                key = row.get("id") if isinstance(row, dict) else None
                if not isinstance(key, str) or not ROW_ID.fullmatch(key) or self._key in key:
                    raise _error(source, page, "Invalid item ID")
                if key in seen:
                    raise _error(source, page, "Duplicate item ID")
                seen.add(key)
                if source == "watchlist" and any(row.get(k, self._watchlist) != self._watchlist
                                                for k in ("list", "list_id")):
                    raise _error(source, page, "Item belongs to another list")
                yield page, row
            if page >= pages:
                return

    def _load_lists(self):
        self._watchlist = None
        self._lists_ready = False
        found = None
        for page, row in self._pages("lists"):
            if row.get("type") not in ("watchlist", "custom"):
                raise _error("lists", page, "Invalid list type")
            if row["type"] == "watchlist":
                if found is not None:
                    raise _error("lists", page, "More than one watchlist")
                found = row["id"]
        self._watchlist = found
        self._lists_ready = True

    def account_details(self):
        self._preflight = False
        self._load_lists()
        self._preflight = True
        return self._identity, None

    def account(self):
        if not self._preflight:
            self.account_details()
        self._preflight = False
        return self._identity

    def revisions(self):
        # No safe change cursor or deletion feed. Reconcile each supported feed in full.
        return dict.fromkeys(self.supported_feeds)

    def read(self, feed, *, start=None, end=None):
        if not isinstance(feed, Feed) or feed not in self.supported_feeds or start is not None:
            raise TrackerError("PublicMetaDB requires a supported, complete feed.")
        if feed is Feed.WATCHLIST:
            if not self._lists_ready:
                self._load_lists()
            self._lists_ready = False
            if self._watchlist is None:
                return []
        source = PATHS[feed]
        items, parts = [], set()
        for page, row in self._pages(source):
            try:
                record = _record(feed, row)
            except TrackerError as error:
                raise _error(source, page, str(error)) from None
            if feed is not Feed.HISTORY:
                part = record.media, record.season, record.episode
                if part in parts:
                    raise _error(source, page, "Duplicate title or episode")
                parts.add(part)
            items.append(record)
        return sorted(items, key=lambda item: (-item.at, item.key))
