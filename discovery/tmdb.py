"""TMDB provider: cached client, discover compiler, candidate pools, entities, identities.

Documented endpoints used (https://developer.themoviedb.org/reference):
  /discover/{movie,tv}, /trending/{movie,tv}/{day,week}, /{movie,tv}/{id}/recommendations,
  /{movie,tv}/{id}/similar, /person/{id}/{movie,tv}_credits, /{movie,tv}/{id}
  (append_to_response=external_ids), /find/{imdb_id}?external_source=imdb_id,
  /search/{person,company,keyword,movie,tv}, /genre/{movie,tv}/list.
"""
from __future__ import annotations

import json
import os
import re
import statistics
import threading
import unicodedata
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import quote, urlencode

from .filters import Filters, resolve_date
from .model import Candidate, IMDB_ID, Identity, IdentityStatus, MediaKey, MediaType
from .net import (
    AuthError, BadRequest, BudgetExhausted, CacheMiss, Cancelled, CancelToken, CircuitBreaker, CircuitOpen,
    Clock, NotFound, ProviderError, RateLimited, RateLimiter, RequestBudget, RetryPolicy, SingleFlight,
    Transport, TransientError,
)
from .storage import DAY, DiscoveryStore
from .vocab import MOVIE_GENRES, TV_GENRES

BASE_URL = "https://api.themoviedb.org/3"
MAX_PAGE = 500  # observed TMDB ceiling for list endpoints; never request beyond it
HOUR = 3600.0

# Cache freshness per endpoint family (seconds). Stale entries remain usable as a
# fallback until DiscoveryStore.prune removes them (<= 180 days, TMDB terms).
TTL = {
    "trending": 3 * HOUR, "discover": 24 * HOUR, "discover_dated": 12 * HOUR,
    "recommendations": 7 * DAY, "similar": 7 * DAY, "credits": 7 * DAY, "search": 30 * DAY, "genres": 30 * DAY,
}
IDENTITY_TTL = {"verified": 30 * DAY, "negative": 7 * DAY, "error": 1 * HOUR}
ENTITY_TTL = {"ok": 30 * DAY, "negative": 7 * DAY}


class CompileError(ValueError):
    """The filter cannot be expressed for this provider without silently widening it."""


# ---------------------------------------------------------------- client

@dataclass(slots=True)
class ProviderMetrics:
    requests: int = 0
    cache_hits: int = 0
    stale_served: int = 0
    offline_hits: int = 0
    retries: int = 0
    rate_limited: int = 0
    failures: int = 0
    waited: float = 0
    retry_delay: float = 0
    bytes_received: int = 0
    by_endpoint: dict[str, int] = field(default_factory=dict)

    def snapshot(self) -> dict[str, Any]:
        return {
            "requests": self.requests, "cache_hits": self.cache_hits, "stale_served": self.stale_served,
            "offline_hits": self.offline_hits, "retries": self.retries, "rate_limited": self.rate_limited,
            "failures": self.failures, "bytes_received": self.bytes_received,
            "by_endpoint": dict(sorted(self.by_endpoint.items())),
        }


@dataclass(frozen=True, slots=True)
class Fetched:
    data: Any
    origin: str          # "network" | "cache" | "stale" | "offline"
    fetched_at: float


def _endpoint_family(path: str) -> str:
    parts = [p for p in path.split("/") if p]
    return "/".join("{id}" if p.isdigit() or p.startswith("tt") else p for p in parts)


