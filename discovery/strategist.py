"""Page-level recommendation strategies for automatic shelves (P7.1).

A homepage group is a set of complementary strategies, not a set of independently rotating
recipes. For every group generation the strategist proposes, for each automatic shelf
(``SlotSpec.mode == "auto"``), an ordered list of *ideas*: concrete, verifiable themes built
from the existing recipe library and the ``composed`` spec, scored against the user's taste.

* **Group intent** (:class:`GroupIntent`) decides what a good page looks like:

  ===========  ==============================================================================
  for_you      personalized: seeds, favourite people, liked genres seen from new angles
  discover     exploration and novelty that stays relevant (no unrelated content forced in)
  themed       distinct shelves inside an umbrella scope (e.g. Korean cinema, anime)
  trending     trending, popular, new and upcoming
  ===========  ==============================================================================

  Group names are display labels; only the intent and its scope steer recommendations.
* **Page rules.** At most ``max_seed_shelves`` (1) Because-You-Watched shelves when other ideas
  exist. A second idea from the same family costs score; an identical theme (here, in another
  group's live rows or in this shelf's recent history) and a repeated title are excluded.
  Shelves the owner configured explicitly are never removed: they only count toward the page.
* **Meaningful themes only.** Ideas without a content facet ("Films", "Series") are never
  produced (:func:`informative`); every title is the recipe's literal, verified title.
* **Sparse results.** Each shelf gets bounded alternatives: other eligible ideas, then the same
  idea with *soft* taste modifiers dropped (runtime, era, taste-derived language). Group scope and
  shelf filters are hard and never dropped.
* Pure and deterministic: same inputs and generation, same plan. No network.
"""
from __future__ import annotations

import hashlib
from collections import Counter
import json
import re
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Iterable, Mapping, Sequence

from . import vocab
from .composed import canonical, compose_title
from .model import MediaKey, MediaType, RowResult, variant_key
from .recipes import CURATED_SEEDS, GENRE_BLENDS, STUDIOS, THEMES, get_recipe
from . import curation
from . import concept_evidence
from .choice_model import ChoiceModel
from .review_policy import choices
from .semantic.concepts import CONCEPTS, available as concepts_for
from .semantic.hybrid import current as semantic_session
from .signals import PreferenceSignals, medium_of
from .media_mix import MediaMix, anime_theme as _anime_theme, non_western_place as _non_western_place

MOVIE, SERIES = MediaType.MOVIE, MediaType.SERIES
INTENTS = ("for_you", "discover", "themed", "trending")
GENERIC_TITLES = frozenset({"film", "films", "movie", "movies", "series", "tv", "tv shows", "tv series", "shows",
                            "discover films", "discover series", "discover movies", "titles", "picks"})
CONTENT_FIELDS = ("genres_all", "genres_any", "keywords_any", "company", "language", "country", "year_from",
                  "year_to")
MAX_ALTERNATIVES = 4          # sharp ideas per shelf (primary + 3); then broad safety ideas, then stale ones
SAFETY_IDEAS = 2
STALE_IDEAS = 2

# Genres a liked genre plausibly leads to (exploration stays adjacent, not random).
ADJACENT = {
    MOVIE: {878: (14, 9648, 12), 53: (9648, 80, 27), 80: (53, 18, 9648), 27: (9648, 53, 14), 18: (36, 10749, 80),
            35: (10749, 16, 12), 10749: (35, 18), 14: (12, 16, 878), 12: (14, 37, 28), 28: (12, 53, 80),
            9648: (53, 80, 27), 16: (14, 12, 35), 36: (10752, 18), 10752: (36, 18), 37: (12, 28), 99: (36,),
            10751: (16, 12, 14), 10402: (18, 99)},
    SERIES: {10765: (9648, 10759, 16), 80: (9648, 18), 9648: (80, 10765), 18: (80, 10768, 35), 35: (18, 16),
             16: (10765, 35), 10759: (10765, 80), 99: (18,), 10768: (18,), 10751: (16, 35)},
}
# Curated keyword themes (recipes.THEMES) and the genres they belong to, for matching taste.
THEME_GENRES = {
    "time_travel": {878, 10765}, "heist": {80, 53}, "dystopia": {878, 10765}, "psychological_thriller": {53, 9648},
    "coming_of_age": {18, 35}, "space_travel": {878, 10765}, "true_story": {18, 36}, "cyberpunk": {878, 10765},
    "whodunit": {9648, 80}, "survival": {12, 10759}, "post_apocalyptic": {878, 10765, 27},
    "revenge": {53, 28, 80}, "serial_killer": {80, 53, 9648}, "artificial_intelligence": {878, 10765},
}
# Curated keyword sets (P7.2): an editorial name for a set of verified TMDB keywords. The query asks for
# titles carrying at least one of the keywords (members TMDB lacks are skipped, never approximated), so the
# name describes exactly what is shown. ``genres``: liked genres that make the set relevant.
CURATED_SETS = {
    "reality": {"titles": {MOVIE: "Reality Is Not What It Seems", SERIES: "Series Where Reality Is Not What It Seems"},
                # P7.11: no "parallel world": on TMDB it mostly tags isekai anime (stage 3: KONOSUBA, The Rising
                # of the Shield Hero), which is fantasy adventure, not reality being other than it seems
                "keywords": ("alternate reality", "simulated reality", "dream"),
                "genres": {878, 9648, 53, 10765}},
    "mind_bending": {"titles": {MOVIE: "Mind-Bending Sci-Fi", SERIES: "Mind-Bending Sci-Fi Series"},
                     "keywords": ("time loop", "time travel", "alternate reality"),
                     # P7.12: "mind-bending" is a claim. TMDB's time-travel series are mostly romantic comedies
                     # (Lovely Runner, Familiar Wife): series need mystery or crime, comedy and family are left out
                     "spec": {MOVIE: {"genres_all": [878], "genres_none": [35, 10751]},
                              SERIES: {"genres_all": [10765], "genres_any": [9648, 80], "genres_none": [35, 10751, 10762]}},
                     "genres": {878, 10765}},
    "cult": {"titles": {MOVIE: "Modern Cult Classics"}, "keywords": ("cult film",), "spec": {MOVIE: {"year_from": 1990}},
             "genres": None},
    "conspiracy": {"titles": {MOVIE: "Conspiracy Thrillers", SERIES: "Conspiracy Series"}, "keywords": ("conspiracy",),
                   "spec": {MOVIE: {"genres_all": [53]}}, "genres": {53, 80, 9648, 10768}},
}
# Editorial names for exact genre combinations (anime + mystery is a mystery: it keeps you guessing).
EDITORIAL = {(MOVIE, "anime", 9648): "Anime Films That Keep You Guessing",
             (SERIES, "anime", 9648): "Anime Series That Keep You Guessing"}
ANIME_GENRES = {MOVIE: (14, 28, 878, 27, 35, 18, 9648, 10749, 12), SERIES: (10765, 10759, 35, 18, 9648, 80)}
CLASSIC_DECADES = (1970, 1980, 1990, 2000)

# Intent weights: (relevance, novelty, jitter). Jitter varies equally good ideas across rotations.
WEIGHTS = {"for_you": (0.78, 0.12, 0.10), "discover": (0.45, 0.43, 0.12), "themed": (0.55, 0.30, 0.15),
           "trending": (0.5, 0.2, 0.3)}
FAMILY_PENALTY = 0.25          # second shelf of the same shape on the page; a third costs three times as much
LIVE_FAMILY_PENALTY = 0.06     # per live shelf of the same family in other groups
SIMILAR_PENALTY = 0.35         # facet Jaccard >= 0.5 with a shelf on the page or live elsewhere
LAST_FAMILY_PENALTY = 0.08     # this shelf used the same family last rotation
LEAD_PENALTY = 0.15            # per shelf on the page whose title opens with the same word ("Acclaimed ...")
INFEASIBLE_PENALTY = 0.6       # the idea recently came back with too few titles for this group
# P7.11: variety beyond shapes. Every shelf has a recommendation *angle* (how it picks titles: strategy_angle) and a
# *subject* (what it is about: subject). Different shapes can still feel alike: "Highly Rated Anime Series" beside
# "Highly Rated Fantasy Anime Series" (both rating-led), or three Adventure shelves through three different angles
# (stage 3). Both penalties are small next to relevance gaps, so a much better-matching idea still wins.
ANGLE_PENALTY = 0.12           # per shelf in the group with the same angle (and a different shape)
SUBJECT_PENALTY = 0.10         # per shelf in the group about the same genre or language, scaled by the overlap
LIVE_SUBJECT_PENALTY = 0.03    # per shelf live in another group about the same genre or language
# P7.12 homepage-wide strategy variety: the same angle in another group costs a little; a second rating-led shelf
# ("Highly Rated ...", "Highest-Rated ...", "Essential ...") anywhere on the homepage costs much more
LIVE_ANGLE_PENALTY = 0.06
RATING_PAGE_PENALTY = 0.22
# P7.12 generic labels: a shelf whose only content is one broad genre ("Underrated Drama Series", "Drama Series of
# the 2010s") or only the anime format ("Anime Films") yields to a sharper theme when one is close in score
GENERIC_PENALTY = 0.15
# P7.12: a shelf about exactly the subject of a sibling ("Korean Drama Series" beside "New Korean Dramas") costs more
IDENTICAL_SUBJECT_PENALTY = 0.15
LIVE_IDENTICAL_SUBJECT_PENALTY = 0.06
BROAD_GENRES = {MOVIE: frozenset({18, 35, 10749, 10751}), SERIES: frozenset({18, 35, 10751, 10759, 10765})}
# Series genres expressed as film-genre concepts, so "Action & Adventure Series" and "Adventure Movies" share one
TV_CONCEPTS = {10759: (28, 12), 10765: (878, 14), 10768: (10752,), 10762: (10751,)}
STRATEGY_PREFERENCES = ("watched", "genres", "creators", "hidden_gems", "exploration")
STRATEGY_LEVELS = ("less", "balanced", "more")
STRATEGY_BIAS = {"less": -0.18, "balanced": 0.0, "more": 0.18}
# Which Guided strategy preference each idea family answers to (P7.10: genre angles are "genres"; only real
# exploration is "exploration"; families with no mapping are not biased at all).
PREFERENCE_FAMILIES = {"seed": "watched", "personal": "watched", "genre": "genres", "blend": "genres",
                       "acclaimed": "genres", "anime": "genres", "decade": "genres", "recent": "genres",
                       "runtime": "genres", "microgenre": "genres", "creator": "creators", "gems": "hidden_gems",
                       "exploration": "exploration", "underrepresented": "exploration", "international": "exploration",
                       "emerging": "watched"}
INTEREST_BOOST = 0.15      # ideas on a genre the user named as an interest (``GroupIntent.interests``)
WATCHED_SEED_BOOST = 0.32  # editorial starter emphasis, below the reserved-seed penalty
# Familiar / Exploratory influence the themes chosen. Title popularity is
# evaluated separately inside eligible rows and never participates in planning.
DISCOVERY_WEIGHT = 0.4


# ------------------------------------------------------------------ contract types

def normalize_strategy_preferences(value: Mapping[str, str]) -> dict[str, str]:
    """Validate optional soft preferences for automatic For You themes."""
    if not isinstance(value, Mapping):
        raise ValueError("Choose strategy preferences from the supported options.")
    if any(key not in STRATEGY_PREFERENCES or level not in STRATEGY_LEVELS for key, level in value.items()):
        raise ValueError("Choose Less, Balanced, or More for each supported strategy.")
    return dict(value)


@dataclass(frozen=True, slots=True)
class GroupIntent:
    """What a group is for. ``scope`` is an umbrella the whole group stays inside (hard):
    ``genres_any`` (TMDB genre ids; movie and series ids are both accepted, each shelf keeps the ones
    valid for its media type), ``language``, ``country``, ``keywords`` (names), ``year_from``/``year_to``,
    ``anime`` (true: Japanese animation)."""
    kind: str = "for_you"
    scope: Mapping[str, Any] = field(default_factory=dict)
    max_seed_shelves: int = 1
    strategy_preferences: Mapping[str, str] = field(default_factory=dict)
    # P7.10: soft interests the user stated (TMDB genre ids of either media type; the dashboard's
    # ``fixed_interests``). They favour matching ideas and, without tracker history, seed the taste.
    interests: tuple[int, ...] = ()
    prefer_watched_seed: bool = False

    def __post_init__(self) -> None:
        if self.kind not in INTENTS:
            raise ValueError(f"intent must be one of {INTENTS}")
        unknown = set(self.scope) - {"genres_any", "language", "country", "keywords", "year_from", "year_to", "anime"}
        if unknown:
            raise ValueError(f"unknown intent scope fields {sorted(unknown)}")
        if not 0 <= int(self.max_seed_shelves) <= 10:
            raise ValueError("max_seed_shelves must be 0..10")
        object.__setattr__(self, "strategy_preferences", normalize_strategy_preferences(self.strategy_preferences))
        interests = tuple(sorted({int(g) for g in (self.interests or ())}))
        if any(g <= 0 for g in interests):
            raise ValueError("interests must be TMDB genre ids")
        object.__setattr__(self, "interests", interests)
        if type(self.prefer_watched_seed) is not bool:
            raise ValueError("prefer_watched_seed must be a boolean")

    @classmethod
    def parse(cls, data: Mapping[str, Any] | str | None) -> "GroupIntent | None":
        if data is None:
            return None
        if isinstance(data, str):
            return cls(data)
        return cls(str(data.get("kind", "for_you")), dict(data.get("scope") or {}),
                   int(data.get("max_seed_shelves", 1)), data.get("strategy_preferences", {}),
                   tuple(data.get("interests") or ()), data.get("prefer_watched_seed", False))

    def to_json(self) -> dict[str, Any]:
        payload = {"kind": self.kind, "scope": dict(self.scope), "max_seed_shelves": self.max_seed_shelves}
        if self.strategy_preferences:
            payload["strategy_preferences"] = dict(self.strategy_preferences)
        if self.interests:
            payload["interests"] = list(self.interests)
        if self.prefer_watched_seed:
            payload["prefer_watched_seed"] = True
        return payload

    @property
    def seed_limit(self) -> int:
        """Because-You-Watched shelves allowed on the page: an explicit "more" preference allows one more."""
        return self.max_seed_shelves + (1 if self.strategy_preferences.get("watched") == "more" else 0)


@dataclass(frozen=True, slots=True)
class Person:
    role: str          # director | actor
    id: int
    name: str
    score: float


