"""Normalized preference signals: the seam for tracker integrations.

Trakt, SIMKL, AniList and MDBList adapters each implement :class:`SignalSource`
and translate their native ids to :class:`MediaKey` (TMDB) through the identity
layer (``/find`` for IMDb/TVDB ids). The engine only consumes this neutral shape:

* ``watched`` / ``excluded`` – hard exclusions (watched exclusion is configurable)
* ``watchlist`` – titles the user already intends to watch (mild boost, not hidden)
* ``ratings`` – normalized 0..1 (1 = loved); high ratings become seeds
* ``seeds`` – explicit or derived seed titles with a human reason ("watched")
* ``*_affinity`` – -1..1 preference weights used by the ranking affinity component
* ``recent`` – recent viewing interests (newest first), used by the theme planner
* ``avoid_*`` – dislikes the AI planner must never theme around (enforced as hard
  filters on planner-controlled rows, never left to the model)
* ``discovery`` – 0 (familiar, popular) .. 1 (adventurous, obscure); None = no preference

The JSON form (``catalogdiscovery.preferences/1``) is specified in
docs/PREFERENCE_PROFILE_INTERFACE.md for Agent 1's Trakt-backed profile builder. It is a
superset of the earlier static format, so existing static files keep working.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Protocol

from .model import Candidate, MediaKey, MediaType

PROFILE_SCHEMA = "catalogdiscovery.preferences/1"
UNWATCHED_LANGUAGE = -0.2      # P7.12: affinity evidence for a language absent from a history that has languages
# Transfer is limited across media. Japanese animation never supplies the language of live action.
MEDIA = ("anime", "animation", "film", "series")
CROSS_MEDIUM = 0.25


def medium_of(media_type: MediaType, genre_ids, language: str | None = None, countries=()) -> str:
    """anime (Japanese animation), animation (other animation), film or series (live action)."""
    if 16 in set(genre_ids or ()):
        return "anime" if language == "ja" or "JP" in set(countries or ()) else "animation"
    return "film" if media_type is MediaType.MOVIE else "series"


@dataclass(frozen=True, slots=True)
class Seed:
    key: MediaKey
    title: str
    weight: float = 1.0
    reason: str = "watched"       # watched | rated | favorite | curated
    year: int | None = None


@dataclass(frozen=True, slots=True)
class RecentInterest:
    key: MediaKey
    title: str
    year: int | None = None
    weight: float = 1.0                 # recency/engagement weight, 0..1
    genres: tuple[int, ...] = ()        # TMDB genre ids for ``key``'s media type, if known


@dataclass(frozen=True, slots=True)
class PreferenceSignals:
    watched: frozenset[MediaKey] = frozenset()
    watchlist: frozenset[MediaKey] = frozenset()
    excluded: frozenset[MediaKey] = frozenset()
    ratings: Mapping[MediaKey, float] = field(default_factory=dict)
    seeds: tuple[Seed, ...] = ()
    genre_affinity: Mapping[tuple[MediaType, int], float] = field(default_factory=dict)
    language_affinity: Mapping[str, float] = field(default_factory=dict)
    decade_affinity: Mapping[int, float] = field(default_factory=dict)
    source: str = "none"
    recent: tuple[RecentInterest, ...] = ()
    keyword_affinity: Mapping[str, float] = field(default_factory=dict)
    avoid_genres: frozenset[tuple[MediaType, int]] = frozenset()
    avoid_keywords: frozenset[str] = frozenset()
    avoid_languages: frozenset[str] = frozenset()
    discovery: float | None = None
    country_affinity: Mapping[str, float] = field(default_factory=dict)
    year_affinity: Mapping[int, float] = field(default_factory=dict)
    completed: frozenset[MediaKey] | None = None
    started_series: frozenset[MediaKey] = frozenset()
    in_progress: frozenset[MediaKey] = frozenset()
    # P11.7: "<medium>:<language>" and "<medium>:<decade>" (medium in MEDIA), from the tracker's per-title facts
    medium_language_affinity: Mapping[str, float] = field(default_factory=dict)
    medium_decade_affinity: Mapping[str, float] = field(default_factory=dict)
    # Only configuration sets these. A tracker snapshot cannot declare its own aggregates explicit.
    explicit_languages: frozenset[str] = frozenset()
    explicit_countries: frozenset[str] = frozenset()
    # Signed per-title evidence from the private tracker projection. Missing in legacy snapshots.
    title_evidence: Mapping[MediaKey, float] = field(default_factory=dict)
    # Stable facts never create engagement or an emerging interest.
    title_genres: Mapping[MediaKey, tuple[int, ...]] = field(default_factory=dict)

    def genres_of(self, key: MediaKey) -> tuple[int, ...]:
        from .review_policy import variant
        if variant() != "legacy" and self.title_genres.get(key):
            return self.title_genres[key]
        return next((r.genres for r in self.recent if r.key == key), ())

    def seed_reason(self, seed: Seed) -> str:
        from .review_policy import variant
        if variant() == "legacy" or (self.source == "static" and seed.key not in self.ratings):
            return seed.reason
        # A high score by itself is neither proof of a viewing nor current enthusiasm.
        if seed.reason == "favorite":
            return "favorite"
        watched = seed.key in self.watched or seed.reason == "watched"
        if (self.ratings.get(seed.key, 0) >= .9 and watched
                and any(r.key == seed.key for r in self.recent)):
            return "rated"
        return "watched" if watched else "related"

    @property
    def anime_without_japanese_live_action(self) -> bool:
        """Scope ambiguous old snapshots conservatively until a sync supplies per-medium evidence."""
        facets = self.medium_language_affinity
        if any(facets.get(f"{m}:ja", 0) > 0 for m in ("film", "series")):
            return False
        if any(k.startswith("anime:") and w > 0 for k, w in facets.items()):
            return True
        return (not facets and any(g == 16 and w > 0 for (_, g), w in self.genre_affinity.items())
                and (self.language_affinity.get("ja", 0) > 0 or self.country_affinity.get("JP", 0) > 0))

    def __post_init__(self):
        # Normalise every inferred source, including direct adapters and pre-medium snapshots.
        # Never edit the caller's mapping or remove an explicit preference or a negative signal.
        if ("JP" not in self.explicit_countries and self.country_affinity.get("JP", 0) > 0
                and self.anime_without_japanese_live_action):
            object.__setattr__(self, "country_affinity", {k: v for k, v in self.country_affinity.items() if k != "JP"})

    def language_for(self, medium: str, language: str) -> float | None:
        """Affinity for ``language`` within ``medium``: own-medium evidence, plus CROSS_MEDIUM of the strongest
        evidence from another medium. None when nothing is known about the language at all."""
        if self.medium_language_affinity:
            own = self.medium_language_affinity.get(f"{medium}:{language}")
            other = [w for k, w in self.medium_language_affinity.items()
                     if k.endswith(f":{language}") and not k.startswith(f"{medium}:")
                     and not (medium in ("film", "series") and k == "anime:ja")]
            if language == "ja" and medium in ("film", "series") and self.medium_language_affinity.get("anime:ja", 0) > 0:
                # Known only in animation is neutral. Absence would incur UNWATCHED_LANGUAGE.
                other.append(0.0)
            if own is None and not other:
                return None
            cross = CROSS_MEDIUM * max(other, key=abs) if other else 0.0
            return max(own or 0.0, cross) if (own or 0.0) >= 0 else own
        return self.own_language(medium, language) if language in self.language_affinity else None

    def own_language(self, medium: str, language: str) -> float:
        """Evidence for ``language`` from ``medium`` itself (no transfer). Old snapshots: the overall affinity,
        except Japanese for live action when the evidence is anime."""
        if self.medium_language_affinity:
            return self.medium_language_affinity.get(f"{medium}:{language}", 0.0)
        value = self.language_affinity.get(language, 0.0)
        if (language == "ja" and medium in ("film", "series") and value > 0
                and language not in self.explicit_languages and self.anime_without_japanese_live_action):
            return 0.0
        return value

    def decade_for(self, medium: str, decade: int) -> float | None:
        """Affinity for a decade within a medium (falls back to the overall decade affinity)."""
        if self.medium_decade_affinity:
            own = self.medium_decade_affinity.get(f"{medium}:{decade}")
            if own is not None:
                return own
            other = [w for k, w in self.medium_decade_affinity.items() if k.endswith(f":{decade}")]
            return CROSS_MEDIUM * max(other) if other else None
        return self.decade_affinity.get(decade)

    @property
    def has_era_evidence(self) -> bool:
        return any(w > 0 for w in self.decade_affinity.values()) or any(
            w > 0 for w in self.medium_decade_affinity.values())

    @property
    def empty(self) -> bool:
        return not (self.watched or self.watchlist or self.ratings or self.seeds or self.genre_affinity or self.recent
                    or self.language_affinity or self.decade_affinity or self.country_affinity or self.year_affinity
                    or self.medium_language_affinity or self.medium_decade_affinity)

    def exclusions_only(self) -> "PreferenceSignals":
        """Only what hides titles (watched, completed, explicitly excluded), no taste (P7.11). For Standard
        (non-personalized) shelves that should still hide what the user has seen: the planner treats this as a
        new user, and ranking sees no affinities."""
        return PreferenceSignals(watched=self.watched, excluded=self.excluded, completed=self.completed,
                                 started_series=self.started_series, in_progress=self.in_progress,
                                 source=f"{self.source}:exclusions")

    def hard_exclusions(self, exclude_watched: bool) -> frozenset[MediaKey]:
        completed = self.watched if self.completed is None else self.completed
        return self.excluded | (completed if exclude_watched else frozenset())

    def avoided_genres(self, media_type: MediaType) -> frozenset[int]:
        return frozenset(g for t, g in self.avoid_genres if t is media_type)

    def affinity(self, item: Candidate) -> float:
        """Mean of available affinity evidence in [-1, 1]; 0 when nothing is known."""
        parts: list[float] = []
        genre = [self.genre_affinity[(item.key.media_type, g)] for g in item.genre_ids
                 if (item.key.media_type, g) in self.genre_affinity]
        if genre:
            parts.append(sum(genre) / len(genre))
        medium = medium_of(item.key.media_type, item.genre_ids, item.original_language, item.countries)
        language = self.language_for(medium, item.original_language) if item.original_language else None
        if language is not None:
            parts.append(language)
        elif item.original_language and any(w > 0 for w in self.language_affinity.values()):
            # P7.12: a language the user has never watched is mild evidence against, not silence. Otherwise fan-rated
            # dramas in unwatched languages fill a thriller fan's "Underrated Mystery Series". Shelves that ask
            # for a language (world cinema, international ideas) are unaffected: every title shares it.
            parts.append(UNWATCHED_LANGUAGE)
        countries = [self.country_affinity[c] for c in item.countries if c in self.country_affinity]
        if countries:
            parts.append(sum(countries) / len(countries))
        era = self.decade_for(medium, item.year // 10 * 10) if item.year is not None else None
        if item.year in self.year_affinity and not self.medium_decade_affinity:
            parts.append(self.year_affinity[item.year])
        elif era is not None:
            parts.append(era)
        affinity = sum(parts) / len(parts) if parts else 0.0
        rating = self.ratings.get(item.key)
        if rating is not None and rating <= 0.4:
            # A title-specific dislike takes precedence over genre similarity or older intent.
            return min(affinity, rating - 0.6)
        if item.key in self.watchlist and (rating is None or rating > 0.5):
            affinity += 0.15
        return max(-1.0, min(1.0, affinity))

    def top_genres(self, media_type: MediaType, limit: int = 3) -> list[int]:
        ranked = sorted(((w, g) for (t, g), w in self.genre_affinity.items() if t is media_type and w > 0),
                        key=lambda x: (-x[0], x[1]))
        return [g for _, g in ranked[:limit]]

    def merged(self, other: "PreferenceSignals") -> "PreferenceSignals":
        """Combine tracker signals with static configuration preferences (``other`` wins on conflicts)."""
        if other == PreferenceSignals():
            return self
        configured_seeds = {x.key for x in other.seeds}
        seen_recent = {x.key for x in self.recent}
        ratings = {**self.ratings, **other.ratings}
        blocked = self.excluded | other.excluded | {k for k, value in ratings.items() if value <= 0.5}
        # Preserve the tracker's scoped facets even when a static avoidance or
        # exploration setting is present. Explicit global choices cover all media
        # unless the configuration supplies its own breakdown for that facet.
        def scoped(inferred, explicit, overall):
            if not inferred and not explicit:
                return {}
            specific = {k.partition(":")[2] for k in explicit}
            defaults = {f"{m}:{k}": v for k, v in overall.items() if str(k) not in specific for m in MEDIA}
            return {**inferred, **defaults, **explicit}

        completed = None
        if self.completed is not None or other.completed is not None:
            completed = (self.watched if self.completed is None else self.completed) | (
                other.watched if other.completed is None else other.completed)
        return PreferenceSignals(
            watched=self.watched | other.watched, watchlist=self.watchlist | other.watchlist,
            excluded=self.excluded | other.excluded, ratings=ratings,
            title_genres={**self.title_genres, **other.title_genres},
            title_evidence={**{k: v for k, v in self.title_evidence.items() if k not in other.ratings},
                            **other.title_evidence},
            seeds=tuple(s for s in other.seeds if s.key not in blocked) + tuple(
                s for s in self.seeds if s.key not in configured_seeds and s.key not in blocked),
            genre_affinity={**self.genre_affinity, **other.genre_affinity},
            language_affinity={**self.language_affinity, **other.language_affinity},
            explicit_languages=self.explicit_languages | frozenset(other.language_affinity),
            explicit_countries=self.explicit_countries | frozenset(other.country_affinity),
            decade_affinity={**self.decade_affinity, **other.decade_affinity},
            medium_language_affinity=scoped(self.medium_language_affinity, other.medium_language_affinity,
                                            other.language_affinity),
            medium_decade_affinity=scoped(self.medium_decade_affinity, other.medium_decade_affinity,
                                          other.decade_affinity),
            source="+".join(x for x in (self.source, other.source) if x and x != "none") or "none",
            recent=tuple(r for r in self.recent if r.key not in blocked) + tuple(
                r for r in other.recent if r.key not in seen_recent and r.key not in blocked),
            keyword_affinity={**self.keyword_affinity, **other.keyword_affinity},
            avoid_genres=self.avoid_genres | other.avoid_genres,
            avoid_keywords=self.avoid_keywords | other.avoid_keywords,
            avoid_languages=self.avoid_languages | other.avoid_languages,
            discovery=other.discovery if other.discovery is not None else self.discovery,
            country_affinity={**self.country_affinity, **other.country_affinity},
            year_affinity={**self.year_affinity, **other.year_affinity},
            completed=completed, started_series=self.started_series | other.started_series,
            in_progress=self.in_progress | other.in_progress,
        )


class SignalSource(Protocol):
    def load(self, profile: str) -> PreferenceSignals: ...


class NoSignals:
    def load(self, profile: str) -> PreferenceSignals:
        return PreferenceSignals()


class StaticSignals:
    """Signals from a JSON file or mapping (testing and manual curation).

    Format (all keys optional; see docs/PREFERENCE_PROFILE_INTERFACE.md)::

        {"watched": ["movie/603"], "excluded": [], "watchlist": [],
         "ratings": {"movie/27205": 0.9},
         "seeds": [{"key": "series/95396", "title": "Severance", "reason": "watched"}],
         "recent": [{"key": "series/95396", "title": "Severance", "year": 2022, "genres": [18, 10765]}],
         "genre_affinity": {"movie/878": 0.8}, "language_affinity": {"ko": 0.4},
         "decade_affinity": {"1990": 0.3}, "keyword_affinity": {"time travel": 0.5},
         "avoid": {"genres": ["movie/27"], "keywords": ["gore"], "languages": []},
         "discovery": 0.6}
    """

    def __init__(self, data: Mapping | None = None, path: str | Path | None = None) -> None:
        if path is not None:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        self._signals = parse_signals(data or {}, source="static", explicit=True)

    def load(self, profile: str) -> PreferenceSignals:
        return self._signals


class ProfileFileSignals:
    """Reads a ``catalogdiscovery.preferences/1`` JSON file written by another component.

    Re-read when the file's modification time changes. A missing, unreadable or unsupported
    file yields empty signals: discovery must never block on a tracker.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._cached: tuple[float, str, PreferenceSignals] | None = None

    def load(self, profile: str) -> PreferenceSignals:
        try:
            mtime = self.path.stat().st_mtime
            if self._cached and self._cached[:2] == (mtime, profile):
                return self._cached[2]
            signals = parse_profile(json.loads(self.path.read_text(encoding="utf-8")), profile)
        except (OSError, ValueError, KeyError, TypeError):
            return PreferenceSignals(source="unavailable")
        self._cached = (mtime, profile, signals)
        return signals


