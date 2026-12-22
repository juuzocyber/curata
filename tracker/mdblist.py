"""Read-only MDBList account adapter. See https://api.mdblist.com/docs/ (Sync and Watchlist)."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
from urllib.parse import urlencode

from discovery.model import IMDB_ID, MediaType

from .http import USER_AGENT, TrackerError, UrllibTrackerTransport
from .model import Feed, MediaRef, Record


PATHS = {Feed.HISTORY: "/sync/watched", Feed.WATCHLIST: "/watchlist/items",
         Feed.PLAYBACK: "/sync/playback", Feed.RATINGS: "/sync/ratings"}
ALLOWED = frozenset(("/user", "/sync/last_activities", *PATHS.values()))
# journal_at invalidates both buckets on removals and backdated changes.
MARKERS = {Feed.HISTORY: ("watched_at", "season_watched_at", "episode_watched_at", "journal_at"),
           Feed.WATCHLIST: ("watchlisted_at",), Feed.PLAYBACK: ("paused_at", "episode_paused_at"),
           Feed.RATINGS: ("rated_at", "journal_at")}


def _page_error(feed, index, rule):
    # Visible in the owner's sync job. Only pass rule text from this module, never
    # response values, request URLs, item identifiers, cursor tokens or row counts.
    return TrackerError(f"MDBList {feed.value} page {index} failed validation. {rule}.")


def _page_number(feed, index, field, value, minimum=0):
    if type(value) is not int or not minimum <= value < 2**63:
        raise _page_error(feed, index, f"Invalid pagination field {field}")
    return value


class MDBListUnauthorized(TrackerError):
    """The owner must supply a valid key."""


class MDBListRateLimited(TrackerError):
    def __init__(self, retry_after=None):
        super().__init__("MDBList's request limit was reached. Wait for your quota to reset.")
        retry_after = str(retry_after)
        self.retry_after = (min(int(retry_after), 86400)
                            if len(retry_after) <= 10 and retry_after.isdecimal() else 1800)


def _number(value, minimum=1):
    if type(value) is not int or not minimum <= value < 2**63:
        raise TrackerError("MDBList returned an invalid identifier or episode number.")
    return value


def _timestamp(value):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:  # MDBList's watchlist_at can omit the UTC suffix
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        raise TrackerError("MDBList returned an invalid activity timestamp.") from None


def _media(title, movie, *, watchlist=False):
    if not isinstance(title, dict) or not isinstance(title.get("title"), str) or not title["title"].strip():
        raise TrackerError("MDBList omitted a movie or series title.")
    ids = title.get("ids", {})
    if not isinstance(ids, dict):
        raise TrackerError("MDBList returned invalid title IDs.")

    def identifier(name, flat):
        # Playback uses tmdbid/imdbid. Watchlist also supplies flat columns.
        values = [ids.get(name), ids.get(name + "id"), title.get(flat) if watchlist else None]
        present = [value for value in values if value not in (None, "")]
        if not present:
            return None
        for value in present:
            if name == "imdb":
                if not isinstance(value, str) or not IMDB_ID.fullmatch(value):
                    raise TrackerError("MDBList returned an invalid IMDb ID.")
            else:
                _number(value)
            if value != present[0]:
                raise TrackerError("MDBList returned conflicting title IDs.")
        return present[0]

    tmdb, imdb = identifier("tmdb", "id"), identifier("imdb", "imdb_id")
    tvdb = None if movie else identifier("tvdb", "tvdb_id")
    if not (tmdb or imdb or tvdb):
        raise TrackerError("MDBList omitted all supported title IDs.")
    year = title.get("release_year" if watchlist else "year")
    return MediaRef(MediaType.MOVIE if movie else MediaType.SERIES, title["title"].strip(),
                    year if type(year) is int and 0 < year <= 9999 else None, tmdb, imdb, tvdb)


def _title_key(media):
    for field in ("tmdb", "imdb", "tvdb"):
        value = getattr(media, field)
        if value is not None:
            return f"{media.type.value}/{field}/{value}"
    raise TrackerError("MDBList omitted all supported title IDs.")


def _record(feed, kind, row):
    movie = kind == "movie"
    if feed is Feed.WATCHLIST:
        if row.get("mediatype", kind) != kind:
            raise TrackerError("MDBList returned an unexpected watchlist type.")
        media = _media(row, movie, watchlist=True)
        # Some list responses omit the date. Membership conveys intent only.
        at = _timestamp(row["watchlist_at"]) if row.get("watchlist_at") is not None else 0
        return Record(_title_key(media), media, at)
    if feed is Feed.RATINGS:
        # Curata stores title ratings. A rated episode is not a rating for its series.
        if kind in ("season", "episode"):
            return None
        media = _media(row.get(kind), movie)
        rating = row.get("rating_precise", row.get("rating"))
        if type(rating) not in (float, int) or not 1 <= rating <= 10 or (rating * 2) % 1:
            raise TrackerError("MDBList returned an invalid rating.")
        return Record(_title_key(media), media, _timestamp(row.get("rated_at")), rating=rating / 10)

    season = episode = progress = None
    if movie:
        media = _media(row.get("movie"), True)
    elif kind == "episode" and isinstance(row.get("episode"), dict):
        part = row["episode"]
        # Use only the parent series identity, never the episode's own TMDB ID.
        media = _media(part.get("show") or row.get("show"), False)
        if part.get("show") and row.get("show") and _media(row["show"], False) != media:
            raise TrackerError("MDBList returned conflicting parent shows.")
        season, episode = _number(part.get("season"), 0), _number(part.get("number"))
    else:
        raise TrackerError("MDBList returned an unexpected playback or history type.")
    if feed is Feed.HISTORY:
        key = _number(row.get("play_id"))
        at = _timestamp(row.get("watched_at"))
    else:
        key = _number(row.get("id"))
        at = _timestamp(row.get("paused_at") or row.get("updated_at"))
        value = row.get("progress")
        if type(value) not in (float, int) or not 0 <= value <= 100:
            raise TrackerError("MDBList returned invalid playback progress.")
        progress = value / 100
    return Record(f"{kind}/{key}", media, at, progress=progress, season=season, episode=episode)


class MDBListProvider:
    name = "mdblist"
    windowed_history = False
    verify_cached_account = True
    supported_feeds = frozenset(PATHS)

    def __init__(self, credential, *, transport=None, page_size=1000, max_pages=120):
        if (not isinstance(credential, str) or not 1 <= len(credential) <= 512
                or not credential.isascii() or not credential.isprintable() or " " in credential):
            raise MDBListUnauthorized("Enter a valid MDBList API key.")
        if not 1 <= page_size <= 1000 or max_pages < 1:
            raise ValueError("Invalid MDBList pagination settings.")
        self._key = credential
        self.transport = transport or UrllibTrackerTransport(max_bytes=16 * 1024 * 1024)
        self.page_size = page_size
        self.max_pages = max_pages
        self._verified = None

    def _get(self, path, **params):
        if path not in ALLOWED:
            raise TrackerError("Unsupported MDBList request.")
        url = "https://api.mdblist.com" + path + "?" + urlencode({**params, "apikey": self._key})
        try:
            response = self.transport.request("GET", url, {"Accept": "application/json", "User-Agent": USER_AGENT},
                                              None, 15)
        except Exception:
            # Transport exceptions can include the entire URL, including the user's key.
            raise TrackerError("Could not read from MDBList. Try again later.") from None
        headers = {k.lower(): v for k, v in response.headers.items()}
        if response.status in (401, 403):
            raise MDBListUnauthorized("MDBList rejected this API key. Check it and reconnect.")
        if response.status == 429:
            raise MDBListRateLimited(headers.get("retry-after"))
        if response.status != 200:
            raise TrackerError("MDBList could not complete the request. Try again later.")
        try:
            data = json.loads(response.body)
        except (ValueError, TypeError, RecursionError):
            raise TrackerError("MDBList returned invalid JSON.") from None
        if isinstance(data, dict) and ("error" in data or data.get("errors") or data.get("truncated")):
            raise TrackerError("MDBList did not return a complete response.")
        return data, headers

    def account_details(self):
        self._verified = None
        data, _ = self._get("/user")
        if not isinstance(data, dict) or type(data.get("user_id")) is not int or data["user_id"] < 1:
            raise TrackerError("MDBList did not return a stable account ID.")
        self._verified = str(data["user_id"])
        username = data.get("username")
        if not isinstance(username, str) or not username.isprintable() or self._key in username or len(username) > 128:
            username = None
        return self._verified, username

    def account(self):
        # Consume the dashboard's preflight once, or perform our own if invoked directly.
        if self._verified is None:
            self.account_details()
        account, self._verified = self._verified, None
        return account

    def revisions(self):
        data, _ = self._get("/sync/last_activities")
        if not isinstance(data, dict):
            raise TrackerError("MDBList returned invalid activity markers.")
        result = {}
        for feed, fields in MARKERS.items():
            values = [data.get(field) for field in fields]
            # The journal covers both watched and rated state even when an account has
            # no season activity. Avoid re-reading a large movie history on every poll.
            journal = "journal_at" in fields and data.get("journal_at")
            if journal or all(values):
                result[feed] = json.dumps([_timestamp(v) if v is not None else None for v in values])
            else:
                result[feed] = None
        return result

    def read(self, feed, *, start=None, end=None):
        if feed not in self.supported_feeds or start is not None:
            raise TrackerError("MDBList requires a supported, complete feed.")
        if feed is Feed.PLAYBACK:
            rows, _ = self._get(PATHS[feed])
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise TrackerError("MDBList returned invalid playback information.")
            entries = ((1, row.get("type"), row) for row in rows)
        else:
            entries = self._pages(feed)
        items = {}
        for index, kind, row in entries:
            record = _record(feed, kind, row)
            if record is None:
                continue
            if self._key in record.media.title:
                raise TrackerError("MDBList returned an invalid title.")
            if record.key in items:
                raise _page_error(feed, index, "Duplicate item")
            items[record.key] = record
        return sorted(items.values(), key=lambda record: (-record.at, record.key))

    def _pages(self, feed):
        # Per-play rows preserve rewatches without double counting series or season summaries.
        params = {"limit": self.page_size}
        if feed is Feed.HISTORY:
            params["plays"] = "all"
        required = ("movies", "episodes") if feed is Feed.HISTORY else ("movies", "shows")
        totals, counts, seen = {}, Counter(), set()
        for index in range(1, self.max_pages + 1):
            data, headers = self._get(PATHS[feed], **params)
            if not isinstance(data, dict):
                raise _page_error(feed, index, "Expected an object")
            for name in required:
                if name not in data:
                    raise _page_error(feed, index, f"Missing {name} array")
            page = data.get("pagination", {})
            if not isinstance(page, dict):
                raise _page_error(feed, index, "Expected a pagination object")
            before = sum(counts.values())
            if "offset" in page:
                offset = _page_number(feed, index, "offset", page["offset"])
                # Cursor requests do not send the deprecated offset parameter. MDBList
                # may echo its default zero instead of a cumulative position on them.
                if offset != before and not ("cursor" in params and offset == 0):
                    raise _page_error(feed, index, "Offset does not follow the preceding page")
            for name in ("movies", "shows", "seasons", "episodes"):
                rows = data.get(name, [])
                if not isinstance(rows, list):
                    raise _page_error(feed, index, f"Expected a {name} array")
                if rows and name not in required and feed is not Feed.RATINGS:
                    raise _page_error(feed, index, f"Unexpected entries in {name} array")
                counts[name] += len(rows)
                for row in rows:
                    if not isinstance(row, dict):
                        raise _page_error(feed, index, f"Invalid entry in {name} array")
                    yield index, name[:-1], row

            received = sum(counts.values()) - before
            limit = _page_number(feed, index, "limit", page.get("limit", self.page_size), 1)
            if received > limit:
                raise _page_error(feed, index, "Page exceeds its stated limit")
            if before and not received:
                raise _page_error(feed, index, "Empty continuation page")
            actual = dict(counts, total=sum(counts.values()))
            for name, count in actual.items():
                field = "total" if name == "total" else "total_" + name
                if field in page:
                    value = _page_number(feed, index, field, page[field])
                    if totals.setdefault(name, value) != value:
                        raise _page_error(feed, index, f"Pagination field {field} changed during sync")
                    if count > value:
                        raise _page_error(feed, index, f"Received more entries than {field}")

            has_more = page.get("has_more")
            header = headers.get("x-has-more")
            if header is not None:
                flag = {"true": True, "false": False, "0": False, "1": True}.get(str(header).lower())
                if flag is None:
                    raise _page_error(feed, index, "Invalid X-Has-More header")
                if has_more is not None and has_more is not flag:
                    raise _page_error(feed, index, "X-Has-More contradicts has_more")
                has_more = flag
            if has_more is not None and type(has_more) is not bool:
                raise _page_error(feed, index, "Invalid has_more flag")
            header_cursor = headers.get("x-next-cursor")
            if has_more is False and header_cursor == "":
                header_cursor = None  # Explicit final page with a blank continuation header.
            cursor = page.get("next_cursor", header_cursor)
            if "x-next-cursor" in headers and cursor != header_cursor:
                raise _page_error(feed, index, "Conflicting continuation markers")
            if cursor is None:
                # A terminal page may omit next_cursor. A short response with an explicit
                # page limit can then finish. An unmarked, possibly truncated page cannot.
                short = "limit" in page and received < limit
                counted = "total" in totals or all(name in totals for name in required)
                if has_more:
                    raise _page_error(feed, index, "Missing continuation marker for a pending page")
                for name, expected in totals.items():
                    if actual[name] != expected:
                        field = "total" if name == "total" else "total_" + name
                        raise _page_error(feed, index, f"Final count does not match {field}")
                if has_more is None and "next_cursor" not in page and not counted and not short:
                    raise _page_error(feed, index, "No confirmation that the feed is complete")
                return
            if not isinstance(cursor, str) or not 1 <= len(cursor) <= 4096:
                raise _page_error(feed, index, "Invalid continuation marker")
            if cursor in seen:
                raise _page_error(feed, index, "Repeated continuation marker")
            if has_more is False:
                raise _page_error(feed, index, "Continuation marker on a final page")
            if not received:
                raise _page_error(feed, index, "Empty page with a continuation marker")
            seen.add(cursor)
            params["cursor"] = cursor
        raise _page_error(feed, self.max_pages, "Reached the configured page limit")
