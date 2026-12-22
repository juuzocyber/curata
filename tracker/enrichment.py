from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

from discovery.model import IdentityStatus, MediaKey, MediaType
from discovery.net import (AuthError, BudgetExhausted, CacheMiss, Cancelled, CircuitOpen, NotFound,
                           ProviderError, RateLimited)
from discovery.storage import HARD_MAX_AGE


DETAIL_TTL = 30 * 86400
WRITING_JOBS = {"Writer", "Screenplay", "Story", "Teleplay"}


@dataclass(frozen=True, slots=True)
class Person:
    id: int
    name: str


@dataclass(frozen=True, slots=True)
class EnrichedTitle:
    key: MediaKey
    title: str
    year: int | None
    genres: tuple[int, ...] = ()
    language: str = ""
    countries: tuple[str, ...] = ()
    actors: tuple[Person, ...] = ()
    directors: tuple[Person, ...] = ()
    identity_evidence: str = "tracker_id_only"
    creators: tuple[Person, ...] = ()
    writers: tuple[Person, ...] = ()
    studios: tuple[Person, ...] = ()


def _person(entry):
    person_id, name = entry.get("id"), entry.get("name")
    return Person(person_id, name) if type(person_id) is int and person_id > 0 and isinstance(name, str) and name else None


def _public_details(data):
    if not isinstance(data, dict):
        raise ProviderError("Unexpected detail response.")
    fields = ("id", "title", "name", "release_date", "first_air_date", "genres", "original_language",
              "origin_country", "production_countries", "imdb_id", "external_ids")
    result = {key: data[key] for key in fields if key in data}
    # Keep this separate from discovery candidate fields. Tracker details must
    # never become eligible discovery candidates by acquiring a poster_path.
    if data.get("adult") is False and isinstance(data.get("poster_path"), str):
        result["profile_artwork"] = {"adult": False, "poster_path": data["poster_path"]}
    credits = data.get("credits") or {}
    for field in ("created_by", "production_companies"):
        result[field] = [{"id": p.get("id"), "name": p.get("name")}
                         for p in (data.get(field) or [])[:8] if isinstance(p, dict)]
    result["credits"] = {
        "cast": [{"id": p.get("id"), "name": p.get("name")} for p in (credits.get("cast") or [])[:5]],
        "crew": [{"id": p.get("id"), "name": p.get("name"), "job": p["job"]}
                 for p in credits.get("crew") or [] if p.get("job") in WRITING_JOBS | {"Director"}][:16],
    }
    return result


class CachedTMDB:
    """Resolve typed tracker IDs against cached TMDB evidence and enrich their features."""

    def __init__(self, client=None, *, cancel=None):
        self.client = client
        self.cancel = cancel

    def resolve(self, media):
        return self.lookup(media).title

    def lookup(self, media, *, cache_only=False):
        attempt = _Lookup(self.client, self.cancel, cache_only)
        attempt.title = attempt.resolve(media)
        return attempt