class TMDBClient:
    """Rate-limited, budgeted, retrying, deduplicating, cache-first TMDB HTTP client."""

    def __init__(self, store: DiscoveryStore, transport: Transport, clock: Clock, *,
                 read_token: str | None = None, api_key: str | None = None, language: str = "en-US",
                 rate_per_second: float = 4.0, burst: int = 8, concurrency: int = 3,
                 budget: RequestBudget | None = None, retry: RetryPolicy | None = None,
                 timeout: float = 10.0, offline: bool = False) -> None:
        if not offline and not (read_token or api_key):
            raise AuthError("A TMDB read access token or API key is required for online mode")
        self.store = store
        self.transport = transport
        self.clock = clock
        self.language = language
        self.offline = offline
        self.timeout = timeout
        self.budget = budget or RequestBudget(None)
        self.retry = retry or RetryPolicy()
        self.limiter = RateLimiter(rate_per_second, burst, clock)
        self.breaker = CircuitBreaker(threshold=5, cooldown=300.0, clock=clock)
        self.flight = SingleFlight()
        self.concurrency = concurrency
        self._slots = threading.BoundedSemaphore(concurrency)
        self._metrics_lock = threading.Lock()
        self.metrics = ProviderMetrics()
        self._headers = {"Accept": "application/json", "User-Agent": "CatalogDiscovery/0.2 (self-hosted)"}
        self._api_key = None
        if read_token:
            self._headers["Authorization"] = f"Bearer {read_token}"
        else:
            self._api_key = api_key
        self._auth_failed = False
        # Short-lived forward evidence only. Never use the 30-day candidate
        # cache as proof of a mapping or share evidence across clients.
        self._forward_lock = threading.Lock()
        self._forward: OrderedDict[tuple[MediaKey, str], Fetched] = OrderedDict()

    @classmethod
    def from_env(cls, store: DiscoveryStore, transport: Transport, clock: Clock, **kwargs) -> "TMDBClient":
        return cls(store, transport, clock, read_token=os.environ.get("TMDB_READ_ACCESS_TOKEN") or None,
                   api_key=os.environ.get("TMDB_API_KEY") or None, **kwargs)

    def _count(self, attr: str, amount: float = 1) -> None:
        with self._metrics_lock:
            setattr(self.metrics, attr, getattr(self.metrics, attr) + amount)

    @staticmethod
    def cache_key(path: str, params: Mapping[str, Any]) -> str:
        return path + "?" + urlencode(sorted((k, str(v)) for k, v in params.items()))

    def get(self, path: str, params: Mapping[str, Any] | None = None, *, ttl: float | None,
            alias: str | None = None, trim: Callable[[Any], Any] | None = None,
            cancel: CancelToken | None = None) -> Fetched:
        """Fetch JSON. ``ttl=None`` bypasses the HTTP cache (caller persists results itself)."""
        params = {"language": self.language, **(params or {})}
        key = self.cache_key(path, params)
        now = self.clock.time()
        cached = self.store.cache_get(key, now) if ttl is not None else None
        aliased = None
        if cached is None and alias and ttl is not None:
            # A date-relative query family: yesterday's page is an acceptable stand-in
            # offline or on failure; local filters re-apply today's date bounds.
            target = self.store.cache_alias(alias, now)
            aliased = self.store.cache_get(target, now) if target else None
        if self.offline:
            usable = cached or aliased
            if usable is None:
                raise CacheMiss(path)
            self._count("offline_hits")
            return Fetched(usable[0], "offline", usable[1])
        if cached is not None and cached[2] > now:
            self._count("cache_hits")
            return Fetched(cached[0], "cache", cached[1])

        def load() -> Fetched:
            data = self._fetch(path, params, cancel)
            if trim is not None:
                data = trim(data)
            fetched_at = self.clock.time()
            if ttl is not None:
                self.store.cache_put(key, data, fetched_at, ttl, alias=alias)
            return Fetched(data, "network", fetched_at)

        try:
            return self.flight.do(key, load)
        except (AuthError, Cancelled, NotFound, BadRequest):
            raise
        except ProviderError:
            usable = cached or aliased
            if usable is not None:
                self._count("stale_served")
                return Fetched(usable[0], "stale", usable[1])
            raise

    def candidate_details(self, key: MediaKey, trim: Callable, cancel: CancelToken | None) -> dict:
        """Hydrate an uncached semantic hit. Cache only the normal list projection on disk."""
        path = f"/{key.media_type.tmdb_path}/{key.tmdb_id}"
        result = self.get(path, {"append_to_response": "external_ids"}, ttl=None, cancel=cancel)
        data = result.data
        if data.get("id") != key.tmdb_id:
            raise BadRequest("Unexpected title in details response")
        item = trim(data)
        self.store.cache_put(self.cache_key(path, {"language": self.language}), item,
                             result.fetched_at, ENTITY_TTL["ok"])
        external = data.get("external_ids")
        if result.origin == "network" and isinstance(external, dict) and "imdb_id" in external:
            fields = ("title", "name", "release_date", "first_air_date", "runtime", "origin_country",
                      "production_countries", "episode_run_time", "imdb_id")
            details = {k: data[k] for k in fields if k in data}
            details["external_ids"] = {"imdb_id": external["imdb_id"]}
            with self._forward_lock:
                self._forward[key, self.language] = replace(result, data=details)
                if len(self._forward) > 256:
                    self._forward.popitem(last=False)
        return item

    def forward_details(self, key: MediaKey, cancel: CancelToken | None) -> Fetched:
        """Consume a recent combined response once. All resolver checks still apply."""
        if cancel is not None:
            cancel.raise_if_cancelled()
        with self._forward_lock:
            result = self._forward.pop((key, self.language), None)
        if result and 0 <= self.clock.time() - result.fetched_at < 300:
            return result
        path = f"/{key.media_type.tmdb_path}/{key.tmdb_id}"
        return self.get(path, {"append_to_response": "external_ids"}, ttl=None, cancel=cancel)

    def _fetch(self, path: str, params: Mapping[str, Any], cancel: CancelToken | None) -> Any:
        if self._auth_failed:
            raise AuthError("TMDB rejected the credentials earlier in this run")
        query = dict(params)
        if self._api_key:
            query["api_key"] = self._api_key
        url = BASE_URL + path + "?" + urlencode(sorted(query.items()))
        family = _endpoint_family(path)
        last_error: ProviderError | None = None
        for attempt in range(self.retry.max_attempts):
            if cancel is not None:
                cancel.raise_if_cancelled()
            self.breaker.check()
            self.budget.consume()
            delay = None
            with self._slots:
                self._count("waited", self.limiter.acquire(cancel) or 0)
                self._count("requests")
                with self._metrics_lock:
                    self.metrics.by_endpoint[family] = self.metrics.by_endpoint.get(family, 0) + 1
                try:
                    response = self.transport.get(url, self._headers, self.timeout)
                except TransientError as error:
                    response, last_error = None, error
            if response is not None:
                self._count("bytes_received", len(response.body))
                status = response.status
                if status == 200:
                    try:
                        data = json.loads(response.body)
                    except ValueError:
                        last_error = TransientError(f"{family}: invalid JSON")
                    else:
                        self.breaker.success()
                        return data
                elif status in (401, 403):
                    self._auth_failed = True
                    raise AuthError(f"{family}: TMDB returned HTTP {status}")
                elif status == 404:
                    self.breaker.success()
                    raise NotFound(family)
                elif status == 429:
                    self._count("rate_limited")
                    delay = self.retry.retry_after(response.headers, self.clock)
                    if delay is None:
                        delay = self.retry.backoff(attempt)
                    self.limiter.pause(delay)
                    last_error = RateLimited(f"{family}: HTTP 429")
                elif status >= 500:
                    last_error = TransientError(f"{family}: HTTP {status}")
                else:
                    raise BadRequest(f"{family}: HTTP {status}")
            if attempt + 1 < self.retry.max_attempts:
                self._count("retries")
                seconds = delay if delay is not None else self.retry.backoff(attempt)
                self._count("retry_delay", seconds)
                self.clock.sleep(seconds, cancel)
        self._count("failures")
        self.breaker.failure()
        raise last_error or TransientError(family)


