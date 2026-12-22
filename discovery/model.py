"""Provider-neutral data model: media identities, candidates, rows and provenance."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping


class MediaType(str, Enum):
    """Stremio/AIOMetadata media types. A TMDB id is only unique within a type."""

    MOVIE = "movie"
    SERIES = "series"

    @property
    def tmdb_path(self) -> str:
        return "movie" if self is MediaType.MOVIE else "tv"

    @property
    def noun(self) -> str:
        return "Movies" if self is MediaType.MOVIE else "Series"

    @classmethod
    def parse(cls, value: "str | MediaType") -> "MediaType":
        if isinstance(value, MediaType):
            return value
        text = str(value).strip().lower()
        if text in {"movie", "movies", "film"}:
            return cls.MOVIE
        if text in {"series", "tv", "show", "shows"}:
            return cls.SERIES
        raise ValueError(f"Unknown media type: {value!r}")


@dataclass(frozen=True, slots=True, order=True)
class MediaKey:
    """Canonical internal identity: (media type, TMDB id)."""

    media_type: MediaType
    tmdb_id: int

    def __str__(self) -> str:
        return f"{self.media_type.value}/{self.tmdb_id}"

    @classmethod
    def parse(cls, text: str) -> "MediaKey":
        kind, _, number = text.partition("/")
        if not number.isdigit():
            raise ValueError(f"Invalid media key: {text!r}")
        return cls(MediaType.parse(kind), int(number))


IMDB_ID = re.compile(r"tt\d{7,10}\Z")


class IdentityStatus(str, Enum):
    VERIFIED = "verified"      # TMDB external id + reverse /find confirmation (or forward-only when configured)
    MISSING = "missing"        # TMDB has no IMDb id (or the TMDB entity no longer exists)
    INVALID = "invalid"        # TMDB returned something that is not an IMDb title id
    MISMATCH = "mismatch"      # reverse lookup does not point back to this TMDB entity/type
    AMBIGUOUS = "ambiguous"    # IMDb id maps to several TMDB entities or to both movie and TV
    ERROR = "error"            # transient failure; retried on a later refresh


class IdPolicy(str, Enum):
    """How a candidate may be represented in the external Stremio catalog."""

    IMDB_REQUIRED = "imdb_required"    # only verified tt ids (the path P0 proved end to end)
    IMDB_PREFERRED = "imdb_preferred"  # verified tt id, else tmdb:<id> (AIOMetadata-native form; verify live first)


@dataclass(frozen=True, slots=True)
class Identity:
    key: MediaKey
    status: IdentityStatus
    imdb_id: str | None = None
    title: str | None = None
    year: int | None = None
    runtime: int | None = None
    countries: tuple[str, ...] = ()
    checked_at: float = 0.0
    reason: str = ""

    def stremio_id(self, policy: IdPolicy) -> str | None:
        if self.status is IdentityStatus.VERIFIED and self.imdb_id:
            return self.imdb_id
        # Ambiguous or mismatched mappings are never represented, not even via tmdb:,
        # because the TMDB record itself is suspect (duplicate/merged entity).
        if policy is IdPolicy.IMDB_PREFERRED and self.status is IdentityStatus.MISSING:
            return f"tmdb:{self.key.tmdb_id}"
        return None


@dataclass(frozen=True, slots=True)
class Candidate:
    """A trimmed, normalized title from a provider list response."""

    key: MediaKey
    title: str
    original_title: str = ""
    original_language: str = ""
    release_date: str | None = None  # ISO YYYY-MM-DD (movie primary release / TV first air date)
    genre_ids: tuple[int, ...] = ()
    vote_average: float = 0.0
    vote_count: int = 0
    popularity: float = 0.0
    adult: bool = False
    has_artwork: bool = True
    countries: tuple[str, ...] = ()  # TV list items carry origin_country; movies only after enrichment
    poster_path: str | None = None

    @property
    def year(self) -> int | None:
        if self.release_date and len(self.release_date) >= 4 and self.release_date[:4].isdigit():
            return int(self.release_date[:4])
        return None


@dataclass(frozen=True, slots=True)
class SourceHit:
    """Where a candidate came from: which source query and at which position."""

    source: str
    position: int  # 0-based position in that source's ordering
    weight: float = 1.0


@dataclass(frozen=True, slots=True)
class RowItem:
    key: MediaKey
    stremio_id: str
    imdb_id: str | None
    title: str
    year: int | None
    rank: int
    score: float
    components: Mapping[str, float]
    sources: tuple[str, ...]
    poster_path: str | None = None

    def to_meta(self) -> dict[str, Any]:
        meta: dict[str, Any] = {
            "id": self.stremio_id,
            "type": self.key.media_type.value,
            "name": self.title,
            "posterShape": "poster",
        }
        if self.year:
            meta["releaseInfo"] = str(self.year)
        return meta

    def to_json(self) -> dict[str, Any]:
        return {
            "key": str(self.key), "stremio_id": self.stremio_id, "imdb_id": self.imdb_id,
            "title": self.title, "year": self.year, "rank": self.rank, "score": round(self.score, 6),
            "components": {k: round(v, 4) for k, v in sorted(self.components.items())},
            "sources": list(self.sources),
            **({"poster_path": self.poster_path} if self.poster_path else {}),
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "RowItem":
        return cls(
            key=MediaKey.parse(data["key"]), stremio_id=data["stremio_id"], imdb_id=data.get("imdb_id"),
            title=data["title"], year=data.get("year"), rank=int(data["rank"]), score=float(data["score"]),
            components=dict(data.get("components", {})), sources=tuple(data.get("sources", ())),
            poster_path=data.get("poster_path"),
        )


class RowStatus(str, Enum):
    FRESH = "fresh"                  # planned variant generated from cached pools
    FALLBACK = "fallback"            # a later alternative (variant/recipe) was used
    LAST_GOOD = "last_good"          # previous successful result reused verbatim (name + content)


@dataclass(frozen=True, slots=True)
class RowResult:
    """One generated row. Title and items always come from the same recipe variant."""

    profile: str
    group: str
    row_key: str
    generation: int
    media_type: MediaType
    recipe_id: str
    recipe_version: int
    params: Mapping[str, Any]
    title: str
    items: tuple[RowItem, ...]
    generated_at: float
    seed: str
    status: RowStatus = RowStatus.FRESH
    provenance: Mapping[str, Any] = field(default_factory=dict)

    @property
    def variant_key(self) -> str:
        return variant_key(self.recipe_id, self.params)

    def catalog_payload(self) -> dict[str, Any]:
        """The exact shape Agent 1's Publisher expects for one row."""
        return {"name": self.title, "metas": [item.to_meta() for item in self.items]}

    def to_json(self) -> dict[str, Any]:
        return {
            "profile": self.profile, "group": self.group, "row_key": self.row_key,
            "generation": self.generation, "media_type": self.media_type.value,
            "recipe_id": self.recipe_id, "recipe_version": self.recipe_version,
            "params": dict(self.params), "title": self.title,
            "items": [item.to_json() for item in self.items],
            "generated_at": self.generated_at, "seed": self.seed, "status": self.status.value,
            "provenance": dict(self.provenance),
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "RowResult":
        return cls(
            profile=data["profile"], group=data["group"], row_key=data["row_key"],
            generation=int(data["generation"]), media_type=MediaType.parse(data["media_type"]),
            recipe_id=data["recipe_id"], recipe_version=int(data["recipe_version"]),
            params=dict(data["params"]), title=data["title"],
            items=tuple(RowItem.from_json(item) for item in data["items"]),
            generated_at=float(data["generated_at"]), seed=data["seed"],
            status=RowStatus(data.get("status", "fresh")), provenance=dict(data.get("provenance", {})),
        )


def variant_key(recipe_id: str, params: Mapping[str, Any]) -> str:
    parts = [f"{k}={params[k]}" for k in sorted(params)]
    return recipe_id + ("?" + "&".join(parts) if parts else "")