class _Lookup:
    """One independent resolution. Missing information differs from a contradictory identity."""

    def __init__(self, client, cancel, cache_only):
        self.client = client
        self.cancel = cancel
        self.cache_only = cache_only
        self.status = "ready"
        self.stop = None
        self.stale = False
        self.title = None

    def _get(self, path, params, *, trim=None):
        if self.cancel:
            self.cancel.raise_if_cancelled()
        if self.client is None:
            self.status = "pending"
            return None
        if self.cache_only:
            now = self.client.clock.time()
            key = self.client.cache_key(path, {"language": self.client.language, **params})
            found = self.client.store.cache_get(key, now)
            if not found:
                self.status = "pending"
                return None
            if found[2] <= now:
                self.stale = True
                if self.status == "ready":
                    self.status = "stale"
            return found[0]
        try:
            result = self.client.get(path, params, ttl=DETAIL_TTL, trim=trim, cancel=self.cancel)
            if result.origin == "stale":
                self.status = "transient"
            return result.data
        except Cancelled:
            raise
        except NotFound:
            if trim:
                self.status = "missing"
        except (AuthError, BudgetExhausted, RateLimited, CircuitOpen) as error:
            self.stop = type(error).__name__
            self.status = "pending"
        except CacheMiss:
            self.status = "pending"
        except ProviderError:
            self.status = "transient"
        return None

    def _find(self, media_type, source, value):
        if not value or self.stop:
            return None, False
        result = self._get(f"/find/{quote(str(value), safe='')}", {"external_source": source})
        if result is None:
            return None, False
        if not isinstance(result, dict):
            self.status = "transient"
            return None, False
        expected = "movie_results" if media_type is MediaType.MOVIE else "tv_results"
        other = "tv_results" if media_type is MediaType.MOVIE else "movie_results"
        matches = {row["id"] for row in result.get(expected) or [] if type(row.get("id")) is int and row["id"] > 0}
        conflict = bool(result.get(other)) or len(matches) > 1
        return (MediaKey(media_type, matches.pop()) if len(matches) == 1 and not conflict else None), conflict

    def _conflict(self):
        self.status = "conflict"
        return None

    def resolve(self, media):
        key = MediaKey(media.type, media.tmdb) if media.tmdb else None
        prior = None
        external_match = False
        if self.client is not None and media.imdb:
            now = self.client.clock.time()
            matches = [item for item in self.client.store.identities_by_imdb(media.imdb, media.type)
                       if item.status is IdentityStatus.VERIFIED and now - item.checked_at <= HARD_MAX_AGE]
            if len(matches) > 1 or (matches and key and matches[0].key != key):
                return self._conflict()
            if matches:
                prior = matches[0]
                key = prior.key
                external_match = True
        if key is None:
            imdb_key, imdb_conflict = self._find(media.type, "imdb_id", media.imdb)
            tvdb_key, tvdb_conflict = self._find(media.type, "tvdb_id", media.tvdb)
            if imdb_conflict or tvdb_conflict or (imdb_key and tvdb_key and imdb_key != tvdb_key):
                return self._conflict()
            key = imdb_key or tvdb_key
            external_match = key is not None
        if key is None:
            if not media.imdb and not media.tvdb:
                self.status = "insufficient"
            elif self.status == "ready":
                self.status = "missing"
            return None
        if self.client is not None:
            stored = self.client.store.identities_get([key], self.client.clock.time(), include_expired=True).get(key)
            if stored and stored.status in {IdentityStatus.INVALID, IdentityStatus.MISMATCH, IdentityStatus.AMBIGUOUS}:
                return self._conflict()
            if stored and media.imdb and stored.imdb_id and stored.imdb_id != media.imdb:
                return self._conflict()
            prior = prior or stored
        details = self._get(f"/{key.media_type.tmdb_path}/{key.tmdb_id}",
                            {"append_to_response": "external_ids,credits"}, trim=_public_details) if not self.stop else None
        if self.status == "missing":
            return None
        external = (details or {}).get("external_ids") or {}
        if (details and details.get("imdb_id") and external.get("imdb_id")
                and details["imdb_id"] != external["imdb_id"]):
            return self._conflict()
        supplied = {"imdb_id": media.imdb, "tvdb_id": media.tvdb}
        for source, value in supplied.items():
            if not value:
                continue
            actual = external.get(source) or (details or {}).get(source)
            if actual and str(actual) != str(value):
                return self._conflict()
            if actual:
                external_match = True
            if not actual and not (source == "imdb_id" and prior and prior.imdb_id == value) and (
                    details is not None or self.cache_only or (self.client and self.client.offline)):
                found, conflict = self._find(media.type, source, value)
                if conflict or (found and found != key):
                    return self._conflict()
                external_match |= found == key
        if details is None:
            return EnrichedTitle(key, (prior.title if prior else None) or media.title,
                                 (prior.year if prior else None) or media.year,
                                 countries=prior.countries if prior else (),
                                 identity_evidence="external_id_match" if external_match else "tracker_id_only")
        title_field = "title" if media.type is MediaType.MOVIE else "name"
        if details.get("id") != key.tmdb_id or not isinstance(details.get(title_field), str):
            return self._conflict()
        release = details.get("release_date") or details.get("first_air_date") or ""
        year = int(release[:4]) if isinstance(release, str) and release[:4].isdigit() else media.year
        countries = details.get("origin_country") or [c.get("iso_3166_1") for c in details.get("production_countries") or []]
        credits = details.get("credits") or {}
        def people(rows, jobs=None):
            return tuple(dict.fromkeys(p for row in rows or [] if (
                not jobs or row.get("job") in jobs) and (p := _person(row))))

        actors = people((credits.get("cast") or [])[:5])
        directors = people(credits.get("crew"), {"Director"})
        return EnrichedTitle(key, details[title_field], year,
                             tuple(dict.fromkeys(row["id"] for row in details.get("genres", []) if type(row.get("id")) is int)),
                             details.get("original_language") or "", tuple(dict.fromkeys(c for c in countries if c)),
                             actors, directors, "external_id_match" if external_match else "tmdb_type_and_id",
                             people(details.get("created_by")), people(credits.get("crew"), WRITING_JOBS),
                             people(details.get("production_companies")))