@dataclass(frozen=True, slots=True)
class Taste:
    signals: PreferenceSignals = PreferenceSignals()
    people: tuple[Person, ...] = ()
    home_language: str = "en"

    @classmethod
    def build(cls, signals: PreferenceSignals, theme_context: Mapping[str, Any] | None = None,
              home_language: str = "en") -> "Taste":
        """People affinities come from the tracker's theme context (``preferences.long_term``)."""
        people: dict[tuple[str, int], Person] = {}
        prefs = (theme_context or {}).get("preferences") or {}
        for horizon, weight in (("long_term", 1.0), ("recent", 0.8)):
            for role, name in (("director", "directors"), ("actor", "actors")):
                for row in ((prefs.get(horizon) or {}).get(name) or {}).get("positive", ()):
                    key = str(row.get("key", ""))
                    if not key.isdigit() or float(row.get("score", 0)) <= 0:
                        continue
                    person = Person(role, int(key), str(row.get("label") or ""), float(row["score"]) * weight)
                    old = people.get((role, person.id))
                    if person.name and (old is None or person.score > old.score):
                        people[(role, person.id)] = person
        ranked = tuple(sorted(people.values(), key=lambda p: (-p.score, p.role, p.id)))
        return cls(signals, ranked, home_language)

    @property
    def empty(self) -> bool:
        """No preference evidence. A watch history alone (``PreferenceSignals.exclusions_only``) hides titles
        but says nothing about taste, so it plans like a new user (P7.11)."""
        s = self.signals
        return not (s.ratings or s.seeds or s.recent or s.watchlist or s.genre_affinity or s.language_affinity
                    or s.medium_language_affinity or s.decade_affinity or s.country_affinity or s.year_affinity or s.keyword_affinity
                    or self.people)

    def genres(self, m: MediaType) -> list[tuple[int, float]]:
        """Positive genre affinities, normalized so the favourite is 1.0."""
        # Tracker records can carry a movie-only code on a series (or vice
        # versa). Filter before scaling and choosing the top four so an
        # unsupported label cannot crowd out a valid interest or crash ideas.
        supported = vocab.genre_names(m)
        raw = sorted(((g, w) for (t, g), w in self.signals.genre_affinity.items() if t is m and w > 0
                      and g in supported and g not in self.signals.avoided_genres(m) and g not in vocab.noise_genres(m)),
                     key=lambda x: (-x[1], x[0]))
        top = raw[0][1] if raw else 1.0
        return [(g, round(w / top, 4)) for g, w in raw]

    def languages(self, medium: str | None = None) -> list[tuple[str, float]]:
        """Non-home languages, scaled against the user's top language overall (home included), so a
        faint secondary language stays faint instead of becoming the favourite.

        ``medium`` (P11.7): the language evidence *within* that medium (anime, animation, film, series), with only a
        limited share transferred from other media, so Japanese anime viewing does not make "Japanese Cinema" a
        favourite theme. None keeps the overall view (shelves that are not about one medium)."""
        s = self.signals
        top = max((w for w in s.language_affinity.values() if w > 0), default=1.0)
        if medium is None:
            weights = dict(s.language_affinity)
        else:
            # A shelf themed on a language needs evidence from that medium; only a user who chose Exploratory
            # discovery also gets languages carried over from another medium (at CROSS_MEDIUM strength).
            exploratory = s.discovery is not None and s.discovery >= EXPLORATORY
            known = set(s.language_affinity) | {k.split(":", 1)[1] for k in s.medium_language_affinity}
            weights = {lang: (s.language_for(medium, lang) or 0.0) if exploratory else s.own_language(medium, lang)
                       for lang in known}
            top = max([top, *(w for w in weights.values() if w > 0)])
        raw = sorted(((l, w) for l, w in weights.items()
                      if w > 0 and l != self.home_language and l not in s.avoid_languages
                      and w / top >= 0.2), key=lambda x: (-x[1], x[0]))
        return [(l, round(w / top, 4)) for l, w in raw]

    def decades(self) -> list[tuple[int, float]]:
        raw = sorted(((d, w) for d, w in self.signals.decade_affinity.items() if w > 0), key=lambda x: (-x[1], x[0]))
        top = raw[0][1] if raw else 1.0
        return [(int(d), round(w / top, 4)) for d, w in raw]

    def keywords(self) -> list[tuple[str, float]]:
        raw = sorted(((k, w) for k, w in self.signals.keyword_affinity.items()
                      if w > 0 and k not in self.signals.avoid_keywords), key=lambda x: (-x[1], x[0]))
        top = raw[0][1] if raw else 1.0
        return [(k, round(w / top, 4)) for k, w in raw]


EXPLORATORY = 0.6      # signals.discovery at or above this: the user chose Exploratory discovery


@dataclass(frozen=True, slots=True)
class Idea:
    family: str
    recipe: str
    params: Mapping[str, Any]
    relevance: float               # 0..1: how well it matches the user's taste (or a neutral prior)
    novelty: float                 # 0..1: exploration value
    reason: str                    # human explanation (kept in provenance)
    soft: tuple[str, ...] = ()     # params that only came from taste and may be dropped when sparse
    tags: tuple[str, ...] = ()     # extra similarity facets (e.g. the genre a curated microgenre belongs to)

    def identity(self, m: MediaType) -> str:
        return theme_identity(self.recipe, self.params, m)

    def facets(self, m: MediaType) -> frozenset[str]:
        return get_recipe(self.recipe).facets(self.params, m) | {f"family:{family_of(self.recipe, self.params)}",
                                                                 *self.tags}


@dataclass(frozen=True, slots=True)
class ShelfPlan:
    """Bounded, ordered ideas for one shelf. ``roles``: primary | broadened | alternative | safety | stale.

    safety: the broadest still-meaningful ideas (fewest dimensions), so a sparse niche never empties the
    shelf. stale: themes shown in the last rotations, used only when nothing fresh fills (they repeat)."""
    key: str
    ideas: tuple[Idea, ...]
    scores: tuple[float, ...]
    roles: tuple[str, ...] = ()
    bases: tuple[Mapping[str, Any], ...] = ()     # structured "why" per idea (explain())

    def to_json(self) -> dict[str, Any]:
        return {"key": self.key, "ideas": [{"family": i.family, "recipe": i.recipe, "params": dict(i.params),
                                            "reason": i.reason, "score": s, "role": r, "basis": dict(b)}
                                           for i, s, r, b in zip(self.ideas, self.scores, self.roles,
                                                                 self.bases or ({},) * len(self.ideas))]}


@dataclass(frozen=True, slots=True)
class ShelfRequest:
    key: str
    media_type: MediaType
    discovery: float | None = None
    # theme pool (P7.2): only these (recipe, params or None = every variant) are eligible for this shelf
    pool: tuple[tuple[str, Mapping[str, Any] | None], ...] | None = None
    # P13 media preferences (None = personalized with anime included, the earlier behaviour)
    mix: "MediaMix | None" = None


# ------------------------------------------------------------------ shared helpers (also used by the engine)

def theme_identity(recipe_id: str, params: Mapping[str, Any], m: MediaType) -> str:
    base = {k: v for k, v in params.items() if k not in ("relax", "title", "discovery")}
    return f"{m.value}:{recipe_id}:{json.dumps(base, sort_keys=True, default=str)}"


def theme_strategy(recipe_id: str, params: Mapping[str, Any]) -> str:
    """Coarse strategy class of a theme (used by the engine's ``diverse_themes`` ranking)."""
    if recipe_id == "composed":
        if params.get("keywords_any") or params.get("mode") == "gems":
            return "niche"
        if params.get("year_from") or params.get("year_to"):
            return "era"
        if params.get("runtime_max"):
            return "runtime"
        if params.get("mode") == "recent":
            return "recent"
        if params.get("mode") == "acclaimed":
            return "acclaim"
        if params.get("mode") == "popular":
            return "popularity"
        if params.get("country") or params.get("language"):
            return "international"
        if params.get("genres_all") or params.get("genres_any"):
            return "genre"
        return "general"
    return {
        "actor": "creator", "director": "creator", "studio": "creator",
        "more_like": "watched", "world_cinema": "international", "genre_essentials": "genre", "genre_blend": "genre",
        "hidden_gems": "niche", "theme": "niche", "concept": "niche", "top_rated_decade": "era", "rediscovered": "era",
        "new_releases": "recent", "upcoming": "recent", "trending": "popularity", "popular": "popularity",
    }.get(recipe_id, recipe_id)


def family_of(recipe_id: str, params: Mapping[str, Any]) -> str:
    """Fine-grained family of any theme (also for shelves the strategist did not choose)."""
    if recipe_id == "concept" and curation.on("editorial"):
        return "mood" if params.get("concept") in MOOD_CONCEPTS and not params.get("facet") else "story"
    if recipe_id in ("more_like", "more_like_these"):
        return "seed"
    if recipe_id in ("director", "actor", "studio"):
        return "creator"
    if recipe_id == "anime":
        return "anime"
    if recipe_id == "composed":
        anime = params.get("language") == "ja" and 16 in (params.get("genres_all") or ())
        if params.get("keywords_any"):
            return "microgenre"
        if params.get("runtime_max"):
            return "runtime"
        if params.get("year_from") or params.get("year_to"):
            return "decade"
        if params.get("mode") == "recent":
            return "recent"
        if params.get("mode") == "gems":
            return "gems"
        if anime:                       # the visible angle first; plain anime shelves are "anime"
            return "anime" if len(params.get("genres_all") or ()) <= 2 and params.get("mode") != "acclaimed" else "acclaimed"
        if params.get("language") or params.get("country"):
            return "international"
        if len(params.get("genres_all") or ()) >= 2:
            return "blend"
        return "acclaimed" if params.get("mode") == "acclaimed" else "genre"
    return {"theme": "microgenre", "concept": "microgenre", "genre_blend": "blend", "world_cinema": "international", "hidden_gems": "gems",
            "top_rated_decade": "decade", "best_of_year": "decade", "rediscovered": "classics",
            "new_releases": "recent", "upcoming": "upcoming", "trending": "trending", "popular": "popular",
            "genre_essentials": "acclaimed", "crowd_pleasers": "popular", "top_picks": "personal"}.get(recipe_id, recipe_id)


MOOD_CONCEPTS = {"atmospheric_international", "slow_burn_mysteries", "psychological_horror", "anime_mind"}


def strategy_preference(idea: Idea) -> str | None:
    """Resolve the editorial purpose before falling back to the conventional family settings."""
    if curation.on("editorial") and idea.family == "microgenre":
        if idea.params.get("gems"):
            return "hidden_gems"
        if idea.recipe in ("concept", "theme") or idea.params.get("keyword_set"):
            return None
    return PREFERENCE_FAMILIES.get(idea.family)


ANGLES = ("watched", "creators", "genre", "microgenre", "gems", "rating", "international", "era", "runtime",
          "recent", "popular", "exploration", "emerging", "personal")


def strategy_angle(recipe_id: str, params: Mapping[str, Any], family: str | None = None) -> str:
    """How a shelf recommends, as a viewer perceives it (P7.11; one of ANGLES). Coarser than ``family_of``:
    every rating-led shelf ("Highly Rated ...", "Highest-Rated ...", "Essential ...", anime "Highly Rated") is
    "rating", whatever recipe made it. ``family``: the planner's idea family, whose exploration-type origins
    (exploration, underrepresented, emerging) are angles of their own."""
    if family in ("exploration", "underrepresented"):
        # P7.12: what the viewer reads decides. An exploration idea named "Highly Rated Westerns" is a rating
        # shelf on the page, so a second "Highly Rated ..." elsewhere repeats it
        return "rating" if params.get("mode") == "acclaimed" else "exploration"
    if family == "emerging":
        return "emerging"
    if recipe_id == "anime":
        return {"acclaimed": "rating", "gems": "gems", "new": "recent", "popular": "popular"}.get(
            str(params.get("mode")), "genre")
    if recipe_id == "composed":
        mode = params.get("mode")
        if params.get("keywords_any"):
            return "microgenre"
        if params.get("runtime_max"):
            return "runtime"
        if params.get("year_from") or params.get("year_to"):
            return "era"
        if mode in ("recent", "gems", "popular"):
            return str(mode)
        if mode == "acclaimed":
            return "rating"
        anime = params.get("language") == "ja" and 16 in (params.get("genres_all") or ())
        if (params.get("language") and not anime) or params.get("country"):
            return "international"
        return "genre"
    return {"more_like": "watched", "more_like_these": "watched", "director": "creators", "actor": "creators", "studio": "creators",
            "people": "creators", "theme": "microgenre", "concept": "microgenre", "genre_blend": "genre", "genre_essentials": "rating",
            "world_cinema": "international", "hidden_gems": "gems", "top_rated_decade": "era", "best_of_year": "era",
            "rediscovered": "era", "new_releases": "recent", "upcoming": "recent", "trending": "popular",
            "popular": "popular", "crowd_pleasers": "popular", "top_picks": "personal"}.get(recipe_id, recipe_id)


def subject(recipe_id: str, params: Mapping[str, Any]) -> frozenset[str]:
    """What a shelf is about (P7.11): genre concepts (series genres mapped onto film genres), a non-English
    language or a country, and keywords. Animation is left out: it is a format, and an anime viewer's page is
    meant to be mostly anime. Seeds, people and trending shelves have no fixed subject."""
    p = params
    genres = set(p.get("genres_all") or ()) | set(p.get("genres_any") or ())
    if p.get("genre"):
        genres.add(int(p["genre"]))
    if p.get("genres"):
        genres |= {int(x) for x in str(p["genres"]).split(",") if x}
    keywords = list(p.get("keywords_any") or ())
    if recipe_id == "theme" and p.get("theme") in THEMES:
        theme = THEMES[p["theme"]]
        genres |= set(theme.genres_movie) | set(theme.genres_tv)
        keywords.append(theme.keyword)
    if recipe_id == "concept" and p.get("concept") in CONCEPTS:
        c = CONCEPTS[p["concept"]]
        genres |= set(c.genres_movie) | set(c.genres_tv)
        keywords.append("concept:" + c.key)
        if p.get("facet"):
            keywords.append("story:" + str(p["facet"]))
        from .semantic.concepts import FAMILY_OF
        if FAMILY_OF.get(c.key):
            keywords.append("cfam:" + FAMILY_OF[c.key])                # P11.9: related concepts share a subject
        if c.language:
            p = {**p, "language": c.language}
        if p.get("lang") and not p.get("language"):
            p = {**p, "language": p["lang"]}            # P11.10: "Korean ..." concepts are Korean shelves
        if p.get("anime"):
            genres.add(16)
            p = {**p, "language": "ja"}
    out = {f"g:{c}" for g in genres if int(g) != 16 for c in TV_CONCEPTS.get(int(g), (int(g),))}
    language = p.get("language") or p.get("lang")
    anime = recipe_id == "anime" or (language == "ja" and 16 in genres)
    if language and language != "en" and not anime:
        out.add(f"lang:{language}")
    if p.get("country") and p["country"] != "US":
        out.add(f"country:{p['country']}")
    out |= {f"kw:{k}" for k in keywords}
    return frozenset(out)


def same_subject(a: tuple[frozenset[str], frozenset[str]], b: tuple[frozenset[str], frozenset[str]]) -> bool:
    """(subject, identity subject) pairs about substantially the same thing (P7.12): one subject contains the other
    ("Crime Dramas" / "Crime Drama Series"), or both are only the anime format ("Underrated Anime Series" /
    "Underrated Anime Series of the 2020s"). Genre-specific anime shelves are different subjects."""
    (sa, ia), (sb, ib) = a, b
    if sa and sb and (sa <= sb or sb <= sa):
        return True
    return ia == ib == frozenset({"anime"})