# ---------------------------------------------------------------- queries

@dataclass(frozen=True, slots=True)
class SourceQuery:
    """A provider candidate source. ``params`` may contain relative date tokens (@-60)."""

    kind: str                     # discover | trending | recommendations | similar | credits
    media_type: MediaType
    params: tuple[tuple[str, str], ...] = ()
    subject: int | None = None    # seed TMDB id or person id
    window: str | None = None     # trending: day | week
    role: str | None = None       # credits: director | cast
    pages: int = 1
    weight: float = 1.0
    label: str = ""

    @property
    def family(self) -> str:
        return f"{self.kind}:{self.media_type.value}:{self.subject}:{self.window}:{self.role}:" + urlencode(self.params)

    @property
    def path(self) -> str:
        p = self.media_type.tmdb_path
        if self.kind == "discover":
            return f"/discover/{p}"
        if self.kind == "trending":
            return f"/trending/{p}/{self.window or 'week'}"
        if self.kind in ("recommendations", "similar"):
            return f"/{p}/{int(self.subject)}/{self.kind}"
        if self.kind == "credits":
            return f"/person/{int(self.subject)}/{p}_credits"
        raise ValueError(self.kind)

    def with_pages(self, pages: int) -> "SourceQuery":
        return replace(self, pages=max(1, min(pages, MAX_PAGE)))

    @property
    def ttl(self) -> float:
        if self.kind == "discover":
            return TTL["discover_dated"] if any(v.startswith("@") for _, v in self.params) else TTL["discover"]
        return TTL[self.kind]


SORTS = {
    MediaType.MOVIE: {"popularity": "popularity.desc", "rating": "vote_average.desc", "votes": "vote_count.desc",
                      "newest": "primary_release_date.desc", "oldest": "primary_release_date.asc",
                      "revenue": "revenue.desc"},
    MediaType.SERIES: {"popularity": "popularity.desc", "rating": "vote_average.desc", "votes": "vote_count.desc",
                       "newest": "first_air_date.desc", "oldest": "first_air_date.asc"},
}


def _num(value: float) -> str:
    return f"{value:g}"


def _server_clauses(name: str, clauses) -> str | None:
    """Comma = AND, pipe = OR (TMDB discover). Mixed CNF is not expressible safely."""
    if not clauses:
        return None
    singles = [next(iter(c)) for c in clauses if len(c) == 1]
    multis = [c for c in clauses if len(c) > 1]
    if not multis:
        return ",".join(str(i) for i in sorted(singles))
    if len(multis) == 1 and not singles:
        return "|".join(str(i) for i in sorted(multis[0]))
    raise CompileError(f"{name}: cannot express {clauses} in one TMDB parameter")


