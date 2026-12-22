"""The ``composed`` recipe: a theme assembled from validated building blocks.

This is how planner-generated (AI or deterministic) themes reach TMDB. Every field of a
composed spec maps onto an existing discover parameter or a locally verified filter, so a
theme can only ask for what the engine can prove:

=================  ===========================================  ==========================
spec field         TMDB discover                                local verification
=================  ===========================================  ==========================
genres_all/any     with_genres (AND / OR)                       list item genre ids
genres_none        without_genres                               list item genre ids
keywords_any       with_keywords (pipe = OR), exact-resolved    server-side only
keywords_none      without_keywords, exact-resolved             server-side only
company            with_companies, exact-resolved               server-side only
language           with_original_language                       list item
languages_none     (none)                                       list item
country            with_origin_country                          identity details
year_from/to       primary_release_date / first_air_date        list item date
mode               vote floors/ceilings, rating floor, sort     list item
runtime_max        with_runtime.lte                             identity details
=================  ===========================================  ==========================

Entity names (keywords, company) are resolved through TMDB search with the same
exact-match rules as every other recipe; an unresolved name makes the theme unavailable
instead of approximating it. Media ids never appear in a spec.

Params are canonical JSON (sorted lists, empty fields omitted) so the same theme always
has the same variant identity, and they carry their validated ``title``.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Mapping

from . import vocab
from .filters import Filters, all_of, any_of, rel, year_end, year_start
from .model import MediaType
from .ranking import RankProfile
from .recipes import GENRE_BLENDS, CatalogRecipe, VariantPlan, _noise
from .tmdb import EntityNeed, discover

MOVIE, SERIES = MediaType.MOVIE, MediaType.SERIES
MODES = ("balanced", "popular", "acclaimed", "gems", "recent")
SPEC_VERSION = 1
LIST_FIELDS = ("genres_all", "genres_any", "genres_none", "keywords_any", "keywords_none", "languages_none")
SCALAR_FIELDS = ("company", "company_country", "language", "country", "year_from", "year_to", "runtime_max")

# (movie, series) vote floors per mode; rating floors per mode
_VOTES_MIN = {"popular": (500, 150), "balanced": (150, 50), "acclaimed": (300, 80), "gems": (50, 25),
              "recent": (20, 10)}
_VOTES_MAX = {"gems": (2500, 800)}
_RATING_MIN = {"popular": (6.3, 6.5), "balanced": (6.6, 6.8), "acclaimed": (7.3, 7.5), "gems": (7.0, 7.3),
               "recent": (6.0, 6.2)}
# P7.11: "Highly Rated" and "Underrated" are rating claims. Niche and relaxed specs lower their vote floors
# (fewer titles exist), but never below the vote count at which a TMDB audience rating means something: stage 2
# showed "Acclaimed" anime series resting on 26 votes.
_CLAIM_VOTES_MIN = {"acclaimed": (150, 100), "gems": (30, 20)}
GEMS_MIN_AGE_DAYS = 365        # P7.12: gems are released at least a year ago
_RATING_CLAIM = re.compile(r"\b(highly[- ]rated|highest[- ]rated|top[- ]rated|best|finest|underrated|hidden|gems?|"
                           r"overlooked|lesser[- ]known|essentials?)\b", re.I)


def claims_rating(title: str | None) -> bool:
    """True when a shelf name makes a rating claim; an untitled spec gets the literal title, which does
    ("Highly Rated ...", "Underrated ..."). A mood title such as "Bleak Danish Crime" claims no rating."""
    return title is None or bool(_RATING_CLAIM.search(str(title)))
_SMALL_WORDS = {"a", "an", "and", "as", "at", "by", "for", "in", "of", "on", "or", "the", "to", "with"}


def canonical(params: Mapping[str, Any]) -> dict[str, Any]:
    """Sorted, de-duplicated, empty-free copy (stable variant identity)."""
    out: dict[str, Any] = {"v": SPEC_VERSION, "mode": params.get("mode") or "balanced"}
    for name in LIST_FIELDS:
        values = params.get(name) or ()
        if values:
            out[name] = sorted({int(v) for v in values} if name.startswith("genres") else {str(v) for v in values})
    for name in SCALAR_FIELDS:
        if params.get(name) not in (None, ""):
            out[name] = params[name]
    if params.get("discovery") is not None:
        out["discovery"] = round(round(float(params["discovery"]) * 20) / 20, 2)
    if params.get("relax"):
        out["relax"] = int(params["relax"])
    if params.get("keyword_set"):
        out["keyword_set"] = True
    if params.get("title"):
        out["title"] = str(params["title"])
    if params.get("concept"):   # P11: story/mood text for semantic retrieval (ignored without a library)
        out["concept"] = " ".join(str(params["concept"]).split())[:200]
    return out


def _niche(p: Mapping[str, Any], today: date) -> bool:
    span = (p.get("year_to") or today.year) - (p.get("year_from") or 1900)
    return bool(p.get("keywords_any") or p.get("company") or p.get("language") not in (None, "en")
                or p.get("country") not in (None, "US") or span <= 5 or len(p.get("genres_all", ())) >= 2)


def theme_filters(p: Mapping[str, Any], m: MediaType, today: date, entity) -> tuple[Filters, list[str]] | None:
    """Compile a canonical spec to Filters. None when an entity is unresolved or genres are invalid."""
    names = vocab.genre_names(m)
    genres = [*p.get("genres_all", ()), *p.get("genres_any", ()), *p.get("genres_none", ())]
    if any(g not in names for g in genres):
        return None
    notes: list[str] = []
    keyword_ids = []
    for name in p.get("keywords_any", ()):
        ref = entity(EntityNeed("keyword", name))
        if ref is None:
            if p.get("keyword_set"):     # curated set (P7.2): members TMDB lacks are skipped, never approximated
                notes.append(f"keyword {name!r} not on TMDB (skipped)")
                continue
            return None
        keyword_ids.append(ref.id)
        notes.append(f"keyword {ref.name!r}={ref.id}")
    if p.get("keywords_any") and not keyword_ids:
        return None
    keywords_none = set()
    for name in p.get("keywords_none", ()):
        ref = entity(EntityNeed("keyword", name))
        if ref is not None:   # an exclusion that does not exist on TMDB excludes nothing
            keywords_none.add(ref.id)
    companies = ()
    if p.get("company"):
        ref = entity(EntityNeed("company", p["company"], country=p.get("company_country")))
        if ref is None:
            return None
        companies = any_of(ref.id)
        notes.append(f"company {ref.name!r}={ref.id}")
    mode = p.get("mode", "balanced")
    index = 0 if m is MOVIE else 1
    divisor = (3 if _niche(p, today) else 1) * (2 if p.get("relax") else 1)
    votes_min = max(5 if m is MOVIE else 3, _VOTES_MIN[mode][index] // divisor)
    if mode in _CLAIM_VOTES_MIN and claims_rating(p.get("title")):
        votes_min = max(votes_min, _CLAIM_VOTES_MIN[mode][index])
    votes_max = _VOTES_MAX[mode][index] if mode in _VOTES_MAX else None
    date_min = year_start(p["year_from"]) if p.get("year_from") else None
    date_max = None
    if p.get("year_to"):
        date_max = year_end(p["year_to"]) if p["year_to"] < today.year else rel(0)
    if mode == "recent" and date_min is None:
        date_min, date_max = rel(-540), rel(0)
    if mode == "gems" and (date_max is None or (p.get("year_to") or 0) >= today.year - 1):
        # P7.12: "Underrated" means a title had time to be discovered: a 2026 show rated on its first few dozen
        # votes is not a hidden gem (stage 3 / P7.12 evaluation)
        date_max = rel(-GEMS_MIN_AGE_DAYS)
    f = _noise(m) & Filters(
        genres=all_of(*p.get("genres_all", ())) + any_of(*p.get("genres_any", ())),
        genres_none=frozenset(p.get("genres_none", ())),
        keywords=any_of(*keyword_ids), keywords_none=frozenset(keywords_none), companies=companies,
        languages=frozenset({p["language"]}) if p.get("language") else frozenset(),
        countries=frozenset({p["country"]}) if p.get("country") else frozenset(),
        languages_none=frozenset(p.get("languages_none", ())),
        rating_min=_RATING_MIN[mode][index], votes_min=votes_min, votes_max=votes_max,
        date_min=date_min, date_max=date_max, runtime_max=p.get("runtime_max"),
    )
    return (f, notes) if f.satisfiable(today) else None


def rank_profile(p: Mapping[str, Any], *, planner_level: float = 0.5) -> RankProfile:
    """Keep the recipe's midpoint weights independent of Standard discovery balance.

    Old specs can still contain discovery. Only an explicitly controlled
    planner passes its own level here. Standard adjusts verified titles once.
    """
    mode = p.get("mode", "balanced")
    quality = {"acclaimed": 0.5, "gems": 0.45, "popular": 0.25, "recent": 0.2}.get(mode, 0.35)
    popularity = 0.0 if mode == "gems" else round(0.35 * (1 - planner_level), 3)
    return RankProfile(
        quality=quality, confidence=0.25 if mode == "acclaimed" else 0.15, popularity=popularity,
        novelty=round(0.05 + 0.25 * planner_level, 3), relevance=0.1, recency=0.2 if mode == "recent" else 0.0,
        # P7.12: gems rank by the viewer's own languages, eras and genres too, or "Underrated" becomes a random
        # mix of whatever is obscure and well rated anywhere (silent-era curios beside Thai and Indian dramas)
        half_life_days=90 if mode == "recent" else 365, affinity=0.25 if mode == "gems" else 0.1, temperature=0.05,
        diversity=0.25,
        genre_cap=1.0 if p.get("genres_all") or p.get("genres_any") else 0.5,
        language_cap=1.0 if p.get("language") else 0.6,
    )


def cached_gems(plan, media, params):
    """Other discovery list keys to read offline. Keep the original plan's filters."""
    from dataclasses import replace
    if params.get("mode") != "gems" or not params.get("genres_all") or plan.required_labels:
        return ()
    # Look up the date-independent, better-known and higher-rated lists
    # too. Their members must still meet the original age and vote ceiling.
    query = replace(plan.filters, date_max=None)
    index = 0 if media is MOVIE else 1
    established = replace(query, votes_min=_VOTES_MIN["balanced"][index])
    acclaimed = replace(query, votes_min=_VOTES_MIN["acclaimed"][index], votes_max=None,
                        rating_min=_RATING_MIN["acclaimed"][index])
    lists = [*_sources(query, media, "gems"), *_sources(established, media, "gems"),
             *_sources(acclaimed, media, "acclaimed")]
    # The under-two-hours collection is a subset of the same movie theme.
    if media is MOVIE and not plan.filters.runtime_max:
        lists.extend(_sources(replace(plan.filters, runtime_max=119), media, "gems"))
    return tuple(dict.fromkeys(lists))