DEBUG_SCORES: list | None = None    # research diagnostics: set to [] to record planner scores
TWIN_PENALTY = 0.55           # P11.9: the same idea in the other media type on this page ("Highly Rated Crime
LIVE_TWIN_PENALTY = 0.35      # Movies" + "... Series"); in another group; or in the group's previous rotation
RECENT_TWIN_PENALTY = 0.25
PLAIN_PENALTY = 0.15          # one genre + a rating angle ("Underrated Adventure Movies") when sharper ideas exist
PLACE_REPEAT_PENALTY = 0.14   # a language or country already on this page (any group)
RECENT_PLACE_PENALTY = 0.22   # P11.10: the same language or country as the page's previous rotation
VOICE_RECENT_PENALTY = 0.15  # P11.10: per actor spotlight on the page in the last 3 rotations
LONG_MEMORY_PENALTY = 0.2     # P11.10: an idea shown on the page in the last LONG_HISTORY rotations (decaying)
LONG_HISTORY = 10
ANIME_SHARE = 0.05            # per anime-format shelf already in the group (For You and themed groups)
ANIME_SHARE_DISCOVER = 0.14   # ... and in Discover, which should range wider
CONCEPT_BONUS = 0.08          # an editorial story concept the user's taste supports
# P13 media balance (theme level): non-Western place and anime ideas chosen automatically. Balanced spreads them
# across the page; Western-leaning also starts them lower. Explicit, themed-group and pool shelves are unaffected.
MIX_BASE_PENALTY = {"balanced": 0.0, "western": 0.25}
MIX_REPEAT_PENALTY = {"balanced": 0.14, "western": 0.18}


def twin_key(recipe_id: str, params: Mapping[str, Any]) -> tuple | None:
    """A media-independent description of an idea (P11.9): shape, angle and subject without the media type, so
    the movie and series versions of one theme compare equal. None for shelves without a subject (seeds,
    people, trending), which have their own page rules."""
    about = subject(recipe_id, params)
    if not about:
        return None
    mode = params.get("mode") or params.get("set") or recipe_id
    return (family_of(recipe_id, params), str(mode), about, params.get("year_from"), params.get("year_to"))


def twins(a: tuple | None, b: tuple | None) -> bool:
    if a is None or b is None:
        return False
    return a[0] == b[0] and a[1] == b[1] and a[3:] == b[3:] and (a[2] <= b[2] or b[2] <= a[2])


def plain(recipe_id: str, params: Mapping[str, Any]) -> bool:
    """One genre and a rating or obscurity angle, nothing sharper: valid, but rarely a reason to browse."""
    if recipe_id != "composed" or params.get("mode") not in ("gems", "acclaimed"):
        return False
    return plainness(recipe_id, params) >= 1.0


def plainness(recipe_id: str, params: Mapping[str, Any]) -> float:
    """1.0: one genre (or just the anime format) with a rating or obscurity angle; 0.5: the same within a
    decade ("Underrated Fantasy Movies of the 2020s", sharper but still a genre list); 0 otherwise."""
    if recipe_id != "composed" or params.get("mode") not in ("gems", "acclaimed"):
        return 0.0
    genres = params.get("genres_all") or ()
    anime_format = params.get("language") == "ja" and 16 in genres      # the anime format, not a second subject
    if any(params.get(k) for k in ("keywords_any", "country", "company", "genres_any", "runtime_max", "concept"))             or (params.get("language") and not anime_format):
        return 0.0
    if len([g for g in genres if g != 16]) > 1:
        return 0.0
    return 0.5 if (params.get("year_from") or params.get("year_to")) else 1.0


def identity_subject(recipe_id: str, params: Mapping[str, Any]) -> frozenset[str]:
    """The subject plus the anime format, for "is this the same shelf?" checks only (P7.12): two shelves whose whole
    subject is anime ("Underrated Anime Series" beside "Underrated Anime Series of the 2020s") are the same shelf,
    while genre-specific anime shelves still overlap only partially and an anime-rich page stays possible."""
    p = params
    genres = set(p.get("genres_all") or ()) | set(p.get("genres_any") or ())
    anime = recipe_id == "anime" or ((p.get("language") or p.get("lang")) == "ja" and 16 in genres)
    return subject(recipe_id, params) | ({"anime"} if anime else frozenset())


def generic(recipe_id: str, params: Mapping[str, Any], m: MediaType) -> bool:
    """P7.12: a label with no sharper content than one broad genre or the anime format ("Underrated Drama Series",
    "Comedies of the 2000s", "Anime Films"). Still valid, but a stronger theme should usually win."""
    p = params
    if recipe_id in ("hidden_gems", "genre_essentials"):
        return p.get("genre") is None or int(p["genre"]) in BROAD_GENRES[m]
    if recipe_id == "top_picks":
        return True                     # "Top Picks for You": the broad last resort
    if recipe_id != "composed":
        return False
    if any(p.get(k) for k in ("keywords_any", "country", "company", "runtime_max", "genres_any")):
        return False
    genres = [g for g in p.get("genres_all") or () if g != 16]
    anime = p.get("language") == "ja" and 16 in (p.get("genres_all") or ())
    if p.get("language") and not anime:
        return False
    if anime:
        return not genres and p.get("mode") in ("balanced", "popular", None) and not (p.get("year_from") or p.get("year_to"))
    return len(genres) == 1 and genres[0] in BROAD_GENRES[m]


def generic_title(title: str) -> bool:
    return " ".join(str(title).casefold().split()).strip(" .!?") in GENERIC_TITLES


def informative(recipe_id: str, params: Mapping[str, Any], title: str | None = None) -> bool:
    """False for themes that say nothing ("Films", a composed spec with no content facet)."""
    if title is not None and generic_title(title):
        return False
    if recipe_id == "composed":
        return any(params.get(name) for name in CONTENT_FIELDS)
    return True


def preview_title(recipe_id: str, params: Mapping[str, Any], m: MediaType) -> str:
    """The title a recipe will produce, known before any request (for wording variety on the page)."""
    if params.get("title"):
        return str(params["title"])
    if recipe_id == "theme" and params.get("theme") in THEMES:
        return THEMES[params["theme"]].title
    if recipe_id == "concept" and params.get("concept") in CONCEPTS:
        from .semantic.concepts import composed_title
        facet = concept_evidence.FACETS.get(params.get("facet"))
        if facet and params["concept"] in facet.concepts:
            return facet.heading
        return composed_title(params["concept"], params, m) or CONCEPTS[params["concept"]].title
    if recipe_id == "world_cinema":
        key = "lang:" + str(params["lang"]) if params.get("lang") else "country:" + str(params.get("country"))
        return _world(m).get(key, "")
    if recipe_id == "genre_blend":
        a, b = (int(x) for x in str(params["genres"]).split(","))
        return GENRE_BLENDS[m].get((a, b), "")
    if recipe_id == "anime":
        return get_recipe("anime").MODES[m].get(params.get("mode"), "")
    return {"hidden_gems": "Underrated", "director": "Explore the Worlds", "actor": "Starring",
            "more_like": "Because You Watched" if params.get("reason") != "curated" else "More Like",
            "top_rated_decade": "Highest-Rated", "genre_essentials": "Essential", "studio": "From",
            "trending": "Trending", "popular": "Popular", "new_releases": "New", "upcoming": "Coming Soon",
            "top_picks": "Top Picks", "rediscovered": "Rediscovered", "crowd_pleasers": "Crowd-Pleasing"}.get(recipe_id, "")


def _lead(title: str) -> str:
    words = str(title).split()
    return words[0].casefold() if words else ""


def broad_spec(params: Mapping[str, Any]) -> bool:
    """A composed spec that is only one broad genre ("Adventure Movies", "New Fantasy Movies")."""
    facets = [k for k in ("keywords_any", "language", "country", "year_from", "year_to", "runtime_max", "company")
              if params.get(k)]
    genres = len(params.get("genres_all") or ()) + len(params.get("genres_any") or ())
    return not facets and genres <= 1 and params.get("mode") in ("balanced", "popular", "recent", None)


def dimensions(recipe_id: str, params: Mapping[str, Any]) -> int:
    """How many restricting dimensions a theme has (broader themes fill more reliably)."""
    if recipe_id == "concept" and params.get("facet"):
        return 2
    if recipe_id != "composed":
        return 1 + (1 if params.get("genre") or params.get("genres_all") else 0)
    n = len(params.get("genres_all") or ()) + (1 if params.get("genres_any") else 0)
    n += sum(1 for k in ("keywords_any", "language", "country", "runtime_max", "company") if params.get(k))
    n += 1 if (params.get("year_from") or params.get("year_to")) else 0
    return n + (1 if params.get("mode") in ("gems", "recent") else 0)