def compile_discover(media_type: MediaType, filters: Filters, *, sort: str = "popularity",
                     release_types: Iterable[int] | None = None, region: str | None = None,
                     extra: Mapping[str, str] | None = None) -> tuple[tuple[str, str], ...]:
    """Translate provider-neutral filters to /discover parameters.

    Anything :meth:`Filters.matches` can re-check locally may be narrowed or omitted
    server-side; anything it cannot check must be expressed exactly or rejected.
    """
    if not filters.satisfiable():
        raise CompileError("Filters are unsatisfiable")
    movie = media_type is MediaType.MOVIE
    params: dict[str, str] = {"include_adult": "false", "sort_by": SORTS[media_type][sort]}
    if movie:
        params["include_video"] = "false"
    else:
        params["include_null_first_air_dates"] = "false"

    genres = tuple(filters.genres)
    singles = [c for c in genres if len(c) == 1]
    multis = [c for c in genres if len(c) > 1]
    if genres:
        # Genres are verified locally, so a partial server constraint is safe.
        params["with_genres"] = (",".join(str(next(iter(c))) for c in singles) if singles
                                 else "|".join(str(i) for i in sorted(multis[0])))
    if filters.genres_none:
        params["without_genres"] = ",".join(str(i) for i in sorted(filters.genres_none))

    release_types = tuple(sorted(set(release_types or ())))
    if movie and release_types:
        if not region:
            raise CompileError("with_release_type needs a region, otherwise any country's release matches")
        params["with_release_type"] = "|".join(str(t) for t in release_types)
        params["region"] = region
        low, high = "release_date.gte", "release_date.lte"
        params["sort_by"] = params["sort_by"].replace("primary_release_date", "release_date")
    elif movie:
        low, high = "primary_release_date.gte", "primary_release_date.lte"
    else:
        low, high = "first_air_date.gte", "first_air_date.lte"
    if filters.date_min:
        params[low] = filters.date_min
    if filters.date_max:
        params[high] = filters.date_max

    if len(filters.languages) == 1:
        params["with_original_language"] = next(iter(filters.languages))
    if len(filters.countries) == 1:
        params["with_origin_country"] = next(iter(filters.countries))
    elif len(filters.countries) > 1 and movie:
        raise CompileError("Several origin countries cannot be verified on movie list items")
    for key, value in (("vote_average.gte", filters.rating_min), ("vote_average.lte", filters.rating_max),
                       ("vote_count.gte", filters.votes_min), ("vote_count.lte", filters.votes_max),
                       ("with_runtime.gte", filters.runtime_min), ("with_runtime.lte", filters.runtime_max)):
        if value is not None:
            params[key] = _num(value)
    for name, clauses in (("with_keywords", filters.keywords), ("with_companies", filters.companies),
                          ("with_people", filters.people)):
        value = _server_clauses(name, clauses)
        if value:
            if name == "with_people" and not movie:
                raise CompileError("discover/tv has no with_people parameter")
            params[name] = value
    if filters.keywords_none:
        params["without_keywords"] = ",".join(str(i) for i in sorted(filters.keywords_none))
    params.update(extra or {})
    return tuple(sorted(params.items()))


def discover(media_type: MediaType, filters: Filters, *, sort: str = "popularity", pages: int = 2,
             label: str = "discover", weight: float = 1.0, **kwargs) -> SourceQuery:
    return SourceQuery("discover", media_type, compile_discover(media_type, filters, sort=sort, **kwargs),
                       pages=pages, label=label, weight=weight)


def materialize(params: Iterable[tuple[str, str]], today: date) -> dict[str, str]:
    return {k: (resolve_date(v, today) if v.startswith("@") else v) for k, v in params}


# ---------------------------------------------------------------- normalization

_LIST_FIELDS = ("id", "title", "name", "original_title", "original_name", "original_language",
                "release_date", "first_air_date", "genre_ids", "vote_average", "vote_count", "popularity",
                "adult", "origin_country", "media_type", "poster_path")
_CREDIT_FIELDS = ("character", "job", "department", "order", "episode_count")


def _trim_item(item: Mapping[str, Any], credit: bool = False) -> dict[str, Any]:
    out = {k: item[k] for k in _LIST_FIELDS if k in item and item[k] not in (None, "")}
    out["art"] = bool(item.get("poster_path"))
    if credit:
        out.update({k: item[k] for k in _CREDIT_FIELDS if k in item and item[k] is not None})
    return out


def trim_list(data: Mapping[str, Any]) -> dict[str, Any]:
    return {"page": data.get("page", 1), "total_pages": data.get("total_pages", 1),
            "results": [_trim_item(i) for i in data.get("results") or [] if isinstance(i, dict) and "id" in i]}


def trim_credits(data: Mapping[str, Any]) -> dict[str, Any]:
    return {role: [_trim_item(i, True) for i in data.get(role) or [] if isinstance(i, dict) and "id" in i]
            for role in ("cast", "crew")}