def _sources(f: Filters, m: MediaType, mode: str):
    plan = {"popular": (("popularity", 3, 1.0), ("rating", 1, 0.5)),
            "balanced": (("popularity", 2, 1.0), ("rating", 2, 0.8)),
            "acclaimed": (("rating", 3, 1.0), ("votes", 1, 0.5)),
            "gems": (("rating", 3, 1.0), ("popularity", 1, 0.4)),
            "recent": (("popularity", 3, 1.0),)}[mode]
    return tuple(discover(m, f, sort=sort, pages=pages, weight=weight, label=f"discover/{sort}")
                 for sort, pages, weight in plan)


# ------------------------------------------------------------------ titles

def keyword_label(name: str) -> str:
    words = str(name).replace("(", "").replace(")", "").split()
    return " ".join(w if any(c.isupper() for c in w[1:]) else
                    (w if i and w in _SMALL_WORDS else w[:1].upper() + w[1:]) for i, w in enumerate(words))


# Curated keywords that read naturally as an adjective before the genre ("Korean Revenge Thrillers").
KEYWORD_ADJ = {"revenge": "Revenge", "heist": "Heist", "time travel": "Time-Travel", "dystopia": "Dystopian",
               "cyberpunk": "Cyberpunk", "post-apocalyptic future": "Post-Apocalyptic", "serial killer": "Serial-Killer",
               "coming of age": "Coming-of-Age", "space travel": "Space-Travel", "survival": "Survival",
               "whodunit": "Whodunit", "psychological thriller": "Psychological", "based on true story": "True-Story"}


