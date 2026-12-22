from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
import math
from urllib.parse import urlencode

from discovery.model import IMDB_ID, MediaType
from discovery.net import RetryPolicy

from .http import USER_AGENT, TrackerError, json_body
from .model import Feed, MediaRef, Record


API_ORIGIN = "https://api.trakt.tv"
PATHS = {
    Feed.HISTORY: ("/sync/history",),
    Feed.WATCHLIST: ("/sync/watchlist",),
    Feed.PLAYBACK: ("/sync/playback",),
    Feed.RATINGS: ("/sync/ratings/movies", "/sync/ratings/shows"),
}
READ_PATHS = frozenset(("/users/settings", "/sync/last_activities", "/sync/favorites",
                        *(p for paths in PATHS.values() for p in paths)))
ACTIVITIES = {
    Feed.HISTORY: (("movies", "watched_at"), ("episodes", "watched_at")),
    Feed.WATCHLIST: (("watchlist", "updated_at"), ("movies", "watchlisted_at"), ("shows", "watchlisted_at"),
                     ("seasons", "watchlisted_at"), ("episodes", "watchlisted_at")),
    Feed.PLAYBACK: (("movies", "paused_at"), ("episodes", "paused_at")),
    Feed.RATINGS: (("movies", "rated_at"), ("shows", "rated_at")),
}
TIMESTAMP = {Feed.HISTORY: "watched_at", Feed.WATCHLIST: "listed_at",
             Feed.PLAYBACK: "paused_at", Feed.RATINGS: "rated_at"}
RETRY = RetryPolicy(max_retry_after=float("inf"))


def number(value, *, minimum=1):
    return value if type(value) is int and value >= minimum else None


def timestamp(value):
    try:
        result = datetime.fromisoformat(value)
        if result.tzinfo is not None:
            return result.timestamp()
    except (TypeError, ValueError, OverflowError):
        pass
    raise TrackerError("Trakt returned an activity without a valid UTC timestamp.")