def parse_profile(data: Mapping, profile: str | None = None) -> PreferenceSignals:
    """Check the versioned envelope, then parse. Unknown fields are ignored (forward compatible)."""
    family, _, version = str(data.get("schema", PROFILE_SCHEMA)).rpartition("/")
    if family != PROFILE_SCHEMA.rpartition("/")[0] or version != "1":
        return PreferenceSignals(source="unsupported")
    if profile is not None and data.get("profile") not in (None, profile):
        return PreferenceSignals(source="other-profile")
    sources = data.get("sources") or ["profile"]
    return parse_signals(data, source="+".join(str(s) for s in sources))


def _typed_genre(text: str) -> tuple[MediaType, int]:
    kind, _, gid = str(text).partition("/")
    return MediaType.parse(kind), int(gid)


def _clamp(value, low: float = -1.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def parse_signals(data: Mapping, source: str = "static", *, explicit: bool = False) -> PreferenceSignals:
    keys = lambda name: frozenset(MediaKey.parse(k) for k in data.get(name, ()))  # noqa: E731
    avoid = data.get("avoid") or {}
    discovery = data.get("discovery")
    return PreferenceSignals(
        watched=keys("watched"), watchlist=keys("watchlist"), excluded=keys("excluded"),
        ratings={MediaKey.parse(k): _clamp(v, 0.0) for k, v in (data.get("ratings") or {}).items()},
        title_evidence={MediaKey.parse(k): _clamp(v) for k, v in (data.get("title_evidence") or {}).items()},
        title_genres={MediaKey.parse(s["key"]): tuple(map(int, s["genres"]))
                      for s in data.get("seeds", ()) if s.get("genres")},
        seeds=tuple(Seed(MediaKey.parse(s["key"]), s["title"], float(s.get("weight", 1.0)),
                         s.get("reason", "watched"), s.get("year")) for s in data.get("seeds", ())),
        genre_affinity={_typed_genre(k): _clamp(v) for k, v in (data.get("genre_affinity") or {}).items()},
        language_affinity={k: _clamp(v) for k, v in (data.get("language_affinity") or {}).items()},
        explicit_languages=frozenset(data.get("language_affinity") or {}) if explicit else frozenset(),
        explicit_countries=frozenset(data.get("country_affinity") or {}) if explicit else frozenset(),
        decade_affinity={int(k): _clamp(v) for k, v in (data.get("decade_affinity") or {}).items()},
        source=source,
        recent=tuple(RecentInterest(MediaKey.parse(r["key"]), str(r["title"]), r.get("year"),
                                    _clamp(r.get("weight", 1.0), 0.0), tuple(int(g) for g in r.get("genres", ())))
                     for r in data.get("recent", ())),
        keyword_affinity={str(k).casefold(): _clamp(v) for k, v in (data.get("keyword_affinity") or {}).items()},
        avoid_genres=frozenset(_typed_genre(g) for g in avoid.get("genres", ())),
        avoid_keywords=frozenset(str(k).casefold() for k in avoid.get("keywords", ())),
        avoid_languages=frozenset(str(k) for k in avoid.get("languages", ())),
        discovery=None if discovery is None else _clamp(discovery, 0.0, 1.0),
        country_affinity={str(k): _clamp(v) for k, v in (data.get("country_affinity") or {}).items()},
        year_affinity={int(k): _clamp(v) for k, v in (data.get("year_affinity") or {}).items()},
        completed=keys("completed") if data.get("completed") is not None else None,
        started_series=keys("started_series"), in_progress=keys("in_progress"),
        medium_language_affinity={str(k): _clamp(v) for k, v in (data.get("medium_language_affinity") or {}).items()
                                  if str(k).split(":")[0] in MEDIA},
        medium_decade_affinity={str(k): _clamp(v) for k, v in (data.get("medium_decade_affinity") or {}).items()
                                if str(k).split(":")[0] in MEDIA},
    )