def _anime(p: Mapping[str, Any]) -> bool:
    return p.get("language") == "ja" and 16 in (p.get("genres_all") or ())


def _genre_core(p: Mapping[str, Any], m: MediaType) -> str:
    g_all, g_any = list(p.get("genres_all", ())), list(p.get("genres_any", ()))
    noun = "Films" if m is MOVIE else "Series"
    if _anime(p):          # Japanese animation is named as anime (P7.1)
        others = [vocab.genre_adj(m, g) for g in g_all if g != 16]
        return " ".join([*others, "Anime", noun])
    if len(g_all) == 1 and not g_any:
        return vocab.genre_phrase(m, g_all[0])
    if len(g_all) >= 2:
        pair = tuple(sorted(g_all[:2]))
        for (a, b), title in GENRE_BLENDS[m].items():
            if tuple(sorted((a, b))) == pair and len(g_all) == 2:
                return title
        return " ".join(vocab.genre_adj(m, g) for g in g_all[:-1]) + " " + vocab.genre_phrase(m, g_all[-1])
    if g_any:
        return " or ".join(vocab.genre_adj(m, g) for g in g_any) + " " + noun
    return noun


def compose_title(p: Mapping[str, Any], m: MediaType) -> str:
    """Deterministic, literal title. Used when no AI title is available or one fails validation."""
    # "Highly Rated", not "Acclaimed": TMDB ratings are audience ratings, not critics or awards (P7.11)
    prefix = {"gems": "Underrated", "acclaimed": "Highly Rated", "popular": "Popular", "recent": "New"}.get(
        p.get("mode", "balanced"), "")
    nation = "" if _anime(p) else (vocab.LANGUAGE_ADJ.get(p["language"], "") if p.get("language") else
                                   vocab.COUNTRY_ADJ.get(p["country"], "") if p.get("country") else "")
    keywords = list(p.get("keywords_any", ()))
    adjective = KEYWORD_ADJ.get(str(keywords[0]).casefold(), "") if len(keywords) == 1 else ""
    title = " ".join(x for x in (prefix, nation, adjective, _genre_core(p, m)) if x)
    low, high = p.get("year_from"), p.get("year_to")
    if low and high and low % 10 == 0 and high == low + 9:
        title += f" of the {low}s"
    elif low and high and low == high:
        title += f" of {low}"
    elif low and high:
        title += f", {low}-{high}"
    elif low:
        title += f" Since {low}"
    elif high:
        title += f" Before {high + 1}"
    if p.get("company"):
        title += f" from {p['company']}"
    if p.get("runtime_max"):
        title += f" Under {p['runtime_max'] + 1} Minutes"
    if len(keywords) == 1 and not adjective:   # several alternatives would read badly; the title stays true
        title += ": " + keyword_label(p["keywords_any"][0])
    return title