def utc(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class TraktProvider:
    name = "trakt"

    def __init__(self, session, *, page_size=100, max_pages=500):
        if not 1 <= page_size <= 250 or max_pages < 1:
            raise ValueError("Invalid Trakt pagination settings.")
        self.session = session
        self.oauth = session.oauth
        self.page_size = page_size
        self.max_pages = max_pages
        self.read_requests = Counter()
        self.pages_read = Counter()

    def _get(self, path, params=None):
        if path not in READ_PATHS:
            raise TrackerError("The requested endpoint is outside the Trakt read allowlist.")
        url = API_ORIGIN + path + ("?" + urlencode(params) if params else "")
        token = self.session.access()
        refreshed = False
        for attempt in range(3):
            self.read_requests[path] += 1
            try:
                reply = self.oauth.transport.request("GET", url, {
                    "Accept": "application/json", "User-Agent": USER_AGENT,
                    "trakt-api-key": self.oauth.client_id, "trakt-api-version": "2", "Authorization": f"Bearer {token}",
                }, None, 15)
            except TrackerError:
                if attempt == 2:
                    raise
                self.oauth.clock.sleep(2 ** attempt)
                continue
            headers = {key.lower(): value for key, value in reply.headers.items()}
            if reply.status == 200:
                return json_body(reply), headers
            if reply.status == 401 and not refreshed and attempt < 2:
                token = self.session.access(rejected=token)
                refreshed = True
                continue
            if reply.status == 429 or 500 <= reply.status < 600:
                delay = RETRY.retry_after(headers, self.oauth.clock)
                delay = (2 ** attempt) if delay is None else max(delay, 1)
                if attempt < 2 and delay <= 30:
                    self.oauth.clock.sleep(delay)
                    continue
            raise TrackerError(f"Trakt read failed with HTTP {reply.status}.")

    def account_details(self):
        settings, _ = self._get("/users/settings")
        try:
            user = settings["user"]
            account = user["ids"]["uuid"]
        except (KeyError, TypeError):
            account = None
        if not isinstance(account, str) or not account:
            raise TrackerError("Trakt did not return a stable account UUID.")
        return account, user.get("username")

    def account(self):
        return self.account_details()[0]

    def revisions(self):
        data, _ = self._get("/sync/last_activities")
        if not isinstance(data, dict):
            raise TrackerError("Trakt returned invalid activity markers.")
        result = {}
        for feed, paths in ACTIVITIES.items():
            markers = [data.get(name, {}).get(field) if isinstance(data.get(name), dict) else None for name, field in paths]
            result[feed] = json.dumps(markers) if all(isinstance(value, str) and value for value in markers) else None
        return result

    def read(self, feed, *, start=None, end=None):
        params = {}
        if feed is Feed.HISTORY:
            if start is not None:
                params["start_at"] = utc(start)
            if end is not None:
                params["end_at"] = utc(end)
        items = {}
        for path in PATHS[feed]:
            for raw in self._pages(path, params):
                record = parse_record(feed, raw)
                old = items.get(record.key) if record else None
                if record and (old is None or old.at <= record.at):
                    items[record.key] = record
        return sorted(items.values(), key=lambda record: (-record.at, record.key))

    def favorites(self):
        """Explicit reads only. Do not merge these into the watchlist."""
        items = []
        for raw in self._pages("/sync/favorites", {}, cap=5):
            if raw.get("type") not in {"movie", "show"}:
                raise TrackerError("Unexpected media type in Trakt favorites.")
            items.append(parse_record(Feed.WATCHLIST, raw).media)
        return items

    def _pages(self, path, params, *, cap=None):
        for page in range(1, min(self.max_pages, cap or self.max_pages) + 1):
            records, headers = self._get(path, {**params, "page": page, "limit": self.page_size})
            if not isinstance(records, list) or any(not isinstance(row, dict) for row in records):
                raise TrackerError("Trakt returned an invalid activity page.")
            if records:
                self.pages_read[path] += 1
            echoed = headers.get("x-pagination-page")
            if echoed and echoed != str(page):
                raise TrackerError("Trakt returned an unexpected activity page number.")
            page_count = headers.get("x-pagination-page-count", "")
            pages = int(page_count) if page_count.isdigit() else None
            if not records:
                if pages is not None and pages > page:
                    raise TrackerError("Trakt returned an empty activity page before the end of the feed.")
                return
            if pages is not None and pages < page:
                raise TrackerError("Trakt returned activity beyond the reported end of the feed.")
            yield from records
            if pages == page:
                return
        raise TrackerError("Trakt pagination reached the configured page limit. The prior cache was kept.")


def parse_record(feed, row):
    kind = row.get("type")
    if kind not in {"movie", "show", "season", "episode"}:
        raise TrackerError("Trakt returned an unknown activity media type.")
    movie = kind == "movie"
    title = row.get("movie" if movie else "show")
    if title is None and kind in {"season", "episode"} and feed is Feed.WATCHLIST:
        return None  # an episode without its parent show cannot supply a series identity
    if not isinstance(title, dict) or not isinstance(title.get("title"), str) or not title["title"].strip():
        raise TrackerError("Trakt returned an activity without its parent title.")
    ids = title.get("ids")
    if not isinstance(ids, dict):
        raise TrackerError("Trakt returned a title without an identity object.")
    imdb = ids.get("imdb")
    media = MediaRef(MediaType.MOVIE if movie else MediaType.SERIES, title["title"], number(title.get("year")),
                     number(ids.get("tmdb")), imdb if isinstance(imdb, str) and IMDB_ID.fullmatch(imdb) else None,
                     number(ids.get("tvdb")) if not movie else None)
    at = timestamp(row.get(TIMESTAMP[feed]))
    part = row.get(kind) if kind in {"season", "episode"} else None
    if not isinstance(part, dict):
        part = {}
    season = number(part.get("season" if kind == "episode" else "number"), minimum=0) if part else None
    episode = number(part.get("number")) if kind == "episode" else None
    rating = number(row.get("rating")) if feed is Feed.RATINGS else None
    progress = row.get("progress") if feed is Feed.PLAYBACK else None
    if feed is Feed.RATINGS and (rating is None or rating > 10):
        raise TrackerError("Trakt returned a rating outside its 1–10 range.")
    if feed is Feed.PLAYBACK and (type(progress) not in {int, float} or not math.isfinite(progress) or not 0 <= progress <= 100):
        raise TrackerError("Trakt returned invalid playback progress.")
    if kind == "episode" and feed in {Feed.PLAYBACK, Feed.HISTORY} and (season is None or episode is None):
        raise TrackerError("Trakt returned an episode without season and episode numbers.")
    if feed in {Feed.HISTORY, Feed.PLAYBACK}:
        event = number(row.get("id"))
        if event is None:
            raise TrackerError("Trakt returned an activity without an event ID.")
        key = str(event)
    else:
        native = number(ids.get("trakt"))
        if native is None:
            raise TrackerError("Trakt returned a list item without a title ID.")
        key = f"{kind}/{native}/{season}/{episode}"
    return Record(key, media, at, rating / 10 if rating is not None else None,
                  progress / 100 if progress is not None else None, season, episode)