def candidate_from(item: Mapping[str, Any], media_type: MediaType) -> Candidate | None:
    try:
        tmdb_id = int(item["id"])
    except (KeyError, TypeError, ValueError):
        return None
    movie = media_type is MediaType.MOVIE
    title = item.get("title" if movie else "name") or item.get("name") or item.get("title")
    if not title:
        return None
    released = item.get("release_date" if movie else "first_air_date") or None
    if released and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", released):
        released = None
    return Candidate(
        key=MediaKey(media_type, tmdb_id), title=str(title),
        original_title=str(item.get("original_title" if movie else "original_name") or ""),
        original_language=str(item.get("original_language") or ""), release_date=released,
        genre_ids=tuple(int(g) for g in item.get("genre_ids") or ()),
        vote_average=float(item.get("vote_average") or 0.0), vote_count=int(item.get("vote_count") or 0),
        popularity=float(item.get("popularity") or 0.0), adult=bool(item.get("adult", False)),
        has_artwork=bool(item.get("art", True)), countries=tuple(item.get("origin_country") or ()),
        poster_path=item.get("poster_path") if isinstance(item.get("poster_path"), str) else None,
    )


_SELF_ROLE = re.compile(r"\b(himself|herself|themselves|self|narrator|host|voice)\b", re.I)


@dataclass(frozen=True, slots=True)
class Pool:
    query: SourceQuery
    items: tuple[Candidate, ...]
    pages: int
    complete: bool
    origin: str
    fetched_at: float
    total_pages: int = 1
    # Aligned with items. Semantic fetches may be reordered and have gaps.
    source_positions: tuple[int, ...] = ()

    @property
    def more_available(self) -> bool:
        return self.query.kind != "credits" and self.pages < min(self.total_pages, MAX_PAGE)


# ---------------------------------------------------------------- entities

@dataclass(frozen=True, slots=True)
class EntityNeed:
    kind: str                       # person | company | keyword | movie | tv
    query: str
    year: int | None = None
    department: str | None = None   # person: Directing | Acting | Writing ...
    country: str | None = None      # company disambiguation

    @property
    def cache_query(self) -> str:
        return "|".join((normalize_name(self.query), str(self.year or ""), self.department or "", self.country or ""))


@dataclass(frozen=True, slots=True)
class EntityRef:
    kind: str
    id: int
    name: str