# ------------------------------------------------------------------ recipe

CURATED = {
    MOVIE: (
        {"genres_all": [80], "language": "ko", "mode": "gems"},
        {"genres_all": [27], "year_from": 1970, "year_to": 1989, "mode": "acclaimed"},
        {"genres_all": [878], "keywords_any": ["dystopia"], "mode": "balanced"},
        {"genres_all": [35], "language": "fr", "mode": "balanced"},
        {"genres_all": [53], "year_from": 1990, "year_to": 1999, "mode": "gems"},
        {"genres_all": [16], "mode": "acclaimed", "genres_none": [10751]},
    ),
    SERIES: (
        {"genres_all": [9648], "country": "GB", "mode": "acclaimed"},
        {"genres_all": [10765], "mode": "gems"},
        {"genres_all": [80], "language": "es", "mode": "balanced"},
        {"genres_all": [35], "year_from": 2000, "year_to": 2009, "mode": "acclaimed"},
    ),
}


class ComposedTheme(CatalogRecipe):
    id = "composed"
    description = ("A validated theme spec (genres, keywords, company, language, country, era, discovery mode): "
                   "what the theme planner emits. Curated examples rotate when used directly.")
    max_relax = 1

    def variants(self, media_type, signals, today):
        out = []
        for spec in CURATED[media_type]:
            p = canonical(spec)
            p["title"] = compose_title(p, media_type)
            out.append(p)
        return out

    def facets(self, params, media_type):
        facets = {f"genre:{g}" for g in params.get("genres_all", ())}
        facets |= {f"keyword:{k}" for k in params.get("keywords_any", ())}
        for name in ("company", "language", "country"):
            if params.get(name):
                facets.add(f"{'lang' if name == 'language' else name}:{params[name]}")
        low, high = params.get("year_from"), params.get("year_to")
        if low and high and low // 10 == high // 10:
            facets.add(f"decade:{low // 10 * 10}")
        return frozenset(facets or {"composed:" + str(params.get("mode"))})

    def needs(self, params, media_type):
        needs = [EntityNeed("keyword", k) for k in (*params.get("keywords_any", ()), *params.get("keywords_none", ()))]
        if params.get("company"):
            needs.append(EntityNeed("company", params["company"], country=params.get("company_country")))
        return needs

    def build(self, params, ctx):
        p = canonical(params)
        if p["mode"] not in MODES:
            return None
        compiled = theme_filters(p, ctx.media_type, ctx.today, ctx.entity)
        if compiled is None:
            return None
        f, notes = compiled
        return VariantPlan(
            title=p.get("title") or compose_title(p, ctx.media_type),
            sources=_sources(f, ctx.media_type, p["mode"]),
            filters=f, min_items=8 if _niche(p, ctx.today) else 10, rank=rank_profile(p),
            explanation=(f"Composed theme, mode {p['mode']}: rating >= {f.rating_min}, votes >= {f.votes_min}"
                         + (f"..{f.votes_max}" if f.votes_max else "") + "".join(f"; {n}" for n in notes)),
        )


from .recipes import LIBRARY  # noqa: E402  (registration; see the end of recipes.py)

LIBRARY[ComposedTheme.id] = ComposedTheme()
