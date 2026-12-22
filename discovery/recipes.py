"""Catalog recipes: reusable, parameterized methods for generating a themed row.

A recipe exposes a deterministic *variant space* (e.g. one variant per genre, decade,
language, director). For a variant, :meth:`CatalogRecipe.build` returns a
:class:`VariantPlan` whose title, provider sources and local hard filters are all
derived from the same parameters, so a row's name always describes its contents:

* "Underrated Sci-Fi Gems" -> genre 878 AND rating >= 7.0 AND 150 <= votes <= 2500,
  ranked toward low popularity.
* "Explore the Worlds of Denis Villeneuve" -> only titles where the resolved TMDB person
  has crew job "Director".
* "More Like Severance" -> TMDB recommendations/similar of the resolved seed entity.

Recipes never invent ids: people, companies, keywords and curated seed titles are
resolved through TMDB search with exact-match rules (see ``TMDBProvider._match_entity``);
an unresolved or ambiguous entity makes that variant unavailable, never approximated.

Named ``CatalogRecipe`` to avoid confusion with Agent 1's ``rotation.store.Recipe``
(a group schedule).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any, Callable, Mapping

from .filters import EMPTY, Filters, all_of, any_of, rel, year_end, year_start
from .model import MediaKey, MediaType
from .ranking import RankProfile
from .signals import PreferenceSignals
from .tmdb import EntityNeed, EntityRef, SourceQuery, discover
from . import vocab

MOVIE, SERIES = MediaType.MOVIE, MediaType.SERIES
BOTH = frozenset({MOVIE, SERIES})


@dataclass(frozen=True, slots=True)
class RecipeContext:
    media_type: MediaType
    today: date
    region: str
    signals: PreferenceSignals
    entity: Callable[[EntityNeed], EntityRef | None]


@dataclass(frozen=True, slots=True)
class VariantPlan:
    title: str
    sources: tuple[SourceQuery, ...]
    filters: Filters
    rank: RankProfile
    min_items: int = 10
    exclude: frozenset[MediaKey] = frozenset()
    explanation: str = ""
    # P7.9: only candidates found by one of these sources may be shown (the theme's defining evidence);
    # other sources only add ranking evidence ("corroboration"). Empty: every source qualifies.
    required_labels: frozenset[str] = frozenset()


class CatalogRecipe(ABC):
    id: str = ""
    version: int = 1
    media_types: frozenset[MediaType] = BOTH
    description: str = ""
    requires_signals: bool = False
    max_relax: int = 0
    allows_unreleased: bool = False   # only "upcoming" may show titles that are not out yet
    allows_shorts: bool = False       # movie rows exclude runtimes under EngineConfig.min_movie_runtime

    def accept(self, candidate, today: date) -> bool:
        """Extra per-candidate rule a Filters conjunction cannot express. Default: accept."""
        return True

    @abstractmethod
    def variants(self, media_type: MediaType, signals: PreferenceSignals, today: date) -> list[dict[str, Any]]:
        """Deterministically ordered parameter dicts (JSON-serializable)."""

    def facets(self, params: Mapping[str, Any], media_type: MediaType) -> frozenset[str]:
        """Semantic tags used to avoid two rows on one theme within a group."""
        return frozenset(f"{k}:{v}" for k, v in params.items() if k in ("genre", "lang", "country", "seed",
                                                                         "person", "company", "theme", "decade"))

    def needs(self, params: Mapping[str, Any], media_type: MediaType) -> list[EntityNeed]:
        return []

    @abstractmethod
    def build(self, params: Mapping[str, Any], ctx: RecipeContext) -> VariantPlan | None:
        """None when the variant cannot be built faithfully (unresolved entity, no signals...)."""


def _floor(media_type: MediaType, movie: int, series: int) -> int:
    return movie if media_type is MOVIE else series


def _noise(media_type: MediaType) -> Filters:
    return Filters(genres_none=vocab.noise_genres(media_type))


def _relaxed(params: Mapping[str, Any]) -> int:
    return int(params.get("relax", 0))


# ------------------------------------------------------------------ trending & popular

class Trending(CatalogRecipe):
    id = "trending"
    description = "TMDB trending titles (day or week), lightly quality-weighted."

    def variants(self, media_type, signals, today):
        return [{"window": "week"}, {"window": "day"}]

    def facets(self, params, media_type):
        return frozenset({"trending"})

    def build(self, params, ctx):
        window = params.get("window", "week")
        when = "This Week" if window == "week" else "Today"
        return VariantPlan(
            title=f"Trending {ctx.media_type.noun} {when}",
            sources=(SourceQuery("trending", ctx.media_type, window=window, pages=3, label=f"trending/{window}"),),
            filters=_noise(ctx.media_type), min_items=10,
            rank=RankProfile(quality=0.12, confidence=0.05, popularity=0.08, relevance=0.70, affinity=0.05,
                             temperature=0.01, diversity=0.1, genre_cap=0.6, exposure_penalty=0.05),
            explanation=f"TMDB /trending/{ctx.media_type.tmdb_path}/{window} order, adult/noise genres removed.",
        )


class Popular(CatalogRecipe):
    id = "popular"
    description = "Currently popular titles with a minimum vote count."

    def variants(self, media_type, signals, today):
        return [{}]

    def facets(self, params, media_type):
        return frozenset({"popular"})

    def build(self, params, ctx):
        f = _noise(ctx.media_type) & Filters(votes_min=_floor(ctx.media_type, 200, 100))
        return VariantPlan(
            title=f"Popular {ctx.media_type.noun} Right Now",
            sources=(discover(ctx.media_type, f, sort="popularity", pages=3, label="discover/popular"),),
            filters=f, min_items=10,
            rank=RankProfile(quality=0.25, confidence=0.15, popularity=0.45, relevance=0.15, affinity=0.0,
                             temperature=0.03, diversity=0.15),
            explanation="TMDB popularity (recent activity) with a vote-count floor.",
        )


# ------------------------------------------------------------------ release windows

class Upcoming(CatalogRecipe):
    id = "upcoming"
    allows_unreleased = True

    def accept(self, candidate, today):
        # Live finding: a re-release (e.g. an IMAX run) of a film that came out months ago matches the
        # regional theatrical window. A primary date > 60 days ago plus >= 500 votes means it is out.
        released = candidate.release_date
        return not (released and released < (today - timedelta(days=60)).isoformat() and candidate.vote_count >= 500)
    description = "Titles releasing in the next 120 days (movies: theatrical in the configured region)."

    def variants(self, media_type, signals, today):
        return [{}]

    def facets(self, params, media_type):
        return frozenset({"release-window"})

    def build(self, params, ctx):
        movie = ctx.media_type is MOVIE
        f = _noise(ctx.media_type) & Filters(date_min=rel(1), date_max=rel(120))
        kwargs = {"release_types": (vocab.RELEASE_LIMITED, vocab.RELEASE_THEATRICAL), "region": ctx.region} if movie else {}
        local = replace(f, date_min=None, date_max=None) if movie else f  # regional date != primary date
        return VariantPlan(
            title="Coming Soon to Theaters" if movie else "Upcoming Series Premieres",
            sources=(discover(ctx.media_type, f, sort="popularity", pages=3, label="discover/upcoming", **kwargs),),
            # Regional date is filtered server-side; the primary date may be a festival premiere
            # months earlier. Locally exclude only re-releases of old films.
            filters=replace(local, date_min=rel(-365)) if movie else local, min_items=8,
            rank=RankProfile(quality=0.0, confidence=0.0, popularity=0.6, relevance=0.2, recency=0.2,
                             half_life_days=45, affinity=0.0, temperature=0.02, diversity=0.1, genre_cap=0.6),
            explanation="Release date window today+1..today+120; ranked by anticipation (popularity).",
        )


class NewReleases(CatalogRecipe):
    id = "new_releases"
    description = "Recently released titles (movies: theatrical or digital release in the region)."

    def variants(self, media_type, signals, today):
        return [{"channel": "theatrical"}, {"channel": "digital"}] if media_type is MOVIE else [{}]

    def facets(self, params, media_type):
        return frozenset({"release-window"})

    def build(self, params, ctx):
        movie = ctx.media_type is MOVIE
        if movie and params.get("channel") == "digital":
            title, types, window = "Just Released on Digital", (vocab.RELEASE_DIGITAL,), -60
        elif movie:
            title, types, window = "New in Theaters", (vocab.RELEASE_LIMITED, vocab.RELEASE_THEATRICAL), -45
        else:
            title, types, window = "New Series", (), -90
        f = _noise(ctx.media_type) & Filters(date_min=rel(window), date_max=rel(0),
                                             votes_min=_floor(ctx.media_type, 10, 5))
        kwargs = {"release_types": types, "region": ctx.region} if movie else {}
        # For movies the server filters the *regional* release date; the list item only
        # carries the primary date, which may be earlier (festival premiere). Locally we
        # only require the primary date to be within the last 18 months.
        local = replace(f, date_min=rel(-540)) if movie else f
        return VariantPlan(
            title=title,
            sources=(discover(ctx.media_type, f, sort="popularity", pages=3, label="discover/new", **kwargs),),
            filters=local, min_items=8,
            rank=RankProfile(quality=0.25, confidence=0.1, popularity=0.35, relevance=0.1, recency=0.2,
                             half_life_days=60, affinity=0.0, temperature=0.03, diversity=0.15),
            explanation=f"Released between today{window:+d}d and today; popularity and quality blend.",
        )


class Rediscovered(CatalogRecipe):
    id = "rediscovered"
    description = "Well-rated titles at least 20 years old that are currently trending or popular again."

    def variants(self, media_type, signals, today):
        return [{}]

    def facets(self, params, media_type):
        return frozenset({"classics"})

    def build(self, params, ctx):
        m = ctx.media_type
        f = _noise(m) & Filters(date_max=rel(-7305), rating_min=7.0, votes_min=_floor(m, 300, 100))
        return VariantPlan(
            title="Rediscovered Classics" if m is MOVIE else "Rediscovered Classic Series",
            sources=(SourceQuery("trending", m, window="week", pages=5, weight=1.0, label="trending/week"),
                     discover(m, f, sort="popularity", pages=2, weight=0.6, label="discover/old-popular")),
            filters=f, min_items=8,
            rank=RankProfile(quality=0.25, confidence=0.1, popularity=0.25, relevance=0.4, affinity=0.0,
                             temperature=0.04, diversity=0.25),
            explanation="Released 20+ years ago, rating >= 7; ranked by current trending position and popularity.",
        )


# ------------------------------------------------------------------ genre based

MOVIE_GENRE_VARIANTS = (878, 27, 53, 35, 18, 80, 9648, 14, 16, 10749, 12, 28, 10752, 37, 99, 10751, 36)
TV_GENRE_VARIANTS = (10765, 80, 18, 35, 9648, 16, 10759, 99, 10768, 10751)
CROWD_MOVIE = (28, 35, 12, 53, 878, 16, 10751, 14, 27, 80, 10749, 9648)
CROWD_TV = (10759, 35, 10765, 80, 18, 9648, 16)


class GenreEssentials(CatalogRecipe):
    id = "genre_essentials"
    description = "The highest-confidence, best-rated titles of one genre."

    def variants(self, media_type, signals, today):
        return [{"genre": g} for g in (MOVIE_GENRE_VARIANTS if media_type is MOVIE else TV_GENRE_VARIANTS)]

    def build(self, params, ctx):
        m, g = ctx.media_type, int(params["genre"])
        f = _noise(m) & Filters(genres=all_of(g), votes_min=_floor(m, 1500, 400), rating_min=7.0)
        return VariantPlan(
            title=f"Essential {vocab.genre_phrase(m, g)}",
            sources=(discover(m, f, sort="rating", pages=2, label="discover/rating"),
                     discover(m, f, sort="votes", pages=2, weight=0.7, label="discover/votes")),
            filters=f, min_items=10,
            rank=RankProfile(quality=0.45, confidence=0.3, popularity=0.15, relevance=0.1, affinity=0.0,
                             temperature=0.05, diversity=0.2, genre_cap=1.0),
            explanation="Genre AND rating >= 7.0 with a high vote floor; Bayesian rating + vote confidence.",
        )


class CrowdPleasers(CatalogRecipe):
    id = "crowd_pleasers"
    description = "Popular and well-liked titles of one genre."

    def variants(self, media_type, signals, today):
        return [{"genre": g} for g in (CROWD_MOVIE if media_type is MOVIE else CROWD_TV)]

    def build(self, params, ctx):
        m, g = ctx.media_type, int(params["genre"])
        f = _noise(m) & Filters(genres=all_of(g), votes_min=_floor(m, 800, 200), rating_min=6.6)
        return VariantPlan(
            title=f"Crowd-Pleasing {vocab.genre_phrase(m, g)}",
            sources=(discover(m, f, sort="popularity", pages=3, label="discover/popular"),),
            filters=f, min_items=10,
            rank=RankProfile(quality=0.3, confidence=0.2, popularity=0.35, relevance=0.15, affinity=0.0,
                             temperature=0.05, diversity=0.2, genre_cap=1.0),
            explanation="Genre AND rating >= 6.6 AND strong vote count; ranked toward popularity.",
        )


GENRE_BLENDS = {
    MOVIE: {
        (878, 53): "Sci-Fi Thrillers", (35, 10749): "Romantic Comedies", (80, 18): "Crime Dramas",
        (16, 12): "Animated Adventures", (27, 35): "Horror Comedies", (28, 35): "Action Comedies",
        (18, 10752): "War Dramas", (9648, 53): "Mystery Thrillers", (12, 14): "Fantasy Adventures",
        (18, 36): "Historical Dramas", (12, 878): "Sci-Fi Adventures", (18, 10749): "Romantic Dramas",
        (35, 80): "Crime Comedies", (53, 80): "Crime Thrillers", (27, 9648): "Horror Mysteries",
    },
    SERIES: {
        (18, 10765): "Sci-Fi & Fantasy Dramas", (18, 80): "Crime Drama Series", (18, 35): "Comedy-Drama Series",
        (80, 9648): "Crime Mystery Series", (16, 35): "Animated Comedy Series",
        (10759, 10765): "Action-Packed Sci-Fi & Fantasy",
    },
}


class GenreBlend(CatalogRecipe):
    id = "genre_blend"
    description = "Two genres that must both apply (e.g. Sci-Fi AND Thriller), with hand-written titles."
    max_relax = 1

    def variants(self, media_type, signals, today):
        return [{"genres": f"{a},{b}"} for a, b in GENRE_BLENDS[media_type]]

    def facets(self, params, media_type):
        return frozenset(f"genre:{g}" for g in str(params["genres"]).split(","))

    def build(self, params, ctx):
        m = ctx.media_type
        a, b = (int(x) for x in str(params["genres"]).split(","))
        title = GENRE_BLENDS[m].get((a, b))
        if title is None:
            return None
        votes = _floor(m, 300, 100) // (3 if _relaxed(params) else 1)
        f = _noise(m) & Filters(genres=all_of(a, b), votes_min=votes, rating_min=6.3)
        return VariantPlan(
            title=title,
            sources=(discover(m, f, sort="popularity", pages=3, label="discover/popular"),
                     discover(m, f, sort="rating", pages=1, weight=0.6, label="discover/rating")),
            filters=f, min_items=10,
            rank=RankProfile(quality=0.35, confidence=0.15, popularity=0.25, novelty=0.1, relevance=0.15,
                             affinity=0.0, temperature=0.05, diversity=0.25, genre_cap=1.0),
            explanation=f"Genres {a} AND {b}, rating >= 6.3, votes >= {votes}.",
        )


class HiddenGems(CatalogRecipe):
    id = "hidden_gems"
    description = "High Bayesian rating with modest exposure (bounded vote count), ranked away from popularity."
    max_relax = 1

    def variants(self, media_type, signals, today):
        genres = (None, 878, 27, 53, 35, 18, 80, 9648, 14, 16, 10749) if media_type is MOVIE else \
                 (None, 10765, 80, 18, 35, 9648, 16)
        return [{} if g is None else {"genre": g} for g in genres]

    def build(self, params, ctx):
        m = ctx.media_type
        g = params.get("genre")
        relax = _relaxed(params)
        votes_min = _floor(m, 150, 50) // (2 if relax else 1)
        # P7.12: released at least a year ago (time to be discovered, and a settled rating)
        f = _noise(m) & Filters(rating_min=_floor(m, 7.0, 7.3), votes_min=votes_min,
                                votes_max=_floor(m, 2500, 800), genres=all_of(int(g)) if g else (), date_max=rel(-365))
        if g is None:
            title = "Hidden Gems" if m is MOVIE else "Hidden-Gem Series"
        else:
            g = int(g)
            title = f"Underrated {vocab.genre_adj(m, g)} Gems" if m is MOVIE else f"Underrated {vocab.genre_adj(m, g)} Series"
        return VariantPlan(
            title=title,
            sources=(discover(m, f, sort="rating", pages=3, label="discover/rating"),
                     discover(m, f, sort="popularity", pages=2, weight=0.5, label="discover/popular")),
            filters=f, min_items=10,
            rank=RankProfile(quality=0.45, confidence=0.15, popularity=0.0, novelty=0.25, relevance=0.05,
                             affinity=0.25, temperature=0.06, diversity=0.3, genre_cap=1.0 if g else 0.4),   # P7.12
            explanation=f"Rating >= {f.rating_min}, {votes_min} <= votes <= {f.votes_max}; quality + novelty.",
        )


# ------------------------------------------------------------------ eras

class TopRatedDecade(CatalogRecipe):
    id = "top_rated_decade"
    description = "Highest Bayesian-rated titles first released in one decade."

    def variants(self, media_type, signals, today):
        start = 1950 if media_type is MOVIE else 1980
        return [{"decade": d} for d in range(start, today.year // 10 * 10 + 1, 10)]

    def build(self, params, ctx):
        m, d = ctx.media_type, int(params["decade"])
        if d > ctx.today.year:
            return None
        votes = _floor(m, 1000 if d >= 1990 else 400 if d >= 1960 else 200, 200 if d >= 2000 else 100)
        end = year_end(d + 9) if d + 9 < ctx.today.year else rel(0)
        f = _noise(m) & Filters(date_min=year_start(d), date_max=end, votes_min=votes, rating_min=7.0,
                                genres_none=frozenset({99}))
        noun = "Films" if m is MOVIE else "Series"
        return VariantPlan(
            title=f"Highest-Rated {noun} of the {vocab.decade_label(d)}",
            sources=(discover(m, f, sort="rating", pages=3, label="discover/rating"),
                     discover(m, f, sort="votes", pages=1, weight=0.5, label="discover/votes")),
            filters=f, min_items=10,
            rank=RankProfile(quality=0.55, confidence=0.25, popularity=0.1, relevance=0.1, affinity=0.0,
                             temperature=0.04, diversity=0.2, genre_cap=0.4, language_cap=0.6),
            explanation=f"First released {d}-{d + 9}; TMDB audience rating (not critics), Bayesian-adjusted.",
        )


class BestOfYear(CatalogRecipe):
    id = "best_of_year"
    description = "Best-rated well-known titles of a single release year."

    def variants(self, media_type, signals, today):
        return [{"year": y} for y in range(today.year - 1, today.year - 26, -1)]

    def build(self, params, ctx):
        m, y = ctx.media_type, int(params["year"])
        f = _noise(m) & Filters(date_min=year_start(y), date_max=year_end(y), votes_min=_floor(m, 300, 80),
                                rating_min=6.8)
        noun = "Films" if m is MOVIE else "Series"
        return VariantPlan(
            title=f"The Best {noun} of {y}",
            sources=(discover(m, f, sort="rating", pages=2, label="discover/rating"),
                     discover(m, f, sort="popularity", pages=2, weight=0.7, label="discover/popular")),
            filters=f, min_items=10,
            rank=RankProfile(quality=0.45, confidence=0.25, popularity=0.2, relevance=0.1, affinity=0.0,
                             temperature=0.04, diversity=0.25, genre_cap=0.4),
            explanation=f"Released in {y}; rating >= 6.8; Bayesian rating + confidence.",
        )

    def facets(self, params, media_type):
        return frozenset({f"decade:{int(params['year']) // 10 * 10}"})


# ------------------------------------------------------------------ language & country

WORLD_MOVIE = {
    "lang:ko": "Korean Cinema Worth Discovering", "lang:ja": "Japanese Cinema Worth Discovering",
    "lang:fr": "French Cinema Worth Discovering", "lang:es": "Spanish-Language Cinema Worth Discovering",
    "lang:it": "Italian Cinema Worth Discovering", "lang:de": "German Cinema Worth Discovering",
    "lang:hi": "Hindi Cinema Worth Discovering", "lang:da": "Danish Cinema Worth Discovering",
    "lang:sv": "Swedish Cinema Worth Discovering", "lang:fa": "Persian-Language Cinema Worth Discovering",
    "lang:zh": "Chinese-Language Cinema Worth Discovering", "lang:th": "Thai Cinema Worth Discovering",
    "country:IN": "Indian Cinema Worth Discovering", "country:MX": "Mexican Cinema Worth Discovering",
}
WORLD_TV = {
    "lang:ko": "Korean Dramas Worth Watching", "lang:ja": "Japanese Series Worth Watching",
    "lang:es": "Spanish-Language Series Worth Watching", "country:GB": "British Series Worth Watching",
    "lang:fr": "French Series Worth Watching", "lang:de": "German Series Worth Watching",
    "lang:da": "Danish Series Worth Watching", "lang:sv": "Swedish Series Worth Watching",
}


class WorldCinema(CatalogRecipe):
    id = "world_cinema"
    description = "Quality titles in one original language or from one origin country, with discovery bias."
    max_relax = 1

    def variants(self, media_type, signals, today):
        table = WORLD_MOVIE if media_type is MOVIE else WORLD_TV
        return [dict([tuple(k.split(":"))]) for k in table]

    def build(self, params, ctx):
        m = ctx.media_type
        key = next(f"{k}:{v}" for k, v in params.items() if k in ("lang", "country"))
        title = (WORLD_MOVIE if m is MOVIE else WORLD_TV).get(key)
        if title is None:
            return None
        votes = _floor(m, 100, 30) // (2 if _relaxed(params) else 1)
        # P7.12: "Cinema"/"Series Worth Watching" means drama and storytelling: documentaries and concert films
        # (BLACKPINK: Light Up the Sky in Korean cinema, Planet Earth in British series) are not that
        f = _noise(m) & Filters(rating_min=6.8, votes_min=votes, genres_none=frozenset({99, 10402}) if m is MOVIE
                                else frozenset({99}))
        if "lang" in params:
            f = f & Filters(languages=frozenset({params["lang"]}))
        else:
            f = f & Filters(countries=frozenset({params["country"]}))
        if params.get("lang") == "ja":
            f = f & Filters(genres_none=frozenset({16}))  # anime has its own recipe
        if m is SERIES and params.get("lang") == "ko":
            f = f & Filters(genres=all_of(18))           # "Dramas" in the title is literal
        if params.get("country") == "GB":
            f = f & Filters(languages=frozenset({"en"}))
        return VariantPlan(
            title=title,
            sources=(discover(m, f, sort="rating", pages=2, label="discover/rating"),
                     discover(m, f, sort="popularity", pages=2, weight=0.7, label="discover/popular")),
            filters=f, min_items=10,
            rank=RankProfile(quality=0.4, confidence=0.15, popularity=0.15, novelty=0.2, relevance=0.1,
                             affinity=0.0, temperature=0.05, diversity=0.25, genre_cap=0.4),
            explanation=f"{key} with rating >= 6.8 and votes >= {votes}; quality with discovery bias.",
        )


class Anime(CatalogRecipe):
    id = "anime"
    description = "Japanese-language animation, in several discovery modes."

    MODES = {
        # audience ratings only: "Highly Rated", never "Acclaimed" (P7.11)
        MOVIE: {"popular": "Popular Anime Movies", "acclaimed": "Highly Rated Anime Films", "gems": "Anime Film Hidden Gems"},
        SERIES: {"popular": "Popular Anime Series", "acclaimed": "Highly Rated Anime Series",
                 "new": "New Anime Series", "gems": "Underrated Anime Series"},
    }

    def variants(self, media_type, signals, today):
        return [{"mode": mode} for mode in self.MODES[media_type]]

    def facets(self, params, media_type):
        return frozenset({"anime", f"anime:{params['mode']}"})

    def build(self, params, ctx):
        m, mode = ctx.media_type, params["mode"]
        title = self.MODES[m].get(mode)
        if title is None:
            return None
        f = _noise(m) & Filters(genres=all_of(16), languages=frozenset({"ja"}))
        sort, rank = "popularity", RankProfile(quality=0.3, confidence=0.15, popularity=0.35, relevance=0.2,
                                               affinity=0.0, temperature=0.04, diversity=0.2, genre_cap=1.0)
        if mode == "popular":
            f = f & Filters(votes_min=_floor(m, 200, 100))
        elif mode == "acclaimed":
            f = f & Filters(votes_min=_floor(m, 150, 150), rating_min=7.2)
            sort, rank = "rating", replace(rank, quality=0.5, confidence=0.25, popularity=0.15, relevance=0.1)
        elif mode == "new":
            f = f & Filters(date_min=rel(-120), date_max=rel(0), votes_min=3)
            rank = replace(rank, recency=0.2, half_life_days=60, quality=0.2)
        elif mode == "gems":
            f = f & Filters(votes_min=_floor(m, 30, 30), votes_max=_floor(m, 400, 300), rating_min=7.0)
            sort, rank = "rating", replace(rank, quality=0.45, novelty=0.25, popularity=0.0, relevance=0.15)
        return VariantPlan(
            title=title, sources=(discover(m, f, sort=sort, pages=3, label=f"discover/{sort}"),),
            filters=f, min_items=10, rank=rank,
            explanation=f"Animation AND original language ja; mode {mode}.",
        )


# ------------------------------------------------------------------ entity-based

@dataclass(frozen=True)
class Theme:
    title: str
    keyword: str
    media_types: frozenset[MediaType] = BOTH
    genres_movie: tuple[int, ...] = ()
    genres_tv: tuple[int, ...] = ()
    # P7.9: related keywords whose results corroborate a title (ranking only; never shown without ``keyword``)
    support: tuple[str, ...] = ()


# Genre constraints make the title's claim hold beyond a single loose keyword (P7.9: "Dystopian Futures" are
# science fiction; a drama merely tagged "dystopia" is not one). ``support`` keywords corroborate (ranking).
THEMES: dict[str, Theme] = {
    "time_travel": Theme("Time Travel Stories", "time travel", genres_movie=(878,), genres_tv=(10765,),
                         support=("time machine", "time loop", "time paradox")),
    "heist": Theme("Heist Movies", "heist", frozenset({MOVIE}), (80,), support=("bank robbery", "robbery", "thief")),
    "dystopia": Theme("Dystopian Futures", "dystopia", genres_movie=(878,), genres_tv=(10765,),
                      support=("totalitarian regime", "surveillance", "police state")),
    "psychological_thriller": Theme("Psychological Thrillers", "psychological thriller", frozenset({MOVIE}), (53,),
                                    support=("paranoia", "obsession", "mental illness")),
    "coming_of_age": Theme("Coming-of-Age Stories", "coming of age", genres_movie=(18,), genres_tv=(18,),
                           support=("teenager", "high school", "growing up")),
    "space_travel": Theme("Sci-Fi Journeys Into Space", "space travel", genres_movie=(878,), genres_tv=(10765,),
                          support=("spacecraft", "astronaut", "outer space")),
    "true_story": Theme("Based on a True Story", "based on true story"),
    "cyberpunk": Theme("Cyberpunk Worlds", "cyberpunk", genres_movie=(878,), genres_tv=(10765,),
                       support=("hacker", "virtual reality", "android")),
    "whodunit": Theme("Whodunit Mysteries", "whodunit", genres_movie=(9648,), genres_tv=(9648,),
                      support=("murder investigation", "detective", "murder mystery")),
    # P7.11: the bare "survival" keyword spans war dramas, horror and anime (stage 2: The Pianist beside Predator);
    # requiring adventure makes the claim specific, and the name says so
    "survival": Theme("Survival Adventures", "survival", genres_movie=(12,), genres_tv=(10759,),
                      support=("wilderness", "stranded")),
    "post_apocalyptic": Theme("Post-Apocalyptic Worlds", "post-apocalyptic future", genres_movie=(878,),
                              genres_tv=(10765,), support=("wasteland", "nuclear war", "end of the world")),
    "revenge": Theme("Revenge Thrillers", "revenge", frozenset({MOVIE}), (53,), support=("vengeance", "assassin")),
    "serial_killer": Theme("Serial Killer Investigations", "serial killer", genres_movie=(80,), genres_tv=(80,),
                           support=("detective", "investigation", "fbi")),
    "artificial_intelligence": Theme("Stories of Artificial Intelligence", "artificial intelligence (a.i.)"),
}


class KeywordTheme(CatalogRecipe):
    id = "theme"
    description = "Curated themes backed by an exactly-resolved TMDB keyword (plus optional genre)."

    def variants(self, media_type, signals, today):
        return [{"theme": k} for k, t in THEMES.items() if media_type in t.media_types]

    def needs(self, params, media_type):
        theme = THEMES.get(params["theme"])
        return [EntityNeed("keyword", theme.keyword)] if theme else []

    def build(self, params, ctx):
        theme = THEMES.get(params["theme"])
        if theme is None or ctx.media_type not in theme.media_types:
            return None
        ref = ctx.entity(EntityNeed("keyword", theme.keyword))
        if ref is None:
            return None
        m = ctx.media_type
        genres = theme.genres_movie if m is MOVIE else theme.genres_tv
        # P7.12: inferred audience exclusions from the planner (animation for non-viewers, children's titles):
        # TMDB's "cyberpunk" series are mostly anime, which a non-anime viewer's "Cyberpunk Worlds" must not become
        none = frozenset(int(g) for g in params.get("genres_none") or ()) - set(genres)
        f = _noise(m) & Filters(keywords=any_of(ref.id), genres=all_of(*genres), votes_min=_floor(m, 100, 30),
                                rating_min=6.0, genres_none=none)
        sources = [discover(m, f, sort="popularity", pages=2, label="core/popular"),
                   discover(m, f, sort="rating", pages=1, weight=0.6, label="core/rating")]
        support = [r for r in (ctx.entity(EntityNeed("keyword", k)) for k in theme.support) if r is not None]
        if support:     # corroboration: titles also found through related keywords rank higher
            sf = _noise(m) & Filters(keywords=any_of(*(r.id for r in support)), genres=all_of(*genres),
                                     votes_min=_floor(m, 100, 30), rating_min=6.0, genres_none=none)
            sources.append(discover(m, sf, sort="popularity", pages=2, weight=0.8, label="support"))
        return VariantPlan(
            title=theme.title, sources=tuple(sources), filters=f, min_items=10,
            required_labels=frozenset({"core/popular", "core/rating"}),
            rank=RankProfile(quality=0.3, confidence=0.15, popularity=0.15, novelty=0.1, relevance=0.35,
                             affinity=0.0, temperature=0.05, diversity=0.3, genre_cap=0.5),
            explanation=f"TMDB keyword {ref.name!r} (id {ref.id}) resolved by exact name match"
                        + (f"; genres {list(genres)} required" if genres else "")
                        + (f"; corroborated by {', '.join(r.name for r in support)}" if support else "") + ".",
        )


@dataclass(frozen=True)
class Company:
    name: str
    country: str


STUDIOS = (Company("A24", "US"), Company("Studio Ghibli", "JP"), Company("Pixar", "US"), Company("Laika", "US"),
           Company("Neon", "US"), Company("Blumhouse Productions", "US"), Company("Searchlight Pictures", "US"),
           Company("Annapurna Pictures", "US"), Company("Aardman", "GB"), Company("Toho", "JP"))


class StudioSpotlight(CatalogRecipe):
    id = "studio"
    description = "Titles produced by one exactly-resolved production company."

    def variants(self, media_type, signals, today):
        return [{"company": c.name} for c in STUDIOS]

    def needs(self, params, media_type):
        if params.get("company_id"):
            return []
        company = next((c for c in STUDIOS if c.name == params["company"]), None)
        return [EntityNeed("company", company.name, country=company.country)] if company else []

    def build(self, params, ctx):
        needs = self.needs(params, ctx.media_type)
        ref = (EntityRef("company", params["company_id"], params["company"]) if params.get("company_id")
               else ctx.entity(needs[0]) if needs else None)
        if ref is None:
            return None
        m = ctx.media_type
        f = _noise(m) & Filters(companies=any_of(ref.id), votes_min=_floor(m, 50, 20))
        return VariantPlan(
            title=f"From {ref.name}",
            sources=(discover(m, f, sort="popularity", pages=2, label="discover/popular"),
                     discover(m, f, sort="rating", pages=1, weight=0.6, label="discover/rating")),
            filters=f, min_items=8,
            rank=RankProfile(quality=0.35, confidence=0.2, popularity=0.3, relevance=0.15, affinity=0.0,
                             temperature=0.04, diversity=0.15, genre_cap=1.0),
            explanation=f"TMDB production company {ref.name!r} (id {ref.id}).",
        )


DIRECTORS = ("Denis Villeneuve", "Christopher Nolan", "Bong Joon-ho", "Greta Gerwig", "Park Chan-wook",
             "Hayao Miyazaki", "Wong Kar-wai", "Kathryn Bigelow", "David Fincher", "Céline Sciamma",
             "Akira Kurosawa", "Martin Scorsese", "Jordan Peele", "Sofia Coppola", "Guillermo del Toro",
             "Alfonso Cuarón", "Hirokazu Kore-eda", "Stanley Kubrick", "Paul Thomas Anderson", "Yorgos Lanthimos",
             "Wes Anderson", "Spike Lee", "Agnès Varda", "Edgar Wright", "Ari Aster", "Steven Spielberg")
ACTORS = ("Cate Blanchett", "Denzel Washington", "Song Kang-ho", "Tilda Swinton", "Viola Davis", "Mahershala Ali",
          "Florence Pugh", "Oscar Isaac", "Saoirse Ronan", "Joaquin Phoenix", "Frances McDormand", "Michelle Yeoh",
          "Daniel Kaluuya", "Jake Gyllenhaal", "Toni Collette", "Tony Leung Chiu-wai", "Isabelle Huppert")


class PersonSpotlight(CatalogRecipe):
    """Director (movies) or leading actor (movies/series) filmography."""

    def __init__(self, role: str) -> None:
        self.role = role
        self.id = "director" if role == "director" else "actor"
        self.media_types = frozenset({MOVIE}) if role == "director" else BOTH
        self.department = "Directing" if role == "director" else "Acting"
        self.description = ("Films directed by one exactly-resolved person." if role == "director"
                            else "Titles where one exactly-resolved person has a leading/regular role.")

    def variants(self, media_type, signals, today):
        return [{"person": n} for n in (DIRECTORS if self.role == "director" else ACTORS)]

    def needs(self, params, media_type):
        return [] if params.get("person_id") else [EntityNeed("person", params["person"], department=self.department)]

    def facets(self, params, media_type):
        # keyed by person id when known, so a spotlight and a "Directors You Love" shelf with the same person
        # are recognised as overlapping (P7.9)
        return frozenset({f"person:{params.get('person_id') or params.get('person')}", f"people:{self.role}"})

    def build(self, params, ctx):
        person_id = params.get("person_id")
        if person_id is not None:
            if type(person_id) is not int or person_id <= 0:
                return None
            ref = EntityRef("person", person_id, params["person"])
        else:
            ref = ctx.entity(self.needs(params, ctx.media_type)[0])
        if ref is None:
            return None
        m = ctx.media_type
        f = _noise(m) & Filters(votes_min=_floor(m, 20, 10))
        title = f"Explore the Worlds of {ref.name}" if self.role == "director" else f"Starring {ref.name}"
        role = "director" if self.role == "director" else "cast"
        return VariantPlan(
            title=title,
            sources=(SourceQuery("credits", m, subject=ref.id, role=role, label=f"credits/{role}"),),
            filters=f, min_items=5 if self.role == "director" else 6,
            rank=RankProfile(quality=0.35, confidence=0.25, popularity=0.2 if person_id else 0.3, relevance=0.1,
                             affinity=0.1 if person_id else 0.0,
                             temperature=0.02, diversity=0.05, genre_cap=1.0, exposure_penalty=0.05),
            explanation=(f"TMDB person {ref.name!r} (id {ref.id}); crew job Director." if role == "director" else
                         f"TMDB person {ref.name!r} (id {ref.id}); billing order <= 3 (movies) or >= 6 episodes."),
        )


class PeopleBlend(CatalogRecipe):
    """Several people the user returns to (P7.2): "From Directors You Love", "Starring Actors You Love".

    Only built from the user's own affinities (``reason: favorite``), so the title is literally true. Each
    person is an exact TMDB id (from the tracker's credits), never a searched name."""
    id = "people"
    description = ("Titles from 2-4 exactly identified people: the user's favourite directors or actors (tracker ids), "
                   "or curated pairs resolved by exact name.")
    CURATED = {MOVIE: (("director", ("Bong Joon-ho", "Park Chan-wook")), ("director", ("Denis Villeneuve", "Christopher Nolan")),
                       ("director", ("Jordan Peele", "Ari Aster")), ("director", ("Hayao Miyazaki", "Hirokazu Kore-eda")),
                       ("actor", ("Cate Blanchett", "Tilda Swinton"))),
               SERIES: (("actor", ("Viola Davis", "Mahershala Ali")), ("actor", ("Florence Pugh", "Oscar Isaac")))}

    def variants(self, media_type, signals, today):
        return [{"role": role, "people": [[None, n] for n in names], "reason": "curated"}
                for role, names in self.CURATED[media_type]]

    def facets(self, params, media_type):
        return frozenset({f"people:{params.get('role')}"} | {f"person:{p[0] or p[1]}" for p in params.get("people", ())})

    def needs(self, params, media_type):
        department = "Directing" if params.get("role") == "director" else "Acting"
        return [EntityNeed("person", p[1], department=department) for p in params.get("people", ()) if p[0] is None]

    def build(self, params, ctx):
        m, role, people = ctx.media_type, params.get("role"), list(params.get("people") or ())
        reason = params.get("reason")
        if reason not in ("favorite", "curated") or role not in ("director", "actor") or not 2 <= len(people) <= 4:
            return None
        if role == "director" and m is not MOVIE:
            return None
        resolved = []
        for pid, name in people:
            if pid is None:     # curated names: exact resolution, never approximated
                if reason != "curated":
                    return None
                ref = ctx.entity(EntityNeed("person", name, department="Directing" if role == "director" else "Acting"))
                if ref is None:
                    return None
                pid, name = ref.id, ref.name
            if type(pid) is not int or pid <= 0:
                return None
            resolved.append((pid, name))
        credit = "director" if role == "director" else "cast"
        sources = tuple(SourceQuery("credits", m, subject=pid, role=credit, weight=1.0, label=f"credits/{credit}:{pid}")
                        for pid, _name in resolved)
        noun = "Films" if m is MOVIE else "Series"
        names = " and ".join([", ".join(n for _, n in resolved[:-1]), resolved[-1][1]]) if len(resolved) > 1 else resolved[0][1]
        if reason == "favorite":     # only the user's own affinities may say "you love"
            title = "From Directors You Love" if role == "director" else f"{noun} Starring Actors You Love"
        else:
            title = f"{noun} by {names}" if role == "director" else f"{noun} Starring {names}"
        people = resolved
        return VariantPlan(
            title=title, sources=sources, filters=_noise(m) & Filters(votes_min=_floor(m, 20, 10)), min_items=8,
            rank=RankProfile(quality=0.35, confidence=0.2, popularity=0.15, relevance=0.1, affinity=0.1,
                             temperature=0.03, diversity=0.35, genre_cap=1.0, exposure_penalty=0.05),
            explanation="Credits of " + ", ".join(f"{name} (id {pid})" for pid, name in people) + f"; role {credit}.",
        )


# ------------------------------------------------------------------ seed-based & personalized

CURATED_SEEDS = {
    MOVIE: (("Arrival", 2016), ("Parasite", 2019), ("Inception", 2010), ("Mad Max: Fury Road", 2015),
            ("Spirited Away", 2001), ("Knives Out", 2019), ("Get Out", 2017), ("The Grand Budapest Hotel", 2014),
            ("Blade Runner 2049", 2017), ("Whiplash", 2014), ("Oldboy", 2003),
            ("Everything Everywhere All at Once", 2022)),
    SERIES: (("Severance", 2022), ("Dark", 2017), ("Breaking Bad", 2008), ("Fleabag", 2016), ("The Bear", 2022),
             ("Mindhunter", 2017), ("Arcane", 2021), ("Chernobyl", 2019), ("True Detective", 2014),
             ("Succession", 2018)),
}


class MoreLike(CatalogRecipe):
    id = "more_like"
    description = "TMDB recommendations + similar titles for a seed (tracker history seed or curated title)."

    def variants(self, media_type, signals, today):
        seeds = sorted((s for s in signals.seeds if s.key.media_type is media_type),
                       key=lambda s: (-s.weight, s.key))[:10]
        if seeds:
            return [{"seed": str(s.key), "seed_title": s.title, "reason": signals.seed_reason(s)} for s in seeds]
        return [{"seed_title": t, "year": y, "reason": "curated"} for t, y in CURATED_SEEDS[media_type]]

    def facets(self, params, media_type):
        return frozenset({f"seed:{params.get('seed') or params['seed_title']}"})

    def needs(self, params, media_type):
        if params.get("seed"):
            return []
        return [EntityNeed(media_type.tmdb_path, params["seed_title"], year=params.get("year"))]

    def build(self, params, ctx):
        m = ctx.media_type
        if params.get("seed"):
            key = MediaKey.parse(params["seed"])
            if key.media_type is not m:
                return None
            seed_id, seed_title = key.tmdb_id, params["seed_title"]
        else:
            ref = ctx.entity(self.needs(params, m)[0])
            if ref is None:
                return None
            seed_id, seed_title = ref.id, ref.name
        reason = params.get("reason", "curated")
        title = {"watched": f"Because You Watched {seed_title}", "rated": f"Because You Loved {seed_title}",
                 "favorite": f"Because You Loved {seed_title}"}.get(reason, f"More Like {seed_title}")
        f = _noise(m) & Filters(votes_min=_floor(m, 50, 20))
        required = tuple(int(g) for g in params.get("genres_all") or ())
        if required:   # P7.1: e.g. an anime seed keeps recommending animation, not mainstream TV
            if any(g not in vocab.genre_names(m) for g in required):
                return None
            f = f & Filters(genres=all_of(*required))
        return VariantPlan(
            title=title,
            sources=(SourceQuery("recommendations", m, subject=seed_id, pages=2, weight=1.0, label="recommendations"),
                     SourceQuery("similar", m, subject=seed_id, pages=1, weight=0.5, label="similar")),
            filters=f, min_items=10, exclude=frozenset({MediaKey(m, seed_id)}),
            rank=RankProfile(quality=0.3, confidence=0.1, popularity=0.05, relevance=0.45, affinity=0.10,
                             temperature=0.04, diversity=0.2, genre_cap=0.7),
            explanation=f"Fused TMDB recommendations (weight 1.0) and similar (0.5) for seed {m.value}/{seed_id}"
                        + (f"; genres {list(required)} required." if required else "."),
        )


class TopPicks(CatalogRecipe):
    id = "top_picks"
    description = "Personalized: affinity-weighted blend of top-affinity genres and seed recommendations."
    requires_signals = True

    def variants(self, media_type, signals, today):
        return [{}] if not signals.empty else []

    def facets(self, params, media_type):
        return frozenset({"personal"})

    def build(self, params, ctx):
        s, m = ctx.signals, ctx.media_type
        if s.empty:
            return None
        sources: list[SourceQuery] = []
        for g in [g for g in s.top_genres(m, 6) if g not in vocab.noise_genres(m)][:3]:   # noise genres are excluded
            f = _noise(m) & Filters(genres=all_of(g), votes_min=_floor(m, 300, 80), rating_min=6.8)
            sources.append(discover(m, f, sort="rating", pages=2, weight=0.6, label=f"discover/genre:{g}"))
        seeds = sorted((x for x in s.seeds if x.key.media_type is m), key=lambda x: (-x.weight, x.key))[:3]
        for seed in seeds:
            sources.append(SourceQuery("recommendations", m, subject=seed.key.tmdb_id, pages=1, weight=1.0,
                                       label=f"recommendations:{seed.key.tmdb_id}"))
        if not sources:
            return None
        return VariantPlan(
            title="Top Picks for You", sources=tuple(sources),
            filters=_noise(m) & Filters(votes_min=_floor(m, 50, 20)), min_items=10,
            exclude=frozenset(x.key for x in seeds),
            rank=RankProfile(quality=0.3, confidence=0.1, popularity=0.05, novelty=0.1, relevance=0.15,
                             affinity=0.30, temperature=0.05, diversity=0.3, genre_cap=0.4),
            explanation=f"Signals from {s.source}: top genres + recommendations of top seeds.",
        )


# ------------------------------------------------------------------ registry

LIBRARY: dict[str, CatalogRecipe] = {r.id: r for r in (
    Trending(), Popular(), Upcoming(), NewReleases(), Rediscovered(), GenreEssentials(), CrowdPleasers(),
    GenreBlend(), HiddenGems(), TopRatedDecade(), BestOfYear(), WorldCinema(), Anime(), KeywordTheme(),
    StudioSpotlight(), PersonSpotlight("director"), PersonSpotlight("actor"), MoreLike(), TopPicks(), PeopleBlend(),
)}


def get_recipe(recipe_id: str) -> CatalogRecipe:
    try:
        return LIBRARY[recipe_id]
    except KeyError:
        raise KeyError(f"Unknown recipe {recipe_id!r}; known: {', '.join(sorted(LIBRARY))}") from None


def relaxations(recipe: CatalogRecipe, params: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Semantics-preserving loosened variants (vote floors only; titles stay truthful)."""
    return [{**params, "relax": n} for n in range(1, recipe.max_relax + 1)]


# The planner-facing ``composed`` recipe lives in its own module, which imports names defined
# above and registers itself in LIBRARY (works whichever module is imported first).
from . import composed as _composed  # noqa: E402,F401
from .semantic import recipe as _concept  # noqa: E402

LIBRARY[_concept.ConceptTheme.id] = _concept.ConceptTheme()
from .semantic import described as _described  # noqa: E402,F401  (registers itself, like composed)


class MoreLikeThese(CatalogRecipe):
    """P11.9 multiple-seed shelf: several related titles the user watched (one interest cluster) behind one shelf.

    Sources: TMDB recommendations for every seed (a title recommended for several seeds gathers their weights,
    so agreement ranks first) and, with a discovery library, a semantic search from the seeds' combined story
    vector. The name lists the seeds ("Because You Watched A, B and C"): a statement of evidence, not a claim."""
    id = "more_like_these"
    description = "TMDB recommendations shared by several related watched titles, with semantic support."

    def variants(self, media_type, signals, today):
        # normally planned from interest clusters; as a configured recipe, the two strongest seeds of this media
        seeds = sorted((s for s in signals.seeds if s.key.media_type is media_type),
                       key=lambda s: (-s.weight, s.key))[:2]
        if len(seeds) < 2:
            return []
        return [{"seeds": [str(s.key) for s in seeds], "seed_titles": [s.title for s in seeds]}]

    def facets(self, params, media_type):
        return frozenset(f"seed:{s}" for s in params.get("seeds") or ())

    def build(self, params, ctx):
        m = ctx.media_type
        keys = [MediaKey.parse(s) for s in params.get("seeds") or ()]
        names = [str(t) for t in params.get("seed_titles") or ()]
        if len(keys) < 2 or len(names) != len(keys) or any(k.media_type is not m for k in keys):
            return None
        sources = [SourceQuery("recommendations", m, subject=k.tmdb_id, pages=1, weight=1.0 / len(keys) + 0.2,
                               label=f"recommendations:{k.tmdb_id}") for k in keys]
        from .semantic.hybrid import LABEL, current
        if current() is not None:
            spec = ",".join(f"{k.tmdb_id}:1.0" for k in keys)
            sources.append(SourceQuery("semantic", m, params=(("mode", "taste"), ("k", "150"), ("seeds", spec)),
                                       weight=0.5, label=LABEL))
        from .review_policy import variant
        # A preference cluster can contain ratings or matched favorites without a play.
        signals = ctx.signals
        known = signals.watched | (signals.completed or frozenset()) | {s.key for s in signals.seeds if s.reason == "watched"}
        neutral = variant() != "legacy" and any(k not in known and (
            k in signals.ratings or k in signals.title_evidence or any(s.key == k for s in signals.seeds))
            for k in keys)
        title = ("More Like " if neutral else "Because You Watched ") + (", ".join(names[:-1]) + " and " + names[-1])
        return VariantPlan(
            title=title, sources=tuple(sources), filters=_noise(m) & Filters(votes_min=_floor(m, 50, 20)),
            min_items=10, exclude=frozenset(keys),
            rank=RankProfile(quality=0.3, confidence=0.1, popularity=0.05, relevance=0.45, affinity=0.10,
                             temperature=0.04, diversity=0.2, genre_cap=0.7),
            explanation=f"TMDB recommendations shared by {len(keys)} related titles"
                        + (" with semantic support from their combined story vector." if current() else "."))


LIBRARY[MoreLikeThese.id] = MoreLikeThese()