def normalize_name(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.replace("’", "'").replace("–", "-").replace("—", "-").replace("&", "and")
    # hyphens compare as spaces: TMDB lists "Bong Joon Ho" for "Bong Joon-ho" (P7.9 stage 2); still an exact match
    return re.sub(r"\s+", " ", re.sub(r"[^\w' ]", " ", text.casefold())).strip()


# ---------------------------------------------------------------- provider

DOMINANCE = 20.0     # the chosen candidate must be this many times more popular than every other exact match


def _dominant(need: EntityNeed, exact: list[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """Conservative resolution of duplicate exact matches (P7.9).

    Name, media type (endpoint), release year and department have already matched. A candidate is accepted
    only if it is >= DOMINANCE times as popular as every other exact match *and* carries its own corroborating
    evidence: a real audience (vote_count >= 50) for titles; a known-for record in the requested department
    for people. Companies keep the strict rule. Anything else stays ambiguous. Identities of the titles these
    entities lead to are still IMDb-verified exactly as before."""
    if need.kind not in ("movie", "tv", "person"):
        return None
    ranked = sorted(exact, key=lambda r: -float(r.get("popularity") or 0.0))
    top, rest = ranked[0], ranked[1:]
    top_pop = float(top.get("popularity") or 0.0)
    if top_pop <= 0 or any(float(r.get("popularity") or 0.0) * DOMINANCE > top_pop for r in rest):
        return None
    if need.kind in ("movie", "tv"):
        return top if int(top.get("vote_count") or 0) >= 50 else None
    known = top.get("known_for") or []
    return top if top_pop >= 1.0 and known and (not need.department or top.get("known_for_department") == need.department) \
        else None


class TMDBProvider:
    name = "tmdb"

    def __init__(self, client: TMDBClient, *, region: str = "US") -> None:
        self.client = client
        self.region = region

    @property
    def offline(self) -> bool:
        return self.client.offline

    # ---- pools

    def pool(self, query: SourceQuery, today: date, cancel: CancelToken | None = None) -> Pool:
        if query.kind == "credits":
            return self._credits_pool(query, today, cancel)
        items: list[Candidate] = []
        seen: set[MediaKey] = set()
        origin, fetched_at, pages_read, total_pages = "cache", 0.0, 0, 1
        for page in range(1, query.pages + 1):
            if page > total_pages:
                break
            params = materialize(query.params, today)
            params["page"] = str(page)
            alias = query.family + f"&page={page}" if any(v.startswith("@") for _, v in query.params) else None
            try:
                fetched = self.client.get(query.path, params, ttl=query.ttl, alias=alias, trim=trim_list, cancel=cancel)
            except CacheMiss:
                if page == 1:
                    raise
                break
            except ProviderError:
                if page == 1:
                    raise
                break  # keep the pages already obtained; pool marked incomplete
            pages_read = page
            origin = _worst(origin, fetched.origin)
            fetched_at = max(fetched_at, fetched.fetched_at)
            total_pages = min(int(fetched.data.get("total_pages") or 1), MAX_PAGE)
            for raw in fetched.data.get("results", []):
                candidate = candidate_from(raw, query.media_type)
                if candidate and candidate.key not in seen:
                    seen.add(candidate.key)
                    items.append(candidate)
        complete = pages_read >= min(query.pages, total_pages)
        return Pool(query, tuple(items), pages_read, complete, origin, fetched_at, total_pages)

    def _credits_pool(self, query: SourceQuery, today: date, cancel: CancelToken | None) -> Pool:
        fetched = self.client.get(query.path, {}, ttl=query.ttl, trim=trim_credits, cancel=cancel)
        movie = query.media_type is MediaType.MOVIE
        if query.role == "director":
            raw = [c for c in fetched.data.get("crew", []) if c.get("job") == "Director"]
        elif query.role == "cast":
            raw = []
            for c in fetched.data.get("cast", []):
                if _SELF_ROLE.search(str(c.get("character") or "")):
                    continue
                if movie and int(c.get("order", 99)) > 3:
                    continue  # "Starring" means top billing, not cameos
                if not movie and int(c.get("episode_count", 0)) < 6:
                    continue  # guest appearances are not "starring"
                raw.append(c)
        else:
            raise ValueError(f"Unknown credit role {query.role!r}")
        items: dict[MediaKey, Candidate] = {}
        for entry in raw:
            candidate = candidate_from(entry, query.media_type)
            if candidate and candidate.key not in items:
                items[candidate.key] = candidate
        ordered = sorted(items.values(), key=lambda c: (-c.popularity, c.key.tmdb_id))
        return Pool(query, tuple(ordered), 1, True, fetched.origin, fetched.fetched_at)

    # ---- entities

    def lookup_entity(self, need: EntityNeed) -> EntityRef | None:
        """Offline: previously resolved entity, or None (unresolved/ambiguous/missing)."""
        row = self.client.store.entity_get(need.kind, need.cache_query, self.client.clock.time(), include_expired=True)
        if row and row["status"] == "ok":
            return EntityRef(need.kind, int(row["id"]), row["name"])
        return None

    def resolve_entity(self, need: EntityNeed, cancel: CancelToken | None = None) -> EntityRef | None:
        store, now = self.client.store, self.client.clock.time()
        row = store.entity_get(need.kind, need.cache_query, now)
        if row is not None:
            return EntityRef(need.kind, int(row["id"]), row["name"]) if row["status"] == "ok" else None
        if self.offline:
            return self.lookup_entity(need)
        params: dict[str, str] = {"query": need.query, "page": "1"}
        if need.kind in ("person", "movie", "tv"):
            params["include_adult"] = "false"
        if need.kind == "movie" and need.year:
            params["primary_release_year"] = str(need.year)
        if need.kind == "tv" and need.year:
            params["first_air_date_year"] = str(need.year)
        fetched = self.client.get(f"/search/{need.kind}", params, ttl=TTL["search"], cancel=cancel)
        status, ref, detail = self._match_entity(need, fetched.data.get("results") or [])
        store.entity_put(need.kind, need.cache_query, status, ref.id if ref else None, ref.name if ref else None,
                         detail, self.client.clock.time(), ENTITY_TTL["ok" if ref else "negative"])
        return ref

    @staticmethod
    def _match_entity(need: EntityNeed, results: list[Mapping[str, Any]]) -> tuple[str, EntityRef | None, str]:
        wanted = normalize_name(need.query)

        def names(r):
            return {normalize_name(str(r.get(k) or "")) for k in ("name", "title", "original_name", "original_title")}

        exact = [r for r in results if wanted in names(r)]
        if need.kind == "person" and need.department:
            exact = [r for r in exact if r.get("known_for_department") == need.department]
        if need.kind in ("movie", "tv") and need.year:
            field_name = "release_date" if need.kind == "movie" else "first_air_date"
            exact = [r for r in exact if str(r.get(field_name) or "")[:4] == str(need.year)]
        if need.kind == "company" and len(exact) > 1 and need.country:
            exact = [r for r in exact if r.get("origin_country") == need.country]
        if not exact:
            return "missing", None, "no exact match"
        if len(exact) > 1:
            dominant = _dominant(need, exact)
            if dominant is None:
                return "ambiguous", None, "ids=" + ",".join(str(r.get("id")) for r in exact[:5])
            r = dominant
            others = ",".join(str(x.get("id")) for x in exact if x is not r)[:120]
            return "ok", EntityRef(need.kind, int(r["id"]), str(r.get("name") or r.get("title"))), \
                f"dominant over ids={others}"
        r = exact[0]
        return "ok", EntityRef(need.kind, int(r["id"]), str(r.get("name") or r.get("title"))), ""

    # ---- vocabulary check (live verification helper)

    def verify_genres(self, cancel: CancelToken | None = None) -> dict[str, list[str]]:
        problems: dict[str, list[str]] = {}
        for media_type, table in ((MediaType.MOVIE, MOVIE_GENRES), (MediaType.SERIES, TV_GENRES)):
            data = self.client.get(f"/genre/{media_type.tmdb_path}/list", {}, ttl=TTL["genres"], cancel=cancel).data
            remote = {int(g["id"]): g["name"] for g in data.get("genres", [])}
            issues = [f"{gid}: local {name!r} remote {remote.get(gid)!r}" for gid, name in table.items()
                      if remote.get(gid) != name]
            issues += [f"{gid}: new remote genre {name!r}" for gid, name in remote.items() if gid not in table]
            if issues:
                problems[media_type.value] = issues
        return problems


def _worst(a: str, b: str) -> str:
    order = {"network": 0, "cache": 1, "offline": 2, "stale": 3}
    return a if order.get(a, 0) >= order.get(b, 0) else b


# ---------------------------------------------------------------- identities

class IdentityResolver:
    """Resolve verified IMDb ids using TMDB's documented external id mechanisms.

    Forward: ``/{movie,tv}/{id}?append_to_response=external_ids`` (one request also
    yields runtime and origin countries for local filter verification).
    Reverse (``reverse_verify=True``, default): ``/find/{imdb}?external_source=imdb_id``
    must return exactly this TMDB entity in the matching media array and nothing in
    the other one. Any disagreement is recorded as MISMATCH/AMBIGUOUS, never accepted.
    """

    def __init__(self, client: TMDBClient, *, reverse_verify: bool = True, workers: int | None = None) -> None:
        self.client = client
        self.store = client.store
        self.reverse_verify = reverse_verify
        self.workers = workers or client.concurrency

    def lookup(self, keys: Iterable[MediaKey]) -> dict[MediaKey, Identity]:
        """Offline: stored identities, including ones past their refresh time."""
        return self.store.identities_get(keys, self.client.clock.time(), include_expired=True)

    def resolve(self, keys: Iterable[MediaKey], cancel: CancelToken | None = None) -> dict[MediaKey, Identity]:
        # With a partial allowance verify promising candidates first, not the smallest provider IDs.
        keys = list(dict.fromkeys(keys)) if self.client.budget.shared else sorted(set(keys))
        now = self.client.clock.time()
        found = self.store.identities_get(keys, now)
        missing = [k for k in keys if k not in found]
        if not missing or self.client.offline:
            if missing:
                found.update(self.lookup(missing))
            return found
        stop = threading.Event()
        lock = threading.Lock()
        resolved: list[tuple[Identity, float]] = []

        def work(key: MediaKey) -> None:
            if stop.is_set():
                return
            try:
                identity = self._resolve_one(key, cancel)
            except (BudgetExhausted, CircuitOpen, AuthError, Cancelled):
                stop.set()
                return
            ttl = (IDENTITY_TTL["verified"] if identity.status is IdentityStatus.VERIFIED
                   else IDENTITY_TTL["error"] if identity.status is IdentityStatus.ERROR
                   else IDENTITY_TTL["negative"])
            with lock:
                resolved.append((identity, identity.checked_at + ttl))

        with ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="identity") as pool:
            list(pool.map(work, missing))
        resolved = self._collisions(resolved)
        self.store.identities_put(resolved)
        found.update({identity.key: identity for identity, _ in resolved})
        stale = [k for k in missing if k not in found]
        if stale:
            found.update(self.lookup(stale))  # keep last known mapping when this run could not refresh it
        if cancel is not None:
            cancel.raise_if_cancelled()
        return found

    def _resolve_one(self, key: MediaKey, cancel: CancelToken | None) -> Identity:
        now = self.client.clock.time()
        try:
            result = self.client.forward_details(key, cancel)
            data = result.data
            now = result.fetched_at
        except NotFound:
            return Identity(key, IdentityStatus.MISSING, checked_at=now, reason="tmdb_not_found")
        except (RateLimited, TransientError, BadRequest) as error:
            return Identity(key, IdentityStatus.ERROR, checked_at=now, reason=type(error).__name__)
        movie = key.media_type is MediaType.MOVIE
        title = data.get("title" if movie else "name")
        released = str(data.get("release_date" if movie else "first_air_date") or "")
        year = int(released[:4]) if released[:4].isdigit() else None
        if movie:
            runtime = data.get("runtime") or None
            countries = tuple(data.get("origin_country") or
                              [c.get("iso_3166_1") for c in data.get("production_countries") or [] if c.get("iso_3166_1")])
        else:
            runs = [int(r) for r in data.get("episode_run_time") or [] if r]
            runtime = int(statistics.median(runs)) if runs else None
            countries = tuple(data.get("origin_country") or ())
        base = dict(key=key, title=title, year=year, runtime=runtime, countries=countries, checked_at=now)
        candidates = {str(v).strip() for v in ((data.get("imdb_id") if movie else None),
                                               (data.get("external_ids") or {}).get("imdb_id")) if v}
        if not candidates:
            return Identity(status=IdentityStatus.MISSING, reason="no_imdb_id", **base)
        if len(candidates) > 1:
            return Identity(status=IdentityStatus.AMBIGUOUS, reason="conflicting_tmdb_fields", **base)
        imdb_id = candidates.pop()
        if not IMDB_ID.fullmatch(imdb_id):
            return Identity(status=IdentityStatus.INVALID, reason="bad_format", **base)
        if not self.reverse_verify:
            return Identity(status=IdentityStatus.VERIFIED, imdb_id=imdb_id, reason="forward_only", **base)
        try:
            found = self.client.get(f"/find/{quote(imdb_id)}", {"external_source": "imdb_id"}, ttl=None,
                                    cancel=cancel).data
        except NotFound:
            return Identity(status=IdentityStatus.MISMATCH, imdb_id=imdb_id, reason="find_not_found", **base)
        except (RateLimited, TransientError, BadRequest) as error:
            return Identity(status=IdentityStatus.ERROR, imdb_id=imdb_id, reason=type(error).__name__, **base)
        same_items = found.get("movie_results" if movie else "tv_results") or []
        same = [int(r.get("id", -1)) for r in same_items]
        other = found.get("tv_results" if movie else "movie_results") or []
        if key.tmdb_id not in same:
            return Identity(status=IdentityStatus.MISMATCH, imdb_id=imdb_id,
                            reason="find_points_elsewhere:" + ",".join(map(str, same[:3])), **base)
        if len(same) > 1:
            return Identity(status=IdentityStatus.AMBIGUOUS, imdb_id=imdb_id, reason="find_multiple", **base)
        if other:
            # AIOMetadata resolves an external item by (type, id), so a cross-type duplicate is only a
            # problem if it, rather than our entity, plausibly owns the IMDb id. Live data showed stray
            # user-created duplicates (e.g. a "movie" carrying a series' id); accept only clear dominance.
            mine = int(next(r for r in same_items if int(r.get("id", -1)) == key.tmdb_id).get("vote_count") or 0)
            theirs = max(int(o.get("vote_count") or 0) for o in other)
            if mine >= max(5, 3 * theirs):
                return Identity(status=IdentityStatus.VERIFIED, imdb_id=imdb_id,
                                reason=f"forward+reverse;cross_type_duplicate_ignored:{mine}v{theirs}", **base)
            return Identity(status=IdentityStatus.AMBIGUOUS, imdb_id=imdb_id,
                            reason=f"find_cross_type:{mine}v{theirs}", **base)
        return Identity(status=IdentityStatus.VERIFIED, imdb_id=imdb_id, reason="forward+reverse", **base)

    def _collisions(self, resolved: list[tuple[Identity, float]]) -> list[tuple[Identity, float]]:
        """Two TMDB entities of one type claiming one IMDb id: neither is trustworthy."""
        by_imdb: dict[tuple[MediaType, str], list[Identity]] = {}
        for identity, _ in resolved:
            if identity.status is IdentityStatus.VERIFIED and identity.imdb_id:
                by_imdb.setdefault((identity.key.media_type, identity.imdb_id), []).append(identity)
        bad: dict[MediaKey, Identity] = {}
        for (media_type, imdb_id), fresh in by_imdb.items():
            stored = [i for i in self.store.identities_by_imdb(imdb_id, media_type)
                      if i.status is IdentityStatus.VERIFIED]
            claimants = {i.key: i for i in stored + fresh}
            if len(claimants) > 1:
                for identity in claimants.values():
                    bad[identity.key] = replace(identity, status=IdentityStatus.AMBIGUOUS, reason="imdb_shared")
        if not bad:
            return resolved
        out = [(bad.get(identity.key, identity), expires) for identity, expires in resolved]
        known = {identity.key for identity, _ in out}
        out += [(identity, identity.checked_at + IDENTITY_TTL["negative"]) for key, identity in bad.items()
                if key not in known]
        return out