def explain(idea: Idea, taste: Taste, m: MediaType, intent: GroupIntent | None = None) -> dict[str, Any]:
    """A structured, truthful account of why an idea is on the page (P7.8 provenance ``basis``).

    Only facts the planner actually used: which seed, which people (and whether they came from the user's
    tracker or a curated list), which genres the user likes versus genres explored for novelty, the
    language and whether the user watches it, keywords, era, discovery mode, pool or themed scope. JSON-safe;
    no ids except the seed's TMDB key, which the user's own history already contains."""
    p, s = idea.params, taste.signals
    names = vocab.genre_names(m)
    base: dict[str, Any] = {"strategy": idea.family, "shape": family_of(idea.recipe, idea.params)}
    if intent is not None:
        base["intent"] = intent.kind
        if intent.scope:
            base["scope"] = dict(intent.scope)
    if idea.reason == "from this shelf's theme pool":
        base["kind"] = "pool"
    elif idea.recipe == "more_like":
        base.update(kind="seed", title=p.get("seed_title"), seed_reason=p.get("reason"),
                    personal=p.get("reason") != "curated")
        if p.get("genres_all"):
            base["kept_genres"] = [names.get(int(g), str(g)) for g in p["genres_all"]]
        return base
    elif idea.recipe in ("director", "actor"):
        mine = any(x.id == p.get("person_id") for x in taste.people)
        base.update(kind="person", role=idea.recipe, name=p.get("person"), source="tracker" if mine else "curated")
        return base
    elif idea.recipe == "people":
        base.update(kind="people", role=p.get("role"), names=[x[1] for x in p.get("people", ())],
                    source="tracker" if p.get("reason") == "favorite" else "curated")
        return base
    elif idea.recipe in ("trending", "popular", "new_releases", "upcoming"):
        base["kind"] = "trending"
        return base
    elif idea.recipe == "top_picks":
        base["kind"] = "personal_blend"
        return base
    else:
        base["kind"] = "starter" if taste.empty else ("scope" if intent is not None and intent.scope else "taste")
    genres = [*(p.get("genres_all") or ()), *(p.get("genres_any") or ())]
    if p.get("genre"):
        genres.append(int(p["genre"]))
    if p.get("genres"):
        genres += [int(x) for x in str(p["genres"]).split(",")]
    if idea.recipe == "theme" and p.get("theme") in THEMES:
        base["keywords"] = [THEMES[p["theme"]].keyword]
    if idea.recipe == "concept":
        base["concept"] = p.get("concept")
        if p.get("facet"):
            base["facet"] = p["facet"]
    genres += [int(t.split(":", 1)[1]) for t in idea.tags if t.startswith("genre:")]   # the liked genre it matched
    liked = dict(taste.genres(m))
    named = [g for g in dict.fromkeys(genres) if g in names and g != 16]
    if named:
        base["genres_liked"] = [names[g] for g in named if g in liked]
        base["genres_new"] = [names[g] for g in named if g not in liked]
    language = p.get("language") or p.get("lang")
    if language:
        medium = medium_of(m, genres, language)
        base["language"] = {"code": language, "watched": s.own_language(medium, language) > 0}
    if p.get("country"):
        base["country"] = {"code": p["country"], "watched": s.country_affinity.get(p["country"], 0) > 0}
    if 16 in genres and language == "ja" or idea.recipe == "anime":
        base["anime"] = True
    if p.get("keywords_any"):
        base["keywords"] = list(p["keywords_any"])
        if p.get("keyword_set"):
            base["curated_set"] = True
    if p.get("year_from") or p.get("year_to") or p.get("decade"):
        low = p.get("year_from") or p.get("decade")
        base["era"] = {"from": low, "to": p.get("year_to") or (int(p["decade"]) + 9 if p.get("decade") else None),
                       "watched": bool(low) and s.decade_affinity.get(int(low) // 10 * 10, 0) > 0}
    if p.get("runtime_max"):
        base["runtime_max"] = p["runtime_max"]
    if p.get("mode"):
        base["mode"] = p["mode"]
    if idea.family == "exploration":
        base["exploration"] = True
    if idea.family == "emerging":
        base["emerging"] = True          # a genre prominent in recent viewing (P7.11)
    return base


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def _jitter(*parts: Any) -> float:
    digest = hashlib.sha256("\x1f".join(map(str, parts)).encode()).digest()
    return int.from_bytes(digest[:4], "big") / 2 ** 32


# ------------------------------------------------------------------ idea generation

def _composed(m: MediaType, family: str, relevance: float, novelty: float, reason: str, *, soft: Iterable[str] = (),
              **spec: Any) -> Idea | None:
    params = canonical(spec)
    if not informative("composed", params):
        return None
    params["title"] = _editorial(params, m) or compose_title(params, m)
    if generic_title(params["title"]):
        return None
    return Idea(family, "composed", params, round(relevance, 4), novelty, reason, tuple(soft))


def _editorial(params: Mapping[str, Any], m: MediaType) -> str | None:
    g = [x for x in params.get("genres_all", ()) if x != 16]
    if (params.get("language") == "ja" and 16 in (params.get("genres_all") or ()) and len(g) == 1
            and params.get("mode") in ("balanced", None) and not any(params.get(k) for k in (
                "keywords_any", "year_from", "year_to", "runtime_max", "country", "genres_any"))):
        return EDITORIAL.get((m, "anime", g[0]))
    return None


def _curated(m: MediaType, key: str, relevance: float, novelty: float, extra: Mapping[str, Any] | None = None,
             scope: Mapping[str, Any] | None = None) -> Idea | None:
    cs = CURATED_SETS[key]
    fields = {**(extra or {}), "keywords_any": list(cs["keywords"]), "keyword_set": True, "mode": "balanced"}
    if scope:
        merged = _merge({k: v for k, v in scope.items() if k != "keywords_any"}, fields)
        if merged is None:
            return None
        fields = merged
    params = canonical(fields)
    title = cs["titles"].get(m)
    if not title or not informative("composed", params):
        return None
    if scope:
        nation = vocab.LANGUAGE_ADJ.get(params.get("language", ""), "") if params.get("language") else \
            vocab.COUNTRY_ADJ.get(params.get("country", ""), "") if params.get("country") else ""
        if params.get("language") == "ja" and 16 in (params.get("genres_all") or ()):
            nation = "Anime:"
        title = f"{nation} {title}".strip() if nation else title
    params["title"] = title
    return Idea("microgenre", "composed", params, round(relevance, 4), novelty, f"curated set: {key}",
                tags=tuple(f"curated:{key}" for _ in (0,)))


def _scope_spec(scope: Mapping[str, Any], m: MediaType) -> dict[str, Any] | None:
    """The umbrella as composed fields for this media type; None if the scope excludes the media type."""
    known = vocab.genre_names(m)
    spec: dict[str, Any] = {}
    genres = [int(g) for g in scope.get("genres_any") or () if int(g) in known]
    if scope.get("genres_any") and not genres:
        return None
    if scope.get("anime"):
        spec.update(language="ja", genres_all=[16])
    if genres:
        spec["genres_any" if len(genres) > 1 else "genres_all"] = sorted(set(genres) | set(spec.get("genres_all", ())))
    for name in ("language", "country", "year_from", "year_to"):
        if scope.get(name) and not (name == "language" and scope.get("anime")):
            spec[name] = scope[name]
    if scope.get("keywords"):
        spec["keywords_any"] = [str(k) for k in scope["keywords"]][:3]
    return spec


def _merge(base: Mapping[str, Any], extra: Mapping[str, Any]) -> dict[str, Any] | None:
    """AND-merge a scope with an idea's own fields; None when they contradict."""
    out = dict(extra)
    for name, value in base.items():
        if name in ("genres_all",):
            out["genres_all"] = sorted(set(out.get("genres_all", ())) | set(value))
        elif name == "genres_any":
            mine = set(out.get("genres_all", ())) | set(out.get("genres_any", ()))
            if mine and not mine & set(value):
                return None
            if not mine:
                out["genres_any"] = list(value)
        elif name in ("language", "country"):
            if out.get(name) and out[name] != value:
                return None
            out[name] = value
        elif name == "year_from":
            out[name] = max(value, out.get(name) or value)
        elif name == "year_to":
            out[name] = min(value, out.get(name) or value)
        elif name == "keywords_any":
            if out.get("keywords_any") and not set(out["keywords_any"]) <= set(value):
                return None
            out.setdefault("keywords_any", list(value))
    if out.get("year_from") and out.get("year_to") and out["year_from"] > out["year_to"]:
        return None
    if len(out.get("genres_all", ())) > 3:
        return None
    return out


def ideas(intent: GroupIntent, m: MediaType, taste: Taste, today: date) -> list[Idea]:
    """Every eligible idea for one media type (unscored, deterministic order)."""
    if intent.kind == "trending":
        return _trending(m)
    scope = _scope_spec(intent.scope, m) if intent.scope else {}
    if scope is None:
        return []
    out = _scoped(m, taste, scope, today) if scope else (_taste_ideas(m, taste, intent, today) if not taste.empty
                                                          else _starter_ideas(m, intent))
    avoided = taste.signals.avoided_genres(m)
    keep = []
    for idea in out:
        p = idea.params
        genres = set(p.get("genres_all") or ()) | set(p.get("genres_any") or ()) | (
            {int(p["genre"])} if p.get("genre") else set())
        if genres & avoided or (p.get("language") and p["language"] in taste.signals.avoid_languages):
            continue
        if set(p.get("keywords_any") or ()) & taste.signals.avoid_keywords:
            continue
        keep.append(idea)
    return keep


def _trending(m: MediaType) -> list[Idea]:
    out = [Idea("trending", "trending", {"window": "week"}, 0.6, 0.1, "trending on TMDB this week"),
           Idea("trending", "trending", {"window": "day"}, 0.55, 0.15, "trending on TMDB today"),
           Idea("popular", "popular", {}, 0.5, 0.1, "popular right now"),
           Idea("recent", "new_releases", {"channel": "digital"} if m is MOVIE else {}, 0.45, 0.3, "new releases")]
    if m is MOVIE:
        out += [Idea("recent", "new_releases", {"channel": "theatrical"}, 0.45, 0.3, "new in theaters"),
                Idea("upcoming", "upcoming", {}, 0.4, 0.4, "coming soon")]
    return out


def _taste_ideas(m: MediaType, taste: Taste, intent: GroupIntent, today: date) -> list[Idea]:
    s = taste.signals
    genres = taste.genres(m)
    liked = genres[:4]
    under = [(g, w) for g, w in genres[4:9]]
    languages = taste.languages()[:3]
    decades = taste.decades()[:3]
    keywords = taste.keywords()[:6]
    names = vocab.genre_names(m)
    out: list[Idea] = []
    # Animation in another language and Japanese live action are not evidence of anime.
    anime_interest = s.genre_affinity.get((m, 16), 0) > 0 and s.own_language("anime", "ja") > 0

    # 1. Because You Watched: different eligible seeds, weighted by rating strength and recency.
    seeds = sorted((x for x in s.seeds if x.key.media_type is m and x.key not in s.excluded),
                   key=lambda x: (-x.weight, str(x.key)))[:10]
    top_weight = seeds[0].weight if seeds else 1.0
    for seed in seeds:
        # "Because You Loved" needs genuine positive evidence (a high rating or a favourite); watching is not loving
        loved = seed.reason == "favorite" or (seed.reason == "rated" and s.ratings.get(seed.key, 0.0) >= 0.8)
        from .review_policy import variant
        reason = ("rated" if loved else "watched") if variant() == "legacy" else s.seed_reason(seed)
        params: dict[str, Any] = {"seed": str(seed.key), "seed_title": seed.title, "reason": reason}
        if 16 in s.genres_of(seed.key):
            params["genres_all"] = [16]        # anime seeds recommend animation, not mainstream TV
        out.append(Idea("seed", "more_like", params, 0.72 + 0.25 * seed.weight / top_weight, 0.1,
                        f"related to {seed.title}" if reason in {"related", "favorite"} else f"you {reason} {seed.title}"))
    # 2. Favourite people: one shelf across several of them, and single-person spotlights.
    # P11.9: for anime viewers, series actor shelves are voice casts, which say little about taste ("Starring" a
    # voice actor filled with unrelated harem comedies): they rank below story and genre ideas, never vanish
    # P11.10: also for films (anime films have voice casts too; spotlights on them came back with 0-2 titles)
    series_anime = (S_ANIME := (SERIES, 16)) in s.genre_affinity and s.genre_affinity[S_ANIME] > 0
    voice = curation.on("editorial") and (anime_interest or series_anime)
    for role in ("director", "actor"):
        group = [p for p in taste.people if p.role == role][:4]
        if len(group) >= 2 and not (role == "director" and m is SERIES):
            out.append(Idea("creator", "people", {"role": role, "people": [[p.id, p.name] for p in group],
                                                  "reason": "favorite"}, 0.9 - (0.5 if voice and role == "actor" else 0.0),
                            0.2, f"several {role}s you return to", tags=("voice",) if voice and role == "actor" else ()))
    top_person = taste.people[0].score if taste.people else 1.0
    for person in taste.people[:8]:
        if person.role == "director" and m is SERIES:
            continue
        out.append(Idea("creator", person.role, {"person_id": person.id, "person": person.name},
                        0.65 + 0.3 * person.score / top_person - (0.5 if voice and person.role == "actor" else 0.0),
                        0.2, f"a {person.role} you return to",
                        tags=("voice",) if voice and person.role == "actor" else ()))
    # 3. Liked genres from distinct angles (never the bare genre).
    for rank, (g, w) in enumerate(liked):
        out += [x for x in (
            _composed(m, "gems", 0.7 * w + 0.15, 0.6, f"underrated {names[g].lower()}", mode="gems", genres_all=[g]),
            _composed(m, "acclaimed", 0.55 * w + 0.1, 0.3, f"highly rated {names[g].lower()}", mode="acclaimed",
                      genres_all=[g]),
            _composed(m, "runtime", 0.58 * w + 0.1, 0.45, f"short {names[g].lower()} picks", soft=("runtime_max",),
                      mode="gems", genres_all=[g], runtime_max=119) if m is MOVIE else None,
        ) if x]
        for d, dw in (decades[:2] or [(c, 0.45) for c in CLASSIC_DECADES[rank % 4: rank % 4 + 1]]):
            out += [x for x in (_composed(m, "decade", 0.55 * w + 0.25 * dw, 0.5, f"{names[g].lower()} of the {d}s",
                                          soft=("year_from", "year_to"), mode="balanced", genres_all=[g],
                                          year_from=d, year_to=d + 9),) if x]
        # P7.12: hidden gems of an era you watch ("Underrated Thrillers of the 1990s", "Underrated Anime Films of the
        # 2000s"): two dimensions make a sharper, more coherent shelf than a genre's gems across all time
        for d, dw in decades[:1]:
            out += [x for x in (_composed(m, "gems", 0.62 * w + 0.2 * dw, 0.65, f"lesser-known {names[g].lower()} "
                                          f"of the {d}s", soft=("year_from", "year_to"), mode="gems", genres_all=[g],
                                          year_from=d, year_to=d + 9),) if x]
        for lang, _lw in languages[:2]:
            if g == 16 and lang == "ja":
                continue          # P7.12: that is just "Anime Films", the format; the anime ideas cover it
            lw = _medium_weight(taste, m, g, lang)
            if lw <= 0:
                continue          # P11.7: no evidence for this language in this medium
            out += [x for x in (_composed(m, "international", 0.5 * w + 0.4 * lw, 0.55,
                                          f"{names[g].lower()} in a language you watch", soft=("language",),
                                          mode="gems" if intent.kind == "discover" else "balanced",
                                          genres_all=[g], language=lang),) if x]
    # 3b. Recent releases within an interest: always a second dimension (never just "New Thrillers").
    curated_keywords = [t.keyword for k, t in THEMES.items() if m in t.media_types and k != "artificial_intelligence"]
    for g, w in liked[:3]:
        for (a, b2), _t in GENRE_BLENDS[m].items():
            if g in (a, b2) and {a, b2} <= {x for x, _ in liked}:
                other = b2 if g == a else a
                out += [x for x in (_composed(m, "recent", 0.55 * w + 0.25 * dict(liked)[other], 0.35,
                                              "new releases blending two genres you like", mode="recent",
                                              genres_all=sorted({g, other})),) if x]
        for kw, kw_weight in keywords[:3]:
            if kw in curated_keywords:
                out += [x for x in (_composed(m, "recent", 0.5 * w + 0.3 * kw_weight, 0.35, f"new {kw} stories",
                                              mode="recent", genres_all=[g], keywords_any=[kw]),) if x]
        for lang, _lw in languages[:1]:
            lw = _medium_weight(taste, m, g, lang)
            if lw <= 0:
                continue
            out += [x for x in (_composed(m, "recent", 0.45 * w + 0.35 * lw, 0.45, "new releases in a language you watch",
                                          mode="recent", genres_all=[g], language=lang),) if x]
    # 4. Two liked genres together (hand-titled blends).
    liked_ids = [g for g, _ in liked]
    for (a, b), _title in GENRE_BLENDS[m].items():
        if a in liked_ids and b in liked_ids:
            wa, wb = dict(liked)[a], dict(liked)[b]
            out.append(Idea("blend", "genre_blend", {"genres": f"{a},{b}"}, 0.55 + 0.35 * (wa + wb) / 2, 0.3,
                            "two genres you like, together"))
    # 5. Microgenres: verified curated keywords for liked genres; keywords from history.
    for key, theme in THEMES.items():
        if m not in theme.media_types or key == "artificial_intelligence":
            continue
        matches = [(w, g) for g, w in liked if g in THEME_GENRES.get(key, ())]
        match = max((w for w, _ in matches), default=0.0)
        kw = s.keyword_affinity.get(theme.keyword, 0.0)
        if match or kw > 0:
            tags = tuple(f"genre:{g}" for _, g in sorted(matches, reverse=True)[:1])
            out.append(Idea("microgenre", "theme", {"theme": key}, 0.45 + 0.35 * match + 0.2 * min(1.0, kw * 2),
                            0.45, "a microgenre close to what you like", tags=tags))
    for key, cs in CURATED_SETS.items():
        if m not in cs["titles"]:
            continue
        match = 0.5 if cs["genres"] is None else max((w for g, w in liked if g in cs["genres"]), default=0.0)
        kw = max((s.keyword_affinity.get(k, 0.0) for k in cs["keywords"]), default=0.0)
        if match or kw > 0:
            spec = dict((cs.get("spec") or {}).get(m, {}))
            idea = _curated(m, key, 0.5 + 0.35 * match + 0.15 * min(1.0, kw * 2), 0.55, spec)
            if idea:
                out.append(idea)
    # Raw keywords from history ("kidnapping", "anime") make poor, unverifiable themes (P7.9): they only boost the
    # curated keyword themes and sets above, whose names were written for them.
    # 6. International: languages the user watches beyond their home language, *in live action* (world cinema
    # excludes animation): P11.7, anime viewing alone no longer proposes "Japanese Cinema Worth Discovering".
    live = "film" if m is MOVIE else "series"
    for lang, lw in taste.languages(live)[:3]:
        table = "lang:" + lang
        if table in (vocab_world := _world(m)):
            own = s.own_language(live, lang) > 0
            # Cross-medium (such as Korean TV to films) gets a distinct reason and half the language weight.
            out.append(Idea("international", "world_cinema", {"lang": lang}, 0.45 + (0.4 if own else 0.2) * lw, 0.6,
                            "a language you watch" if own else "exploring a language you watch in another format"))
    # 7. Underrepresented interests: liked but rarely shown genres.
    for g, w in under:
        out += [x for x in (_composed(m, "underrepresented", 0.35 + 0.4 * w, 0.65,
                                      f"{names[g].lower()}, which you like but see less of", mode="acclaimed",
                                      genres_all=[g]),) if x]
    # 7b. Emerging interests (P7.11): a genre prominent in recent viewing but outside the long-term favourites.
    # The name states the evidence (recent viewing), never a claim about the titles.
    for g, share in _emerging(taste, m):
        idea = _composed(m, "emerging", 0.55 + 0.35 * share, 0.5, f"you have been watching more {names[g].lower()}",
                         mode="balanced", genres_all=[g])
        if idea is not None:
            label = EMERGING_NOUNS.get(names[g], names[g])
            out.append(replace(idea, params={**idea.params, "title": f"Because You've Been Watching {label}"}))
    # 8. Exploration: adjacent to liked genres, acclaimed, not already liked.
    liked_set = {g for g, _ in genres}
    for g, w in liked[:3]:
        for adj in ADJACENT[m].get(g, ()):
            if adj in liked_set or adj not in names:
                continue
            out += [x for x in (_composed(m, "exploration", 0.25 + 0.25 * w, 0.9,
                                          f"next to your love of {names[g].lower()}", mode="acclaimed",
                                          genres_all=[adj]),) if x]
            # P7.12: exploring need not mean another "Highly Rated" shelf: the adjacent genre in an era you watch
            for d, _dw in decades[:1]:
                out += [x for x in (_composed(m, "exploration", 0.27 + 0.25 * w, 0.85,
                                              f"next to your love of {names[g].lower()}, from an era you watch",
                                              soft=("year_from", "year_to"), mode="balanced", genres_all=[adj],
                                              year_from=d, year_to=d + 9),) if x]
    # 9. Anime, when the user watches it.
    if anime_interest:
        for mode in get_recipe("anime").MODES[m]:
            out.append(Idea("anime", "anime", {"mode": mode}, 0.7 if mode != "popular" else 0.6, 0.35, "anime you watch"))
        anime_liked = [g for g, _ in genres if g in ANIME_GENRES[m]][:3]
        for g in anime_liked:
            out += [x for x in (_composed(m, "anime", 0.75, 0.45, f"{names[g].lower()} anime", mode="balanced",
                                          genres_all=[16, g], language="ja"),) if x]
        if 9648 in names and 9648 not in anime_liked:
            out += [x for x in (_composed(m, "anime", 0.62, 0.55, "anime mysteries", mode="balanced",
                                          genres_all=[16, 9648], language="ja"),) if x]
    # 9b. P11 story, mood and premise concepts: only while a discovery library is installed and readable.
    session = semantic_session()
    found = _interests(s, session) if session is not None and curation.on("personalization") else []
    if session is not None:
        bases = []
        for c in concepts_for(m):
            match = max((w for g, w in genres if g in c.taste_genres), default=0.0)
            if c.language == "ja" and not anime_interest:
                match = 0.0
            if c.non_english and not languages:
                match *= 0.5
            if found:
                # P11.9: which concept actually runs through what the user watched (interest clusters); the
                # explanation names the watched titles closest to the concept, never a guess
                qv = session._query_vector(c.query)
                fit, which = concept_fit(found, qv)
                if c.language == "ja" and not anime_interest:
                    fit = 0.0
                if fit > 0 and which is not None:
                    names = which.titles(3, near=qv)
                    reason = ("a theme close to your interest in " + _and(names)) if names else \
                        "a story-driven theme close to what you like"
                    out.append(Idea("microgenre", "concept", {"concept": c.key},
                                    0.45 + 0.15 * match + 0.35 * fit, 0.5, reason,
                                    tags=("interest",) if fit >= 0.5 else ()))
                elif match > 0.5:
                    out.append(Idea("microgenre", "concept", {"concept": c.key}, 0.4 + 0.25 * match, 0.5,
                                    "a story-driven theme close to what you like"))
            elif match > 0:
                out.append(Idea("microgenre", "concept", {"concept": c.key}, 0.5 + 0.35 * match, 0.5,
                                "a story-driven theme close to what you like"))
            base = out[-1] if out and out[-1].recipe == "concept" and out[-1].params.get("concept") == c.key else None
            if base is not None:
                bases.append((c, base))
        # P11.10: combinations only for the best-supported concepts (each needs a library supply check)
        if curation.on("editorial"):
            if intent.kind in ("for_you", "discover"):
                out = [i for i in out if i.recipe != "concept"]
                bases, proposals = _supported_concepts(bases, m, taste, session, intent)
                out.extend(base for _c, base in bases)
                out.extend(proposals)
            top_bases = sorted(bases, key=lambda x: -x[1].relevance)[:COMPOSE_TOP]
            from .coherence import prefetch
            prefetch(session, [c.key for c, _b in top_bases], "movie" if m is MOVIE else "tv")
            for c, base in top_bases:
                out += _compositions(c, base, m, taste, session, anime_interest)
        # P11.9: several related titles behind one shelf: "Because You Watched Death Note, Monster and Code
        # Geass" from an interest cluster (the strongest titles of this media type in it)
        for interest in found[:4]:
            picks = []
            for key, title, _w in interest.members:
                if key.media_type is m and key not in s.excluded and title and \
                        all(title.casefold() != t.casefold() for _k, t in picks):
                    picks.append((key, title))
                if len(picks) == 3:
                    break
            if len(picks) >= 2:
                out.append(Idea("seed", "more_like_these",
                                {"seeds": [str(k) for k, _t in picks], "seed_titles": [t for _k, t in picks]},
                                0.7 + 0.25 * min(1.0, interest.weight / max(found[0].weight, 1e-9)), 0.2,
                                "several related titles you watched: " + _and([t for _k, t in picks])))
    # P11.9: with a library, a story concept replaces the keyword theme it covers (stricter tone, same subject)
    if session is not None and curation.on("editorial"):
        from .semantic.concepts import COVERS
        offered = {c.key for c in concepts_for(m)}
        replaced = {theme for theme, concept in COVERS.items() if concept in offered}
        out = [i for i in out if not (i.recipe == "theme" and i.params.get("theme") in replaced)]
    # 10. Personal blend (top picks) as a broad last option.
    out.append(Idea("personal", "top_picks", {}, 0.5, 0.1, "a blend of your top genres and titles"))
    return [_audience(i, m, taste, anime_viewer(taste, m)) for i in out]


EMERGING_SHARE = 0.3         # share of recent viewing (weighted) a genre needs to count as an emerging interest
# "Because You've Been Watching Thrillers", not "... Thriller" (P7.12); mass nouns (Horror, Romance) stay as they are
EMERGING_NOUNS = {"Thriller": "Thrillers", "Western": "Westerns", "Comedy": "Comedies", "Mystery": "Mysteries",
                  "Drama": "Dramas", "Documentary": "Documentaries", "War": "War Stories", "Family": "Family Films",
                  "Music": "Music Films", "History": "Historical Stories"}


def _emerging(taste: Taste, m: MediaType, limit: int = 2) -> list[tuple[int, float]]:
    """Genres at least 30% of recent viewing (two titles or more) that are not long-term top-three genres."""
    s = taste.signals
    recent = [r for r in s.recent if r.key.media_type is m and r.genres]
    if len(recent) < 3:
        return []
    total = sum(max(0.0, r.weight) for r in recent) or 1.0
    ranked = taste.genres(m)
    top = {g for g, _ in ranked[:3]}
    skip = top | {16} | set(vocab.noise_genres(m)) | set(s.avoided_genres(m))
    names = vocab.genre_names(m)
    out = []
    for g in sorted({g for r in recent for g in r.genres}):
        if g in skip or g not in names or sum(1 for r in recent if g in r.genres) < 2:
            continue
        share = sum(max(0.0, r.weight) for r in recent if g in r.genres) / total
        if share >= EMERGING_SHARE:
            out.append((g, round(share, 4)))
    return sorted(out, key=lambda x: (-x[1], x[0]))[:limit]


def _medium_weight(taste: Taste, m: MediaType, genre: int, language: str) -> float:
    """Language weight for a genre shelf in a language: the medium follows the genre (animation) and language."""
    weights = dict(taste.languages(medium_of(m, (genre,), language)))
    return weights.get(language, 0.0)


def anime_viewer(taste: Taste, m: MediaType) -> bool:
    """Animation the user watches is mostly Japanese: liked animation plus a strong Japanese-language share."""
    s = taste.signals
    if s.genre_affinity.get((m, 16), 0.0) <= 0 and s.genre_affinity.get((MOVIE if m is SERIES else SERIES, 16), 0.0) <= 0:
        return False
    top = max((w for w in s.language_affinity.values() if w > 0), default=0.0)
    return top > 0 and s.own_language("anime", "ja") >= 0.5 * top


def _audience(idea: Idea, m: MediaType, taste: Taste, anime: bool) -> Idea:
    """Inferred audience rules on planner ideas (soft: part of the idea's spec, dropped when broadening, never a
    user constraint). Animation ideas of anime viewers stay Japanese; ideas exclude children's and family genres
    (and animation for users who never watch it) unless the user watches them."""
    if anime and idea.recipe == "genre_blend":
        # P7.11: a blend recipe carries no language, so "Animated Adventures" let Western animation in (stage 2);
        # for anime viewers an animation blend becomes the equivalent Japanese anime spec
        pair = sorted(int(x) for x in str(idea.params.get("genres", "")).split(",") if x)
        if 16 in pair:
            blend = _composed(m, idea.family, idea.relevance, idea.novelty, idea.reason, mode="balanced",
                              genres_all=pair, language="ja")
            return blend if blend is not None else idea
    if (idea.recipe == "theme" and idea.params.get("theme") in THEMES) or (
            idea.recipe == "concept" and idea.params.get("concept") in CONCEPTS):
        # P7.12: keyword themes get the same inferred exclusions (a filter in KeywordTheme, never a user constraint)
        theme = THEMES[idea.params["theme"]] if idea.recipe == "theme" else CONCEPTS[idea.params["concept"]]
        own = set(theme.genres_movie if m is MOVIE else theme.genres_tv)
        liked = {g for g, _ in taste.genres(m)}
        none = {g for g in ({10751} if m is MOVIE else {10762, 10751}) if g not in liked and g not in own}
        if 16 not in liked and 16 not in own and not anime:
            none.add(16)
        if none and not taste.empty:
            return replace(idea, params={**idea.params, "genres_none": sorted(none)})
        return idea
    if idea.recipe != "composed":
        return idea
    p = dict(idea.params)
    genres = set(p.get("genres_all") or ()) | set(p.get("genres_any") or ())
    liked = {g for g, _ in taste.genres(m)}
    changed = []
    soft_kept = idea.soft
    if anime and 16 in genres and not p.get("language") and not p.get("country"):
        p["language"] = "ja"
        changed.append("language")
    elif (anime and p.get("language") == "ja" and 16 not in genres
          and not taste.signals.own_language(medium_of(m, genres, "ja"), "ja")):
        # P7.11: for anime viewers, Japanese-language TMDB results are anime in practice (stage 3: "Japanese Drama
        # Series" was Monster, Tokyo Ghoul, Fullmetal Alchemist), so the spec and its name say anime; broadening
        # keeps the language, so it never turns into Western animation
        p["genres_all"] = sorted(set(p.get("genres_all") or ()) | {16})
        changed.append("genres_all")
        soft_kept = tuple(x for x in idea.soft if x != "language")
    kids = {10751} if m is MOVIE else {10762, 10751}
    none = {g for g in kids if g not in liked and g not in genres}
    if 16 not in liked and 16 not in genres:
        none.add(16)
    if none - set(p.get("genres_none") or ()):
        p["genres_none"] = sorted(set(p.get("genres_none") or ()) | none)
        changed.append("genres_none")
    if not changed:
        return idea
    literal = idea.params.get("title") in (None, compose_title(canonical(
        {k: v for k, v in idea.params.items() if k != "title"}), m), _editorial(idea.params, m))
    p = canonical({k: v for k, v in p.items() if k != "title"})
    if not informative("composed", p):
        return idea
    # a curated name (keyword sets) stays; a literal title is recomputed for the new spec
    p["title"] = (_editorial(p, m) or compose_title(p, m)) if literal else idea.params["title"]
    soft = tuple(dict.fromkeys([*soft_kept, *(c for c in changed if c == "genres_none")]))
    return replace(idea, params=p, soft=soft)


def _world(m: MediaType) -> Mapping[str, str]:
    from .recipes import WORLD_MOVIE, WORLD_TV
    return WORLD_MOVIE if m is MOVIE else WORLD_TV


def _starter_ideas(m: MediaType, intent: GroupIntent) -> list[Idea]:
    """New users (no tracker history): varied, broadly loved, meaningful themes."""
    out = [Idea("curated", "more_like", {"seed_title": t, "year": y, "reason": "curated"}, 0.5, 0.2,
                "a widely loved starting point") for t, y in CURATED_SEEDS[m]]
    out += [Idea("microgenre", "theme", {"theme": k}, 0.5, 0.45, "a popular microgenre")
            for k, t in THEMES.items() if m in t.media_types and k != "artificial_intelligence"]
    out += [Idea("blend", "genre_blend", {"genres": f"{a},{b}"}, 0.5, 0.3, "a well-loved genre blend")
            for a, b in GENRE_BLENDS[m]]
    out += [Idea("international", "world_cinema", {"lang": k.split(":")[1]} if k.startswith("lang:") else
                 {"country": k.split(":")[1]}, 0.42, 0.6, "international highlights") for k in _world(m)]
    out += [Idea("gems", "hidden_gems", {"genre": g} if g else {}, 0.45, 0.6, "under-the-radar quality")
            for g in ((None, 878, 53, 35, 18, 27) if m is MOVIE else (None, 10765, 80, 18, 35))]
    out += [Idea("decade", "top_rated_decade", {"decade": d}, 0.45, 0.5, "the best of a decade")
            for d in (CLASSIC_DECADES if m is MOVIE else (1990, 2000, 2010))]
    out += [Idea("acclaimed", "genre_essentials", {"genre": g}, 0.48, 0.2, "essential titles of a genre")
            for g in ((878, 53, 35, 18, 80, 16) if m is MOVIE else (10765, 80, 18, 35, 9648))]
    if m is MOVIE:
        out += [Idea("creator", "studio", {"company": c.name}, 0.4, 0.5, "a celebrated studio") for c in STUDIOS[:5]]
    if m is SERIES:
        out += [Idea("anime", "anime", {"mode": "acclaimed"}, 0.42, 0.5, "acclaimed anime")]
    if semantic_session() is not None:      # P11: story-driven concepts, only with a discovery library
        out += [Idea("microgenre", "concept", {"concept": c.key}, 0.5, 0.5, "a story-driven theme")
                for c in concepts_for(m) if c.language != "ja"]
    if intent.kind == "discover":
        out = [i for i in out if i.family != "curated"]
    return out


def _scoped(m: MediaType, taste: Taste, scope: Mapping[str, Any], today: date) -> list[Idea]:
    """Themed groups: distinct angles inside the umbrella (genre, keyword, era, mode)."""
    names = vocab.genre_names(m)
    liked = dict(taste.genres(m))
    anime = scope.get("language") == "ja" and 16 in (scope.get("genres_all") or ())
    pool = ANIME_GENRES[m] if anime else ((80, 53, 27, 18, 9648, 35, 10749, 878, 14, 28, 36) if m is MOVIE else
                                           (80, 9648, 18, 35, 10765, 10759, 10768))
    scope_genres = set(scope.get("genres_all") or ()) | set(scope.get("genres_any") or ())
    out: list[Idea] = []

    def add(family: str, relevance: float, novelty: float, reason: str, soft=(), **fields) -> None:
        merged = _merge(scope, fields)
        if merged is None:
            return
        idea = _composed(m, family, relevance, novelty, reason, soft=soft, **merged)
        if idea is not None:
            out.append(idea)

    for g in pool:
        if g not in names or (scope.get("genres_any") and g not in scope_genres):
            continue
        rel = 0.45 + 0.45 * liked.get(g, 0.0)
        add("genre", rel, 0.3, f"{names[g].lower()} within the theme", mode="balanced", genres_all=[g])
        add("gems", rel - 0.05, 0.6, f"lesser-known {names[g].lower()}", mode="gems", genres_all=[g])
        add("acclaimed", rel - 0.03, 0.35, f"highest-rated {names[g].lower()}", mode="acclaimed", genres_all=[g])
    for (a, b), _t in GENRE_BLENDS[m].items():
        if (not scope.get("genres_any") or {a, b} & scope_genres) and a in names and b in names:
            add("blend", 0.5 + 0.2 * (liked.get(a, 0) + liked.get(b, 0)), 0.4, "a blend within the theme",
                mode="balanced", genres_all=[a, b])
    for key, theme in THEMES.items():
        if m in theme.media_types and key != "artificial_intelligence":
            add("microgenre", 0.5 + 0.3 * max((liked.get(g, 0) for g in THEME_GENRES.get(key, ())), default=0), 0.5,
                f"{theme.keyword} within the theme", mode="balanced", keywords_any=[theme.keyword])
    for key, cs in CURATED_SETS.items():
        if m in cs["titles"] and (cs["genres"] is None or not scope_genres or cs["genres"] & scope_genres):
            idea = _curated(m, key, 0.48, 0.55, dict((cs.get("spec") or {}).get(m, {})), scope)
            if idea is not None:
                out.append(idea)
    for d in (1980, 1990, 2000, 2010):
        if d + 9 < (scope.get("year_from") or 0) or d > (scope.get("year_to") or today.year):
            continue
        add("decade", 0.45, 0.5, f"the {d}s within the theme", mode="acclaimed", year_from=d, year_to=min(d + 9, today.year))
    for mode, family in (("gems", "gems"), ("acclaimed", "acclaimed"), ("recent", "recent")):
        add(family, 0.42, 0.45 if mode == "gems" else 0.3, f"{mode} within the theme", mode=mode)
    if m is MOVIE:
        add("runtime", 0.4, 0.45, "shorter picks within the theme", soft=("runtime_max",), mode="gems", runtime_max=119)
    return out


# ------------------------------------------------------------------ page planning

def plan_group(intent: GroupIntent, shelves: Sequence[ShelfRequest], taste: Taste, *, seed: str, group: str,
               generation: int, today: date, explicit: Sequence[tuple[str, Mapping[str, Any] | None, MediaType]] = (),
               history: Mapping[str, Sequence[RowResult]] | None = None, elsewhere: Sequence[RowResult] = (),
               group_history: Sequence[RowResult] = (), limit: int = MAX_ALTERNATIVES,
               infeasible: frozenset[str] = frozenset(),
               long_history: Sequence[RowResult] = (),
               choice_models: Mapping[str, ChoiceModel] | None = None) -> dict[str, ShelfPlan]:
    """Ideas per automatic shelf for one group generation.

    ``explicit``: (recipe, params or None, media type) of shelves the owner configured; they count toward the
    page (params None: the shelf rotates within that recipe, so only its family is known).
    ``history``: each automatic shelf's previous rows (newest first). ``group_history``: every earlier row of
    the group (themes recently shown anywhere in the group are not repeated). ``elsewhere``: rows live in
    other groups now. ``infeasible``: variant keys (``model.variant_key``) that recently came back with too
    few titles here (feasibility memory: they are tried last, so later rotations stop re-asking TMDB).
    """
    # variant_key sorts fields. A vote relaxation can precede the title and years, so truncation
    # discarded the very part needed to recognise that failed proposal next time.
    infeasible = frozenset(re.sub(r"([?&])relax=\d+(&|$)", lambda match: match[1] if match[2] else "", k)
                           for k in infeasible)
    history = history or {}
    scopes: dict[MediaType, dict[str, Any]] = {}

    def within(recipe_id: str, params: Mapping[str, Any], m: MediaType) -> Mapping[str, Any]:
        """Params as they read inside a themed group (P7.11): the umbrella every shelf shares (the language,
        country or genre of the scope) is dropped, so "Korean Dramas" is a genre angle there and "Highly Rated
        Korean Thrillers" a rating angle, instead of both reading as "international"."""
        if not intent.scope or recipe_id != "composed":
            return params
        if m not in scopes:
            scopes[m] = _scope_spec(intent.scope, m) or {}
        spec, p = scopes[m], dict(params)
        for name in ("language", "country"):
            if spec.get(name) and p.get(name) == spec[name]:
                p.pop(name)
        if spec.get("genres_all"):
            p["genres_all"] = [g for g in p.get("genres_all") or () if g not in spec["genres_all"]]
        return p

    def shape_of(recipe_id: str, params: Mapping[str, Any], m: MediaType) -> str:
        return family_of(recipe_id, within(recipe_id, params, m))

    def angle_of(recipe_id: str, params: Mapping[str, Any], m: MediaType, family: str | None = None) -> str:
        return strategy_angle(recipe_id, within(recipe_id, params, m), family)
    w_rel, w_nov, w_jit = WEIGHTS[intent.kind]
    strategy_preferences = intent.strategy_preferences if intent.kind == "for_you" else {}
    preferred_seeds = set()
    if intent.kind == "for_you" and intent.prefer_watched_seed and strategy_preferences.get("watched") != "less":
        signals = taste.signals
        watched = (signals.watched | (signals.completed or frozenset())) - signals.excluded
        preferred_seeds = {str(seed.key) for seed in signals.seeds if seed.key not in signals.excluded
                           and (seed.key in watched or seed.reason in {"watched", "favorite"}
                                or signals.ratings.get(seed.key, 0) >= 0.8)}
    # Page rules compare *shapes* (how a shelf reads: family_of), so three "Acclaimed X" shelves count as
    # three of a kind however they were derived (exploration, underrepresented, acclaimed).
    # (shape, facets, media type, identity, angle, subject, identity subject)
    chosen: list[tuple[str, frozenset[str], MediaType, str, str, frozenset[str], frozenset[str]]] = []
    leads: list[str] = []          # opening word of every shelf title on the page so far
    for recipe_id, params, m in explicit:
        if params is not None:
            leads.append(_lead(preview_title(recipe_id, params, m)))
        family = shape_of(recipe_id, params or {}, m)
        facets = frozenset({f"family:{family}"})
        if params is not None:
            try:
                facets |= get_recipe(recipe_id).facets(params, m)
            except (KeyError, TypeError, ValueError):
                pass
        chosen.append((family, facets, m, theme_identity(recipe_id, params or {"any": True}, m),
                       angle_of(recipe_id, params or {}, m), subject(recipe_id, params or {}),
                       identity_subject(recipe_id, params or {}),
                       twin_key(recipe_id, params) if params is not None else None))
    live = [(family_of(r.recipe_id, r.params), get_recipe(r.recipe_id).facets(r.params, r.media_type)
             | {f"family:{family_of(r.recipe_id, r.params)}"}, theme_identity(r.recipe_id, r.params, r.media_type), r.title,
             subject(r.recipe_id, r.params), strategy_angle(r.recipe_id, r.params), identity_subject(r.recipe_id, r.params),
             twin_key(r.recipe_id, r.params))
            for r in elsewhere]
    umbrellas: dict[MediaType, frozenset[str]] = {}
    identity_umbrellas: dict[MediaType, frozenset[str]] = {}   # a themed group's own scope is shared by design, not repetition
    live_ids = {x[2] for x in live}
    # P7.9: people already featured anywhere on the homepage (configured shelves included) are not featured again
    featured = set().union(*(_people(r.recipe_id, r.params) for r in elsewhere)) if elsewhere else set()
    for recipe_id, params, _m in explicit:
        featured |= _people(recipe_id, params or {})
    taken_titles = {r.title.casefold() for r in elsewhere}
    recent_group = {theme_identity(r.recipe_id, r.params, r.media_type) for r in group_history}
    generations = sorted({r.generation for r in group_history}, reverse=True)
    # the last two rotations: the previous one counts fully, the one before it at 60%
    recent_twins = [(twin_key(r.recipe_id, r.params), 1.0 if r.generation == generations[0] else 0.6)
                    for r in group_history if r.generation in generations[:2]]
    place = lambda about: {x for x in about if x.startswith(("lang:", "country:"))}  # noqa: E731
    # P11.10: the exact idea (media aside) any group showed at the previous rotation is stale, like its own repeats
    last_ids = {theme_identity(r.recipe_id, r.params, r.media_type) for r in group_history
                if generations and r.generation == generations[0]}

    def _just_shown(idea: Idea) -> bool:
        return any(idea.identity(mt) in last_ids for mt in (MOVIE, SERIES))

    last_page_ideas = {(r.recipe_id, json.dumps({k: v for k, v in r.params.items()
                                                  if k not in ("relax", "title", "discovery", "genres_none")},
                                                 sort_keys=True, default=str))
                       for r in group_history if generations and r.generation == generations[0]}
    recent_places = set().union(*(place(subject(r.recipe_id, r.params)) for r in group_history
                                  if generations and r.generation == generations[0])) if generations else set()
    # P11.9: a related story concept (same family) right after another reads as the same shelf again
    recent_families = {x for r in group_history if generations and r.generation == generations[0]
                       for x in subject(r.recipe_id, r.params) if x.startswith("kw:cfam:")}
    editorial = curation.on("editorial")
    # Each group has its own generation counter. A faster peer must not erase the last rotation
    # of a slower group. Compare actual themes, including keyword and composed variants.
    track = editorial and not intent.scope and intent.kind in ("for_you", "discover")
    latest = {}
    for row in group_history:
        latest[row.group] = max(latest.get(row.group, row.generation), row.generation)
    previous = [r for r in group_history if r.generation == latest[r.group]]
    last_premises = {concept_evidence.premise(r.recipe_id, r.params) for r in previous} - {None}
    last_headings = {r.title.strip().casefold() for r in previous}
    last_facets = {r.params["facet"] for r in previous if r.recipe_id == "concept" and r.params.get("facet")}
    live_premises = {concept_evidence.premise(r.recipe_id, r.params) for r in elsewhere} - {None}
    live_premises.update(key for recipe, params, _ in explicit
                         if (key := concept_evidence.premise(recipe, params or {})))
    newest_generation = max((r.generation for r in long_history), default=None)
    recent_spotlights = sum(1 for r in long_history if newest_generation is not None
                            and r.generation > newest_generation - 3 and r.recipe_id in ("actor", "people")
                            and (r.recipe_id == "actor" or (r.params or {}).get("role") == "actor"))
    anime_chosen = [sum(1 for recipe_id, params, _m in explicit if params is not None
                        and _anime_format(Idea("", recipe_id, params, 0.0, 0.0, "")))]
    # P11.10 long memory: when each idea (media aside) was last on the page, within LONG_HISTORY rotations
    last_seen: dict[str, int] = {}
    newest = max((r.generation for r in long_history), default=None)
    for r in long_history:
        k = _idea_key(r.recipe_id, r.params)
        last_seen[k] = max(last_seen.get(k, -10**9), r.generation)
    pools: dict[MediaType, list[Idea]] = {}
    plans: dict[str, ShelfPlan] = {}
    for shelf in shelves:
        preferences = choices() if choice_models is None else choice_models.get(shelf.key)
        m = shelf.media_type
        if m not in pools:
            pools[m] = ideas(intent, m, interest_taste(taste, intent.interests, m), today)
            umbrellas[m] = subject("composed", _scope_spec(intent.scope, m) or {}) if intent.scope else frozenset()
            identity_umbrellas[m] = (identity_subject("composed", _scope_spec(intent.scope, m) or {})
                                     if intent.scope else frozenset())
        umbrella, identity_umbrella = umbrellas[m], identity_umbrellas[m]
        own = list(history.get(shelf.key, ()))
        own_ids = {theme_identity(r.recipe_id, r.params, r.media_type) for r in own}
        candidates = pools[m] if shelf.pool is None else _pool_ideas(shelf.pool, m, taste, today)
        last_family = shape_of(own[0].recipe_id, own[0].params, m) if own else None
        used_ids = {c[3] for c in chosen}
        scored: list[tuple[float, int, Idea]] = []
        stale: list[tuple[float, int, Idea]] = []
        # one Because-You-Watched shelf per *homepage*: other groups and standalone shelves count too
        seeds_on_page = sum(1 for c in chosen if c[0] in ("seed", "curated")) + sum(1 for x in live if x[0] == "seed")
        mix = shelf.mix
        auto = track and shelf.pool is None
        for index, idea in enumerate(candidates):
            identity = idea.identity(m)
            title = str(idea.params.get("title") or preview_title(idea.recipe, idea.params, m) or "")
            if identity in used_ids or identity in live_ids:
                continue
            if mix is not None and not mix.include_anime and (_anime_format(idea) or
                                                              _anime_theme(idea.recipe, idea.params)):
                continue      # P13: anime themes are never proposed for a shelf that excludes anime
            if _people(idea.recipe, idea.params) & featured:
                continue
            if title and title.casefold() in taken_titles:
                continue
            recent = identity in own_ids or identity in recent_group or (curation.on("editorial") and (
                idea.recipe, json.dumps({k: v for k, v in idea.params.items()
                                         if k not in ("relax", "title", "discovery", "genres_none")},
                                        sort_keys=True, default=str)) in last_page_ideas)
            if auto:
                premise = concept_evidence.premise(idea.recipe, idea.params)
                if (premise in last_premises or premise in live_premises or
                        idea.params.get("facet") in last_facets or
                        (len(title.split()) > 1 and title.strip().casefold() in last_headings)):
                    recent = True
            facets = idea.facets(m)
            score = w_rel * idea.relevance + w_nov * idea.novelty + w_jit * _jitter(seed, group, generation, shelf.key,
                                                                                      identity)
            shape = shape_of(idea.recipe, idea.params, m)
            same = sum(1 for c in chosen if c[0] == shape)
            score -= FAMILY_PENALTY * (same + 2 * max(0, same - 1))
            score -= LIVE_FAMILY_PENALTY * sum(1 for x in live if x[0] == shape)
            # P11.9 (editorial): similarity does not depend on the media type
            if any(_jaccard(facets, c[1]) >= 0.5 for c in chosen if editorial or c[2] is m) or \
                    any(_jaccard(facets, x[1]) >= 0.5 for x in live):
                score -= SIMILAR_PENALTY
            if editorial:
                twin = twin_key(idea.recipe, idea.params)
                score -= TWIN_PENALTY * sum(1 for c in chosen if twins(twin, c[7]))
                score -= LIVE_TWIN_PENALTY * sum(1 for x in live if twins(twin, x[7]))
                score -= RECENT_TWIN_PENALTY * sum(w for t, w in recent_twins if twins(twin, t))
                # P11.9: one language or country focus per page and rotation ("Korean ..." every hour reads as a
                # Korean homepage); explicit and themed shelves are not affected (umbrella removed)
                mine_places = place(subject(idea.recipe, idea.params) - umbrella)
                if mine_places:
                    repeats = sum(1 for c in chosen if mine_places & place(c[5])) +                         sum(1 for x in live if mine_places & place(x[4]))
                    score -= PLACE_REPEAT_PENALTY * repeats
                    if mine_places & recent_places:          # P11.10: shown anywhere on the page last rotation
                        score -= RECENT_PLACE_PENALTY
                if {x for x in subject(idea.recipe, idea.params) if x.startswith("kw:cfam:")} & recent_families:
                    score -= RECENT_TWIN_PENALTY
                score -= PLAIN_PENALTY * plainness(idea.recipe, idea.params)
                if idea.recipe == "concept":
                    score += CONCEPT_BONUS
                    if auto and intent.kind == "for_you" and "interest" not in idea.tags:
                        # A premise suggested by a single genre is a plausible discovery. It has
                        # weaker personal support than a cluster or a shared factual subject.
                        score -= CONCEPT_BONUS
                seen = last_seen.get(_idea_key(idea.recipe, idea.params))
                if seen is not None and newest is not None:
                    age = newest - seen + 1            # 1 = the latest rotation in the long history
                    score -= LONG_MEMORY_PENALTY * max(0.0, 1.0 - (age - 1) / LONG_HISTORY)
                if _anime_format(idea):
                    # P11.10 group breadth: anime is a format, but three anime shelves in one group narrow it
                    score -= (ANIME_SHARE_DISCOVER if intent.kind == "discover" else ANIME_SHARE) * anime_chosen[0]
            if shape == last_family:
                score -= LAST_FAMILY_PENALTY
            if variant_key(idea.recipe, idea.params) in infeasible:
                score -= INFEASIBLE_PENALTY
            lead = _lead(preview_title(idea.recipe, idea.params, m))
            if lead:
                score -= LEAD_PENALTY * leads.count(lead)
            # P7.11: the same angle through a different shape, and the same subject through any angle
            angle = angle_of(idea.recipe, idea.params, m, idea.family)
            if angle not in ("watched", "personal"):       # seeds have their own page limit
                score -= ANGLE_PENALTY * sum(1 for c in chosen if c[4] == angle and c[0] != shape)
            about = subject(idea.recipe, idea.params) - umbrella
            if about:
                score -= SUBJECT_PENALTY * sum(len(about & c[5]) / len(about) for c in chosen)
                score -= LIVE_SUBJECT_PENALTY * sum(len(about & x[4]) / len(about) for x in live)
            mine = (about, identity_subject(idea.recipe, idea.params) - identity_umbrella)
            score -= IDENTICAL_SUBJECT_PENALTY * sum(1 for c in chosen if same_subject(mine, (c[5], c[6] - identity_umbrella)))
            score -= LIVE_IDENTICAL_SUBJECT_PENALTY * sum(1 for x in live if same_subject(mine, (x[4], x[6])))
            if angle not in ("watched", "personal"):
                score -= LIVE_ANGLE_PENALTY * sum(1 for x in live if x[5] == angle)
            if angle == "rating":        # one rating-led shelf per homepage: in this group or any other
                score -= RATING_PAGE_PENALTY * (sum(1 for x in live if x[5] == "rating")
                                                + sum(1 for c in chosen if c[4] == "rating"))
            if generic(idea.recipe, idea.params, m):
                score -= GENERIC_PENALTY
            if idea.family in ("seed", "curated") and seeds_on_page >= intent.seed_limit:
                score -= 2.0       # only when nothing else is left
            elif shelf.pool is None and idea.family == "seed" and idea.params.get("seed") in preferred_seeds:
                score += WATCHED_SEED_BOOST
            elif shelf.pool is None and idea.recipe == "more_like_these" and                     sum(1 for x in idea.params.get("seeds") or () if x in preferred_seeds) >= 2:
                score += WATCHED_SEED_BOOST      # P11.9: several watched seeds earn the same editorial emphasis
            if intent.kind == "discover" and (idea.family in ("seed", "personal") or
                                              (editorial and idea.family == "creator")):
                score -= 0.15        # P11.9: favourite people are For You material, like seeds
            if strategy_preferences and shelf.pool is None:
                preference = strategy_preference(idea)
                # P11.10: "more creators" means filmmakers and actors whose work defines a taste; a voice cast is
                # weak evidence of that, so the preference does not lift voice-cast spotlights
                if preference is not None and not (editorial and "voice" in idea.tags):
                    score += STRATEGY_BIAS[strategy_preferences.get(preference, "balanced")]
            if editorial and "voice" in idea.tags:
                score -= VOICE_RECENT_PENALTY * recent_spotlights     # one voice-cast spotlight every few rotations
            if intent.interests and shelf.pool is None and _idea_genres(idea) & set(intent.interests):
                score += INTEREST_BOOST
            if shelf.discovery is not None:
                score += DISCOVERY_WEIGHT * (shelf.discovery - 0.5) * (idea.novelty - 0.5)
            if (preferences and shelf.pool is None and not intent.scope
                    and intent.kind in ("for_you", "discover") and not intent.interests):
                score += preferences.idea(idea, _idea_genres(idea))
            if mix is not None and mix.balance in MIX_BASE_PENALTY and shelf.pool is None:
                foreign = {x for x in place(subject(idea.recipe, idea.params) - umbrella) if _non_western_place(x)}
                if foreign or _anime_format(idea):
                    on_page = (anime_chosen[0] + sum(1 for c in chosen if any(_non_western_place(x) for x in place(c[5])))
                               + sum(1 for x in live if any(_non_western_place(y) for y in place(x[4]))))
                    score -= MIX_BASE_PENALTY[mix.balance] + MIX_REPEAT_PENALTY[mix.balance] * on_page
            (stale if recent else scored).append((round(score, 6), index, idea))
            if DEBUG_SCORES is not None:     # diagnostics only (research), never in production paths
                DEBUG_SCORES.append((group, generation, shelf.key, idea.recipe, dict(idea.params), round(score, 3), recent))
        scored.sort(key=lambda x: (-x[0], x[1]))
        if auto:
            # Preserve the ordinary version as a backup, but spend the bounded retries on
            # distinct ideas before another wording or narrower view of the same premise.
            first, variants, seen = [], [], set()
            for entry in scored:
                proposal = entry[2]
                key = concept_evidence.premise(proposal.recipe, proposal.params)
                if key and key in seen:
                    variants.append(entry)
                else:
                    first.append(entry)
                    seen.add(key)
            scored = first + variants
        picked: list[tuple[float, Idea]] = []
        for score, _i, idea in scored:
            if len(picked) >= limit:
                break
            if picked and idea.family == "seed" and sum(1 for _, p in picked if p.family == "seed") >= 2:
                continue      # alternatives stay varied
            picked.append((score, idea))
        if picked:
            primary = picked[0][1]
            if key := concept_evidence.premise(primary.recipe, primary.params):
                live_premises.add(key)
            entries: list[tuple[Idea, float, str]] = [(primary, picked[0][0], "primary")]
            broadened = _broaden(primary, m)
            if broadened is not None:
                entries.append((broadened, picked[0][0] - 0.01, "broadened"))
            entries += [(p, s, "alternative") for s, p in picked[1:]]
            taken = {e[0].identity(m) for e in entries}
            # safety: the broadest meaningful ideas left (a sparse niche must not empty the shelf)
            rest = [(s, i, idea) for s, i, idea in scored if idea.identity(m) not in taken and idea.family != "seed"]
            rest.sort(key=lambda x: (dimensions(x[2].recipe, x[2].params), -x[0], x[1]))
            entries += [(idea, s, "safety") for s, _i, idea in rest[:SAFETY_IDEAS]]
            # P11.10: when only recent ideas are left, the one shown longest ago comes back first
            stale.sort(key=lambda x: (_just_shown(x[2]), dimensions(x[2].recipe, x[2].params), -x[0], x[1]))
            entries += [(idea, s, "stale") for s, _i, idea in stale[:STALE_IDEAS] if idea.family != "seed"]
            plans[shelf.key] = ShelfPlan(shelf.key, tuple(e[0] for e in entries), tuple(e[1] for e in entries),
                                         tuple(e[2] for e in entries),
                                         tuple(explain(e[0], taste, m, intent) for e in entries))
            chosen.append((shape_of(primary.recipe, primary.params, m), primary.facets(m), m, primary.identity(m),
                           angle_of(primary.recipe, primary.params, m, primary.family),
                           subject(primary.recipe, primary.params) - umbrella,
                           identity_subject(primary.recipe, primary.params),
                           twin_key(primary.recipe, primary.params)))
            leads.append(_lead(preview_title(primary.recipe, primary.params, m)))
            if _anime_format(primary):
                anime_chosen[0] += 1
            featured |= _people(primary.recipe, primary.params)
            name = primary.params.get("title") or preview_title(primary.recipe, primary.params, m)
            if name and len(str(name).split()) > 1:     # a recipe's whole name ("Top Picks"), not a prefix
                taken_titles.add(str(name).casefold())
        else:
            # P11.10: when only recent ideas are left, the one shown longest ago comes back first
            stale.sort(key=lambda x: (_just_shown(x[2]), dimensions(x[2].recipe, x[2].params), -x[0], x[1]))
            entries = [(idea, s, "stale") for s, _i, idea in stale[:STALE_IDEAS]]
            plans[shelf.key] = ShelfPlan(shelf.key, tuple(e[0] for e in entries), tuple(e[1] for e in entries),
                                         tuple(e[2] for e in entries),
                                         tuple(explain(e[0], taste, m, intent) for e in entries))
    return plans


def _idea_genres(idea: Idea) -> set[int]:
    p = idea.params
    out = set(p.get("genres_all") or ()) | set(p.get("genres_any") or ())
    if p.get("genre"):
        out.add(int(p["genre"]))
    if p.get("genres"):
        out |= {int(x) for x in str(p["genres"]).split(",")}
    if idea.recipe == "theme" and p.get("theme") in THEME_GENRES:
        out |= THEME_GENRES[p["theme"]]
    if idea.recipe == "concept" and p.get("concept") in CONCEPTS:
        out |= CONCEPTS[p["concept"]].taste_genres
    if idea.recipe == "anime":
        out.add(16)
    return out


def interest_taste(taste: Taste, interests: Sequence[int], m: MediaType) -> Taste:
    """Without tracker history, stated interests act as a mild genre prior (nothing personal is invented:
    no seeds, people or watched titles)."""
    if not taste.empty or not interests:
        return taste
    names = vocab.genre_names(m)
    prior = {(m, int(g)): 0.8 for g in interests if int(g) in names}
    if not prior:
        return taste
    return replace(taste, signals=replace(taste.signals, genre_affinity=prior, source="interests"))


def _pool_ideas(pool, m: MediaType, taste: Taste, today: date) -> list[Idea]:
    """A shelf's own theme pool as ideas (params None: every variant of that recipe). Avoid lists still apply."""
    out: list[Idea] = []
    liked = dict(taste.genres(m))
    for recipe_id, params in pool:
        recipe = get_recipe(recipe_id)
        variants = [dict(params)] if params is not None else recipe.variants(m, taste.signals, today)
        for p in variants:
            p = dict(p)
            if recipe_id == "composed":
                p = canonical(p)
                p.setdefault("title", compose_title(p, m))
                if not informative("composed", p):
                    continue
            genres = set(p.get("genres_all") or ()) | set(p.get("genres_any") or ()) | (
                {int(p["genre"])} if p.get("genre") else set()) | (
                {int(x) for x in str(p["genres"]).split(",")} if p.get("genres") else set())
            if genres & taste.signals.avoided_genres(m):
                continue
            rel = [liked.get(g, 0.0) for g in genres]
            if p.get("language"):
                language = p["language"]
                weight = dict(taste.languages(medium_of(m, genres, language))).get(language)
                if weight:
                    rel.append(weight)
            relevance = 0.5 if taste.empty or not rel else 0.3 + 0.6 * max(rel)
            out.append(Idea(family_of(recipe_id, p), recipe_id, p, round(relevance, 4), 0.4, "from this shelf's theme pool"))
    return out


def _people(recipe_id: str, params: Mapping[str, Any]) -> set[str]:
    """People a theme features (by TMDB id, or by name when the id is not known yet)."""
    if recipe_id in ("director", "actor"):
        return {str(params.get("person_id") or params.get("person") or "")} - {""}
    if recipe_id == "people":
        return {str(p[0] or p[1]) for p in params.get("people", ()) if p}
    return set()


def _broaden(idea: Idea, m: MediaType) -> Idea | None:
    """The same idea without its soft taste modifiers (only those that came from taste, never scope)."""
    if idea.recipe != "composed" or not idea.soft or idea.params.get("keyword_set"):
        return None      # P7.12: a curated keyword set keeps its name; broadening would rename it literally
    params = {k: v for k, v in idea.params.items() if k not in idea.soft and k != "title"}
    params = canonical(params)
    if not informative("composed", params) or broad_spec(params):
        return None        # a bare genre is not a broadened theme; the next idea is tried instead
    params["title"] = compose_title(params, m)
    if generic_title(params["title"]):
        return None
    return replace(idea, params=params, soft=(), reason=idea.reason + " (broadened: " + ", ".join(idea.soft) + " dropped)")


# ------------------------------------------------------------------ P8b: hybrid AI + deterministic selection

# The AI proposes creative, relevant alternatives per shelf; this shared planner picks among them with the same
# homepage-wide rules the deterministic ideas follow (P7.11/P7.12), plus two the P8 live run showed AI pages need:
# concentration (a third shelf on the same favourite genre, place or era) and staleness (the subject this shelf
# showed in its last rotations). Only AI alternatives are reordered: variety never hands a shelf to an off-taste
# idea, and facets every shelf must share (the group's scope, the shelf's constraints) are never penalised.
AI_RANK_STEP = 0.05            # the AI's own preference between its alternatives (best first)
CONCENTRATION_PENALTY = 0.12   # per favourite genre, place or era already on two or more shelves of the group
STALE_SUBJECT_PENALTY = 0.10   # the same subject as one of this shelf's recent rotations


def focus_keys(recipe_id: str, params: Mapping[str, Any], m: MediaType) -> frozenset[str]:
    """What a page can concentrate on: genre concepts, a place, and decades (windows of 20 years or less)."""
    keys = {k for k in subject(recipe_id, params) if k.startswith(("g:", "lang:", "country:"))}
    low, high = params.get("year_from"), params.get("year_to")
    if recipe_id == "top_rated_decade" and params.get("decade"):
        low, high = int(params["decade"]), int(params["decade"]) + 9
    if low and high and int(high) - int(low) <= 20:
        keys |= {f"era:{d}" for d in range(int(low) // 10 * 10, int(high) + 1, 10)}
    return frozenset(keys)


def mandated_keys(scope: Mapping[str, Any] | None, constraints: Any, m: MediaType) -> frozenset[str]:
    """Focus keys every shelf must share: the group's themed scope and the shelf's own constraints."""
    spec: dict[str, Any] = dict(_scope_spec(scope, m) or {}) if scope else {}
    if constraints is not None:
        for name in ("language", "country", "year_from", "year_to"):
            if getattr(constraints, name, None):
                spec[name] = getattr(constraints, name)
        for name in ("genres_all", "genres_any"):
            if getattr(constraints, name, None):
                spec[name] = sorted(set(spec.get(name, ())) | set(getattr(constraints, name)))
    keys = focus_keys("composed", spec, m) if spec else frozenset()
    if spec.get("year_from") or spec.get("year_to"):     # an era-scoped group: every decade in it is mandated
        low, high = int(spec.get("year_from") or 1900), int(spec.get("year_to") or 2100)
        keys |= {f"era:{d}" for d in range(low // 10 * 10, min(high, 2100) + 1, 10)}
    return frozenset(keys)


def order_planned(candidates: Sequence[tuple[str, Mapping[str, Any], MediaType]],
                  page: Sequence[tuple[str, Mapping[str, Any], MediaType, bool]],
                  previous: Sequence[tuple[str, Mapping[str, Any], MediaType]] = (),
                  mandated: frozenset[str] = frozenset()) -> list[int]:
    """Candidate indices, best first. ``candidates``: one shelf's AI alternatives in the AI's order. ``page``:
    shelves already on the homepage, ``True`` when in the same group. ``previous``: this shelf's recent themes."""
    def penalty(index: int) -> float:
        recipe, params, m = candidates[index]
        return index * AI_RANK_STEP + _page_cost(recipe, params, m, page, previous, mandated)

    return sorted(range(len(candidates)), key=lambda i: (round(penalty(i), 6), i))


# P8 final: the hybrid planner may hand a shelf to a strong deterministic idea, but only when every valid AI
# alternative would repeat the page. "Repeat" is the P7.11/P7.12 vocabulary, nothing new: the same subject as a shelf
# already in the group (identical subject), a third shelf on one unmandated favourite genre, place or era
# (concentration), or this shelf's subject in its recent rotations (staleness). The deterministic idea must be clear of
# all three, on taste (relevance floor, never an exploration or underrepresented idea), not generic, and better by the
# same penalty the AI's alternatives are ranked with, after a premium that keeps a tie with the AI.
DETERMINISTIC_PREMIUM = 0.08      # the AI keeps a shelf unless the deterministic idea is at least this much better
DETERMINISTIC_RELEVANCE = 0.5     # on taste: seeds, creators, liked genres, places and eras (not exploration)
SWAP_FAMILIES = frozenset({"exploration", "underrepresented", "personal"})


def repetition(recipe_id: str, params: Mapping[str, Any], m: MediaType,
               page: Sequence[tuple[str, Mapping[str, Any], MediaType, bool]],
               previous: Sequence[tuple[str, Mapping[str, Any], MediaType]] = (),
               mandated: frozenset[str] = frozenset()) -> list[str]:
    """Why this theme would repeat the page: "duplicate:<shelf subject>", "concentration:<key>" or "stale".
    Empty when the theme adds a distinct reason to browse."""
    group = [(r, p, mm) for r, p, mm, same in page if same]

    def about(r: str, p: Mapping[str, Any]) -> tuple[frozenset[str], frozenset[str]]:
        # a themed group's mandated subject (every shelf of a Korean crime group is Korean crime) is no repetition
        return subject(r, p) - mandated, identity_subject(r, p) - mandated

    mine = about(recipe_id, params)
    out = [f"duplicate:{'+'.join(sorted(subject(r, p))) or r}" for r, p, _ in group if same_subject(mine, about(r, p))]
    focus = Counter(k for r, p, mm in group for k in focus_keys(r, p, mm) - mandated)
    out += [f"concentration:{k}" for k in sorted(focus_keys(recipe_id, params, m) - mandated) if focus[k] >= 2]
    if any(same_subject(mine, about(r, p)) for r, p, _ in previous):
        out.append("stale")
    return out


def _page_cost(recipe_id: str, params: Mapping[str, Any], m: MediaType,
               page: Sequence[tuple[str, Mapping[str, Any], MediaType, bool]],
               previous: Sequence[tuple[str, Mapping[str, Any], MediaType]], mandated: frozenset[str],
               family: str | None = None) -> float:
    """order_planned's penalty for one theme, without the AI rank step."""
    group = [(r, p, mm) for r, p, mm, same in page if same]
    live = [(r, p, mm) for r, p, mm, same in page if not same]
    angle = strategy_angle(recipe_id, params, family)
    cost = ANGLE_PENALTY * sum(strategy_angle(r, p) == angle for r, p, _ in group)
    cost += LIVE_ANGLE_PENALTY * sum(strategy_angle(r, p) == angle for r, p, _ in live)
    if angle == "rating":
        cost += RATING_PAGE_PENALTY * sum(strategy_angle(r, p) == "rating" for r, p, _, _ in page)
    mine = (subject(recipe_id, params), identity_subject(recipe_id, params))
    cost += IDENTICAL_SUBJECT_PENALTY * sum(same_subject(mine, (subject(r, p), identity_subject(r, p))) for r, p, _ in group)
    cost += LIVE_IDENTICAL_SUBJECT_PENALTY * sum(same_subject(mine, (subject(r, p), identity_subject(r, p)))
                                                 for r, p, _ in live)
    if generic(recipe_id, params, m):
        cost += GENERIC_PENALTY
    focus = Counter(k for r, p, mm in group for k in focus_keys(r, p, mm) - mandated)
    cost += CONCENTRATION_PENALTY * sum(focus[k] >= 2 for k in focus_keys(recipe_id, params, m) - mandated)
    if any(same_subject(mine, (subject(r, p), identity_subject(r, p))) for r, p, _ in previous):
        cost += STALE_SUBJECT_PENALTY
    return cost


PERSONAL_FAMILIES = frozenset({"seed", "creator"})


def liked_keys(taste: Taste, m: MediaType) -> frozenset[str]:
    """The user's positive evidence in subject/focus-key form: liked genres (series genres as film concepts), non-home
    languages, countries, decades and keywords."""
    keys = {f"g:{c}" for g, _ in taste.genres(m) for c in TV_CONCEPTS.get(g, (g,))}
    keys |= {f"lang:{lang}" for lang, _ in taste.languages(medium_of(m, ()))}
    keys |= {f"country:{c}" for c, w in taste.signals.country_affinity.items() if w > 0}
    keys |= {f"era:{d}" for d, _ in taste.decades()}
    keys |= {f"kw:{k}" for k, _ in taste.keywords()}
    return frozenset(keys)


def on_taste(idea: Idea, m: MediaType, liked: frozenset[str]) -> bool:
    """A deterministic idea fit to replace an AI theme: personal (a watched seed, a creator the user follows) or about
    something the user likes. A microgenre merely adjacent to a liked genre ("Conspiracy Thrillers" for a drama
    lover) does not qualify."""
    if idea.family in PERSONAL_FAMILIES:
        return True
    about = subject(idea.recipe, idea.params) | focus_keys(idea.recipe, idea.params, m)
    return bool(about & liked)


def diversity_alternative(ai: Sequence[tuple[str, Mapping[str, Any], MediaType]],
                          deterministic: Sequence[Idea], m: MediaType,
                          page: Sequence[tuple[str, Mapping[str, Any], MediaType, bool]],
                          previous: Sequence[tuple[str, Mapping[str, Any], MediaType]] = (),
                          mandated: frozenset[str] = frozenset(),
                          liked: frozenset[str] = frozenset()) -> tuple[int | None, dict[str, Any]]:
    """(index into ``deterministic`` or None, record). ``ai``: the shelf's valid AI alternatives, already ordered by
    order_planned. ``deterministic``: the shared planner's ideas for this shelf, in its order (already filtered for
    the page's seed limit and used variants by the caller). ``liked``: :func:`liked_keys`. A swap needs every AI
    alternative to repeat the page, and an idea that is on taste, distinct and clearly better."""
    if not ai or not deterministic:
        return None, {}
    reasons = [repetition(r, p, mm, page, previous, mandated) for r, p, mm in ai]
    if not all(reasons):
        return None, {}
    best_ai = min(_page_cost(r, p, mm, page, previous, mandated) for r, p, mm in ai)
    best: tuple[float, int] | None = None
    for index, idea in enumerate(deterministic):
        if idea.relevance < DETERMINISTIC_RELEVANCE or idea.family in SWAP_FAMILIES or not on_taste(idea, m, liked):
            continue
        mine = repetition(idea.recipe, idea.params, m, page, previous, mandated)
        # never a duplicate or a stale subject; it may still share one favourite with two shelves when every AI
        # alternative concentrates more (a narrow taste is not forced off-taste)
        fewer = len(mine) < min(len(r) for r in reasons)
        if generic(idea.recipe, idea.params, m) or not fewer or any(not r.startswith("concentration:") for r in mine):
            continue
        cost = _page_cost(idea.recipe, idea.params, m, page, previous, mandated, idea.family) + index * AI_RANK_STEP
        if cost + DETERMINISTIC_PREMIUM <= best_ai and (best is None or cost < best[0]):
            best = (cost, index)
    if best is None:
        return None, {"kept_ai": True, "ai_repeats": reasons[0]}
    idea = deterministic[best[1]]
    return best[1], {"selection": "deterministic-diversity", "ai_repeats": reasons[0],
                     "ai_cost": round(best_ai, 3), "deterministic_cost": round(best[0], 3),
                     "family": idea.family, "reason": idea.reason}


def _interests(signals, session):
    from .interests import interests
    try:
        return interests(signals, session)
    except Exception:  # noqa: BLE001 - interests are an enhancement; a library problem never blocks planning
        return []


def concept_fit(found, query_vector):
    from .interests import concept_fit as fit
    return fit(found, query_vector)


def _and(names) -> str:
    names = list(names)
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


COMPOSE_TOP = 5      # P11.10: concepts considered for combination per media type
MIN_SUPPLY = 20      # P11.10: library titles a combined theme needs (passing the concept's evidence floor)
SURVEY_TOP = 8       # includes the five concepts already searched for language/format combinations


def _supported_concepts(bases, m, taste, session, intent):
    """Check a bounded set of personal ideas against actual local neighbours before asking for title details.

    A second relation to watched works carries more weight in For You. Discover can follow an unfamiliar
    angle of the same interest. The ordinary concept remains available for a thin or unavailable library.
    """
    from .coherence import prefetch
    try:
        anchors = concept_evidence.anchors(taste.signals, session, m) if curation.on("personalization") else ()
    except Exception:  # Missing public evidence must never create a personal connection.
        anchors = ()
    facets = concept_evidence.planning_facets()
    evidence = {key: sum(not work.isdisjoint(f.facts) for work in anchors)
                for key, f in facets.items()}

    def priority(pair):
        concept, base = pair
        repeated = any(evidence[k] >= 2 for k, f in facets.items() if concept.key in f.concepts)
        return base.relevance + (0.12 if repeated else 0)

    shortlist = sorted(bases, key=priority, reverse=True)[:SURVEY_TOP]
    prefetch(session, [c.key for c, _ in shortlist], m.tmdb_path)
    surveyed = {c.key for c, _ in shortlist}
    proposals, revised = {}, []
    for concept, base in bases:
        if concept.key not in surveyed:
            revised.append((concept, base))
            continue
        try:
            supply = concept_evidence.depth(concept_evidence.pool(session, concept.key, m), taste.signals)
        except Exception:  # A partial library can still serve ordinary concepts through existing checks.
            revised.append((concept, base))
            continue
        if supply.get("", 0) < MIN_SUPPLY:
            base = replace(base, relevance=max(0, base.relevance - 0.25))
        revised.append((concept, base))
        for key, facet in facets.items():
            depth = supply.get(key, 0)
            if depth < MIN_SUPPLY:
                continue
            count = evidence[key]
            personal = intent.kind == "for_you"
            bonus = (0.15 if personal else 0.06) if count >= 2 else (0.05 if count else 0)
            # Depth saturates early. A well-documented broad topic must not drown out a personal interest.
            bonus += 0.07 * min(1.0, depth / (2 * MIN_SUPPLY))
            reason = ("a subject shared by several of your titles" if count >= 2 else
                      "a more specific angle on an interest close to yours")
            idea = replace(base, params={"concept": concept.key, "facet": key},
                           tags=("interest",) if count >= 2 else base.tags,
                           relevance=min(1.0, base.relevance + bonus),
                           novelty=0.55 if personal or count >= 2 else 0.70, reason=reason)
            if key not in proposals or idea.relevance > proposals[key].relevance:
                proposals[key] = idea
    return revised, list(proposals.values())


def _compositions(c, base: "Idea", m: MediaType, taste: "Taste", session, anime_interest: bool) -> list["Idea"]:
    """P11.10 compositional themes: the supported concept with ONE attribute the user's evidence supports (a
    language they watch in this medium, the anime format for anime viewers, the modern era for viewers of recent
    titles, or a hidden-gem angle), only when the library holds enough titles for it (MIN_SUPPLY)."""
    from .coherence import concept_supply
    from .semantic.concepts import COMPOSE, LANG_ADJ
    templates = COMPOSE.get(c.key) or {}
    if not templates:
        return []
    medium = "film" if m is MOVIE else "series"
    media = "movie" if m is MOVIE else "tv"
    s = taste.signals
    out: list[Idea] = []
    options: list[tuple[dict, float, float, str]] = []
    if "lang" in templates and not c.language:
        for lang, lw in taste.languages(medium)[:2]:
            if lang != "en" and lang in LANG_ADJ and s.own_language(medium, lang) > 0:
                options.append(({"lang": lang}, 0.05 + 0.1 * lw, 0.55, f"{base.reason}, in a language you watch"))
    if "anime" in templates and anime_interest and not c.language:
        options.append(({"anime": True}, 0.05, 0.5, f"{base.reason}, as anime"))
    decades = taste.decades()
    if "modern" in templates and decades and decades[0][0] >= 2010:
        options.append(({"modern": True}, 0.02, 0.45, f"{base.reason}, from recent years you watch most"))
    if "gems" in templates:
        options.append(({"mode": "gems", "gems": True}, -0.02, 0.75, f"{base.reason}, lesser-known picks"))
    for attr, bonus, novelty, reason in options:
        if concept_supply(session, c.key, media, attr) < MIN_SUPPLY:
            continue
        params = {"concept": c.key, **{k: v for k, v in attr.items() if k != "mode"}}
        if attr.get("mode") == "gems":
            params["gems"] = True
        out.append(Idea("microgenre", "concept", params, min(1.0, base.relevance + bonus), novelty, reason,
                        tags=base.tags))
    return out



def _idea_key(recipe_id: str, params: Mapping[str, Any]) -> str:
    """An idea without its media type and presentation fields (long memory)."""
    base = {k: v for k, v in params.items() if k not in ("relax", "title", "discovery", "genres_none", "v")}
    return f"{recipe_id}:{json.dumps(base, sort_keys=True, default=str)}"


def _anime_format(idea: "Idea") -> bool:
    p = idea.params
    if idea.recipe == "anime":
        return True
    if idea.recipe == "concept":
        c = CONCEPTS.get(p.get("concept", ""))
        return bool(p.get("anime")) or (c is not None and c.language == "ja")
    genres = set(p.get("genres_all") or ()) | ({16} if "16" in str(p.get("genres", "")).split(",") else set())
    return 16 in genres and (p.get("language") == "ja" or idea.recipe == "genre_blend")
