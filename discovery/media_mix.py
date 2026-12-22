"""Media balance and anime inclusion: composition preferences shared by every ranking path (P13).

Two independent controls:

* **Include anime** (on/off) is a hard eligibility rule. Anime means Japanese animation: the TMDB Animation genre
  (16) together with Japanese original language or Japanese origin. Western, Korean and Chinese animation stay
  eligible; Japanese live action is never anime.
* **Media balance** (personalized / balanced / western) is a soft ranking and composition preference. It never
  removes a title. It moves an already ranked title down by a bounded number of positions, so a title is only ever
  replaced by one the engine ranked a few places below it. An exceptional match keeps its place near the top.

Origin uses the most reliable metadata first: production/origin countries (TMDB ``origin_country`` for series,
``production_countries`` once a film's identity is enriched), then the original language only when no country is
known. English-language is not the same as Western: an English-language Indian or Nigerian production counts by its
countries. See discovery/docs/MEDIA_BALANCE.md.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import math
from typing import Any, Callable, Iterable, Mapping, Sequence, TypeVar

BALANCES = ("personalized", "balanced", "western")
DEFAULT_BALANCE = "personalized"

# Europe (incl. the UK and Ireland), the US and Canada, Latin America and the Caribbean, Australia and New Zealand.
WESTERN_COUNTRIES = frozenset("""
US CA GB IE FR DE IT ES PT NL BE LU CH AT LI MC AD SM VA MT CY DK SE NO FI IS GL FO PL CZ SK HU RO BG GR HR SI RS BA
ME MK AL XK EE LV LT UA BY MD RU AU NZ MX GT BZ HN SV NI CR PA CU DO PR JM HT TT BS BB CO VE EC PE BO CL AR UY PY BR
""".split())
# Used only when no origin country is known (some films before enrichment).
WESTERN_LANGUAGES = frozenset("""
en fr de es it pt nl sv da no nb nn fi is pl cs sk hu ro bg el hr sr sl bs et lv lt uk be ru ga cy ca eu gl lb mt sq mk
""".split())
CLUSTER_COUNTRIES = {"korean": frozenset({"KR"}), "japanese": frozenset({"JP"}),
                     "chinese": frozenset({"CN", "HK", "TW", "MO"}), "indian": frozenset({"IN"})}
CLUSTER_LANGUAGES = {"korean": frozenset({"ko"}), "japanese": frozenset({"ja"}),
                     "chinese": frozenset({"zh", "cn"}),
                     "indian": frozenset({"hi", "ta", "te", "ml", "kn", "bn", "mr", "pa", "gu", "or", "as"})}
NON_WESTERN = ("anime", "korean", "japanese", "chinese", "indian", "other")

ANIMATION = 16


def is_anime(genre_ids: Iterable[int] | None, language: str | None, countries: Iterable[str] | None = ()) -> bool:
    """Japanese animation. Animation from elsewhere is not anime, and Japanese live action is not anime."""
    return ANIMATION in set(genre_ids or ()) and (language == "ja" or "JP" in set(countries or ()))


def origin(genre_ids: Iterable[int] | None, language: str | None, countries: Iterable[str] | None = ()) -> str:
    """anime | korean | japanese | chinese | indian | western | other | unknown."""
    countries = {c.upper() for c in countries or () if c}
    language = (language or "").lower()
    if is_anime(genre_ids, language, countries):
        return "anime"
    if countries:
        western = countries & WESTERN_COUNTRIES
        for cluster, places in CLUSTER_COUNTRIES.items():
            # A Western co-production in the cluster's own language still reads as that cluster's media.
            if countries & places and (not western or language in CLUSTER_LANGUAGES[cluster]):
                return cluster
        if western and (not language or language in WESTERN_LANGUAGES or not (countries - WESTERN_COUNTRIES)):
            return "western"
        if western:
            return "other"          # e.g. a European co-production of a film in Persian or Arabic
        return "other"
    for cluster, languages in CLUSTER_LANGUAGES.items():
        if language in languages:
            return cluster
    if language in WESTERN_LANGUAGES:
        return "western"
    return "other" if language else "unknown"


def of_candidate(candidate: Any, countries: Iterable[str] | None = None) -> str:
    return origin(getattr(candidate, "genre_ids", ()), getattr(candidate, "original_language", ""),
                  countries if countries else getattr(candidate, "countries", ()))


def candidate_is_anime(candidate: Any, countries: Iterable[str] | None = None) -> bool:
    return is_anime(getattr(candidate, "genre_ids", ()), getattr(candidate, "original_language", ""),
                    countries if countries else getattr(candidate, "countries", ()))


@dataclass(frozen=True, slots=True)
class Rules:
    cluster_share: float        # titles of one non-Western origin before the next one moves down
    total_share: float          # all non-Western titles before the next one moves down (1.0 = no limit)
    base_push: int              # positions every non-Western title moves down (Western-leaning)
    excess_push: int            # positions per title above the allowance


RULES = {
    "balanced": Rules(cluster_share=0.34, total_share=1.0, base_push=0, excess_push=6),
    "western": Rules(cluster_share=0.25, total_share=0.45, base_push=3, excess_push=12),
}


@dataclass(frozen=True, slots=True)
class MediaMix:
    balance: str = DEFAULT_BALANCE
    include_anime: bool = True

    def __post_init__(self) -> None:
        if self.balance not in BALANCES:
            raise ValueError(f"media balance must be one of {BALANCES}")

    @property
    def default(self) -> bool:
        return self.balance == DEFAULT_BALANCE and self.include_anime

    def to_json(self) -> dict[str, Any]:
        return {"balance": self.balance, "include_anime": self.include_anime}


DEFAULT = MediaMix()
T = TypeVar("T")


def allowances(rules: Rules, size: int) -> tuple[int, int]:
    size = max(1, size)
    return max(1, math.ceil(rules.cluster_share * size)), max(1, math.ceil(rules.total_share * size))


REACH = 2      # a title can only be promoted from within the first REACH x shelf size positions


def arrange(items: Sequence[T], origin_of: Callable[[T], str], balance: str, size: int,
            limit: int | None = None) -> list[T]:
    """Bounded-displacement re-ranking of an already relevance-ordered sequence.

    Each title's effective position is its original position plus a push: Western-leaning moves every non-Western
    title down ``base_push`` places, and every balance moves a title of an origin that already filled its allowance
    down ``excess_push`` places per title over. The lowest effective position is placed next (ties keep the
    original order). Nothing is removed; with no alternative within reach the original order stands. Titles ranked
    beyond ``REACH`` x ``size`` are never promoted: a broad shelf is not filled with distant, weaker matches.
    """
    rules = RULES.get(balance)
    if rules is None or not items:
        return list(items)
    cluster_cap, total_cap = allowances(rules, size)
    remaining = list(enumerate(items))
    origins = {i: origin_of(item) for i, item in remaining}
    counts: Counter[str] = Counter()
    foreign = 0
    out: list[T] = []
    limit = len(items) if limit is None else min(limit, len(items))
    reach = REACH * max(1, size)
    while remaining and len(out) < limit:
        window = [entry for entry in remaining if entry[0] < reach]
        if not window:
            out.extend(item for _, item in remaining[: limit - len(out)])
            break

        def effective(entry: tuple[int, T]) -> tuple[int, int]:
            i, _ = entry
            kind = origins[i]
            if kind not in NON_WESTERN:
                return i, i
            over = max(0, counts[kind] + 1 - cluster_cap) + max(0, foreign + 1 - total_cap)
            return i + rules.base_push + rules.excess_push * over, i
        best = min(window, key=effective)
        remaining.remove(best)
        kind = origins[best[0]]
        counts[kind] += 1
        foreign += kind in NON_WESTERN
        out.append(best[1])
    return out


def missing_origins(head, shown, by_key):
    """Which nearby, eligible candidates could improve the current origin mix?"""
    origins = {s.candidate.key: of_candidate(s.candidate) for s in head}
    wanted = Counter(origins.values())
    actual = Counter(of_candidate(s.candidate, by_key[s.candidate.key][0].countries or s.candidate.countries)
                     for s in shown)
    return {key for key, origin in origins.items() if key not in by_key and origin != "unknown"
            and wanted[origin] > actual[origin]}


def concentration(origins: Sequence[str]) -> dict[str, Any]:
    """Share of the largest non-Western origin and of all non-Western titles (anime counted separately)."""
    total = len(origins)
    counts = Counter(origins)
    if not total:
        return {"titles": 0, "non_western": 0.0, "anime": 0.0, "top": None, "top_share": 0.0}
    foreign = {k: v for k, v in counts.items() if k in NON_WESTERN}
    top = max(foreign, key=lambda k: (foreign[k], k)) if foreign else None
    return {"titles": total, "non_western": round(sum(foreign.values()) / total, 3),
            "anime": round(counts.get("anime", 0) / total, 3), "top": top,
            "top_share": round(foreign[top] / total, 3) if top else 0.0,
            "origins": dict(sorted(counts.items()))}


# ------------------------------------------------------------------ themes

THEME_PLACE_KEYS = ("language", "lang", "country", "countries", "origin_country", "region")


def theme_places(recipe_id: str, params: Mapping[str, Any]) -> set[str]:
    """Languages and countries a theme names (``lang:ko``, ``country:KR``)."""
    from .ai.composition import places
    found = set(places(recipe_id, params))
    for key in THEME_PLACE_KEYS:
        value = params.get(key)
        values = value if isinstance(value, (list, tuple, set, frozenset)) else [value] if value else []
        for v in values:
            text = str(v)
            found.add(("lang:" if key in ("language", "lang") else "country:") + text)
    return found


def anime_theme(recipe_id: str, params: Mapping[str, Any]) -> bool:
    from .ai.composition import anime_format
    if anime_format(recipe_id, params):
        return True
    concept = str(params.get("concept", ""))
    if recipe_id == "concept" and concept:
        try:
            from .semantic.concepts import CONCEPTS
        except ImportError:  # pragma: no cover - the semantic package is part of the release
            return False
        c = CONCEPTS.get(concept)
        return bool(c is not None and getattr(c, "language", None) == "ja" and ANIMATION in set(getattr(c, "genres", ()) or ()))
    return False


def non_western_place(place: str) -> bool:
    kind, _, value = place.partition(":")
    if kind == "lang":
        return value.lower() not in WESTERN_LANGUAGES
    return value.upper() not in WESTERN_COUNTRIES


def scoped(recipe_id: str, params: Mapping[str, Any], *, languages: Iterable[str] = (), countries: Iterable[str] = (),
           genres: Iterable[int] = ()) -> bool:
    """Media balance does not apply to a shelf whose theme names a place, a language, anime or animation.

    Korean thrillers stay Korean, Japanese cinema stays Japanese and an anime shelf stays anime."""
    if languages or countries or ANIMATION in set(genres):
        return True
    return recipe_id in ("anime", "world_cinema") or bool(theme_places(recipe_id, params)) or anime_theme(recipe_id, params)


def parse(balance: Any, include_anime: Any) -> MediaMix:
    balance = str(balance or DEFAULT_BALANCE)
    if balance not in BALANCES:
        balance = DEFAULT_BALANCE
    return MediaMix(balance, include_anime is not False)
