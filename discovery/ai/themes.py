"""External theme schema (what the AI returns, and what a pinned row may declare) and its
validation into an engine ``(recipe_id, params)`` pair.

Strategies:

``discover``  composed theme from genres, keywords, company, language, country, era, mode
``library``   an existing recipe variant, e.g. ``{"recipe": "anime", "variant": "mode=gems"}``
``person``    a director's (movies) or actor's filmography, by exact name
``more_like`` TMDB recommendations for a seed: ``seed_ref`` (a recent title the planner was
              shown, or ``"recent"``) or a ``seed_title`` + ``seed_year`` resolved by exact search
``describe``  (P12.2, only while a discovery library is active) a short description searched in the library,
              with hard facets (genres, language, years, mode); compiles to the ``described`` recipe

Nothing here trusts the model. Unknown vocabulary, ids, constraint violations and avoided
genres/keywords/languages reject the theme; an untrue title is replaced by a generated one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Mapping

from .. import vocab
from ..composed import MODES, canonical, compose_title
from ..model import MediaKey, MediaType
from ..recipes import get_recipe
from ..signals import PreferenceSignals, RecentInterest
from .titles import best_repair, check_title, natural_title

MOVIE, SERIES = MediaType.MOVIE, MediaType.SERIES
STRATEGIES = ("discover", "library", "person", "more_like")
LIBRARY_STRATEGIES = ("describe",)               # P12.2: offered only while a discovery library is active
ALL_STRATEGIES = STRATEGIES + LIBRARY_STRATEGIES
DESCRIBE_MODES = ("balanced", "gems", "acclaimed", "recent")
MAX_DESCRIPTION = 160
ROLES = ("director", "actor")
LIBRARY_RECIPES = ("trending", "popular", "upcoming", "new_releases", "rediscovered", "genre_essentials",
                   "crowd_pleasers", "genre_blend", "hidden_gems", "top_rated_decade", "best_of_year",
                   "world_cinema", "anime", "theme", "studio", "top_picks")
FIELDS = ("strategy", "title", "rationale", "genres_all", "genres_any", "genres_none", "keywords_any",
          "keywords_none", "company", "language", "country", "year_from", "year_to", "mode", "runtime_max",
          "person", "role", "seed_title", "seed_year", "seed_ref", "recipe", "variant", "description")
CONTENT_FIELDS = ("genres_all", "genres_any", "genres_none", "language", "country", "year_from", "year_to", "keywords_any")

_ID_LIKE = re.compile(r"\btt\d{5,}\b|\b(tmdb|imdb|tvdb|trakt)\b|\bid\s*[:=#]|^\s*\d+\s*$|https?:", re.I)
_NAME = re.compile(r"[^\W\d_][\w .'’&\-:!,()]{0,79}\Z", re.UNICODE)
_ALIASES = {"sci-fi": {MOVIE: 878, SERIES: 10765}, "scifi": {MOVIE: 878, SERIES: 10765},
            "science fiction": {MOVIE: 878, SERIES: 10765}, "fantasy": {MOVIE: 14, SERIES: 10765},
            "action": {MOVIE: 28, SERIES: 10759}, "adventure": {MOVIE: 12, SERIES: 10759},
            "war": {MOVIE: 10752, SERIES: 10768}, "kids": {SERIES: 10762}}


class ThemeRejected(ValueError):
    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = reasons


@dataclass(frozen=True, slots=True)
class Constraints:
    """Owner-set bounds for a guided row (internal ids, already validated)."""
    genres_all: tuple[int, ...] = ()
    genres_none: tuple[int, ...] = ()
    keywords_any: tuple[str, ...] = ()
    language: str | None = None
    country: str | None = None
    year_from: int | None = None
    year_to: int | None = None
    genres_any: tuple[int, ...] = ()      # at least one of these (P4.5)
    strategies: tuple[str, ...] = STRATEGIES
    modes: tuple[str, ...] = MODES

    @property
    def restricts_content(self) -> bool:
        return any(getattr(self, name) for name in CONTENT_FIELDS)

    def external(self, media_type: MediaType) -> dict[str, Any]:
        """The form shown to the planner (genre names, not ids)."""
        names = vocab.genre_names(media_type)
        out = {"genres_all": [names[g] for g in self.genres_all], "genres_any": [names[g] for g in self.genres_any],
               "genres_none": [names[g] for g in self.genres_none],
               "language": self.language if self.language in known_languages() else None,
               "country": self.country if self.country in known_countries() else None,
               "year_from": self.year_from, "year_to": self.year_to}
        out = {k: v for k, v in out.items() if v not in (None, [], ())}
        if tuple(self.strategies) != STRATEGIES:
            out["strategies"] = list(self.strategies)
        if tuple(self.modes) != MODES:
            out["modes"] = list(self.modes)
        return out


@dataclass(frozen=True, slots=True)
class ThemeContext:
    media_type: MediaType
    today: date
    constraints: Constraints = Constraints()
    signals: PreferenceSignals = PreferenceSignals()
    discovery: float = 0.5
    title_refs: Mapping[str, RecentInterest] = field(default_factory=dict)
    title_policy: str = "validated"
    # Generic library themes (trending, popular, plain hidden gems ...) allowed for this row.
    # None = no restriction (pinned config themes); otherwise only those the instructions ask for.
    generic_allowed: frozenset[str] | None = None
    library: bool = False      # P12.2: a discovery library is active, so ``describe`` themes can be retrieved


@dataclass(frozen=True, slots=True)
class ValidTheme:
    recipe_id: str
    params: dict[str, Any]
    title: str | None          # final title for composed themes; None = the recipe titles itself
    title_source: str          # ai | generated | recipe
    rationale: str = ""
    notes: tuple[str, ...] = ()


# ------------------------------------------------------------------ vocabulary helpers

def genre_id(name: Any, media_type: MediaType) -> int:
    text = str(name).strip().casefold()
    for gid, label in vocab.genre_names(media_type).items():
        if label.casefold() == text:
            return gid
    if text in _ALIASES and media_type in _ALIASES[text]:
        return _ALIASES[text][media_type]
    raise ThemeRejected([f"unknown {media_type.value} genre {str(name)[:40]!r}"])


def known_languages() -> dict[str, str]:
    return {k: v.replace("-Language", "") for k, v in vocab.LANGUAGE_ADJ.items()}


def known_countries() -> dict[str, str]:
    return dict(vocab.COUNTRY_ADJ)


def parse_constraints(data: Mapping[str, Any] | None, media_type: MediaType, today: date) -> Constraints:
    if not data:
        return Constraints()
    try:
        strategies = tuple(data.get("strategies") or STRATEGIES)
        modes = tuple(data.get("modes") or MODES)
        if set(strategies) - set(ALL_STRATEGIES) or set(modes) - set(MODES):
            raise ThemeRejected(["unknown strategy or mode"])
        c = Constraints(
            genres_all=tuple(sorted({genre_id(g, media_type) for g in data.get("genres_all", ())})),
            genres_none=tuple(sorted({genre_id(g, media_type) for g in data.get("genres_none", ())})),
            genres_any=tuple(sorted({genre_id(g, media_type) for g in data.get("genres_any", ())})),
            keywords_any=tuple(sorted({_name(k, "keyword") for k in data.get("keywords_any", ())})),
            language=_code(data.get("language"), known_languages(), "language"),
            country=_code(data.get("country"), known_countries(), "country"),
            year_from=_year(data.get("year_from"), today), year_to=_year(data.get("year_to"), today),
            strategies=strategies, modes=modes,
        )
    except ThemeRejected as error:
        raise ValueError(f"invalid row constraints: {error}") from None
    if c.year_from and c.year_to and c.year_from > c.year_to:
        raise ValueError("invalid row constraints: year_from > year_to")
    return c


def _name(value: Any, what: str) -> str:
    text = " ".join(str(value or "").split())
    if not text or _ID_LIKE.search(text) or not _NAME.match(text):
        raise ThemeRejected([f"invalid {what} {text[:40]!r}"])
    return text


def _code(value: Any, table: Mapping[str, str], what: str) -> str | None:
    if value in (None, ""):
        return None
    if str(value) not in table:
        raise ThemeRejected([f"{what} {str(value)[:10]!r} is not in the vocabulary"])
    return str(value)


def _year(value: Any, today: date) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1900 <= value <= today.year:
        raise ThemeRejected([f"year {str(value)[:10]!r} out of range"])
    return value


def _list(raw: Mapping[str, Any], name: str, limit: int = 4) -> list:
    value = raw.get(name) or []
    if not isinstance(value, list) or len(value) > limit:
        raise ThemeRejected([f"{name} must be a list of at most {limit}"])
    return value


def default_mode(discovery: float) -> str:
    return "gems" if discovery >= 0.7 else "popular" if discovery <= 0.3 else "balanced"


# ------------------------------------------------------------------ validation

def validate_theme(raw: Mapping[str, Any], ctx: ThemeContext) -> ValidTheme:
    """Validate one external theme. Raises :class:`ThemeRejected` with every reason found."""
    if not isinstance(raw, Mapping):
        raise ThemeRejected(["theme is not an object"])
    unknown = set(raw) - set(FIELDS)
    if unknown:
        raise ThemeRejected([f"unknown fields {sorted(unknown)[:5]}"])
    strategy = raw.get("strategy")
    if strategy not in ALL_STRATEGIES:
        raise ThemeRejected([f"unknown strategy {str(strategy)[:20]!r}"])
    if strategy == "describe":
        if not ctx.library:
            raise ThemeRejected(["describe needs the discovery library"])
        # a row restricted to explicit strategies must list it; the default (all) includes it
        if tuple(ctx.constraints.strategies) != STRATEGIES and strategy not in ctx.constraints.strategies:
            raise ThemeRejected([f"strategy {strategy} is not allowed for this row"])
    elif strategy not in ctx.constraints.strategies:
        raise ThemeRejected([f"strategy {strategy} is not allowed for this row"])
    for name in ("title", "rationale", "person", "seed_title", "company", "recipe", "variant", "seed_ref",
                 "description"):
        value = raw.get(name)
        if value is not None and (not isinstance(value, str) or len(value) > 200):
            raise ThemeRejected([f"{name} must be a short string"])
    if any(_ID_LIKE.search(str(raw.get(n) or "")) for n in ("title", "person", "seed_title", "company", "variant")):
        raise ThemeRejected(["media ids, urls or provider references are not allowed in a theme"])
    rationale = " ".join(str(raw.get("rationale") or "").split())[:200]
    if strategy == "discover":
        return _discover(raw, ctx, rationale)
    if strategy == "describe":
        return _describe(raw, ctx, rationale)
    if ctx.constraints.restricts_content:
        raise ThemeRejected([f"strategy {strategy} cannot guarantee this row's content constraints"])
    if strategy == "library":
        return _library(raw, ctx, rationale)
    if strategy == "person":
        return _person(raw, ctx, rationale)
    return _more_like(raw, ctx, rationale)


def _discover(raw: Mapping[str, Any], ctx: ThemeContext, rationale: str) -> ValidTheme:
    m, c, s = ctx.media_type, ctx.constraints, ctx.signals
    reasons: list[str] = []
    notes: list[str] = []

    def attempt(fn, *args):
        try:
            return fn(*args)
        except ThemeRejected as error:
            reasons.extend(error.reasons)
            return None

    g_all = {g for g in (attempt(genre_id, x, m) for x in _list(raw, "genres_all", 3)) if g is not None}
    g_any = {g for g in (attempt(genre_id, x, m) for x in _list(raw, "genres_any", 4)) if g is not None}
    g_none = {g for g in (attempt(genre_id, x, m) for x in _list(raw, "genres_none", 4)) if g is not None}
    keywords = {k.casefold() for k in (attempt(_name, x, "keyword") for x in _list(raw, "keywords_any", 3)) if k}
    keywords_none = {k.casefold() for k in (attempt(_name, x, "keyword") for x in _list(raw, "keywords_none", 4)) if k}
    company = attempt(_name, raw["company"], "company") if raw.get("company") else None
    language = attempt(_code, raw.get("language"), known_languages(), "language")
    country = attempt(_code, raw.get("country"), known_countries(), "country")
    low = attempt(_year, raw.get("year_from"), ctx.today)
    high = attempt(_year, raw.get("year_to"), ctx.today)
    runtime = raw.get("runtime_max")
    if runtime is not None and (isinstance(runtime, bool) or not isinstance(runtime, int) or not 45 <= runtime <= 240):
        reasons.append("runtime_max must be 45..240 minutes")
        runtime = None
    if runtime is not None and m is SERIES:
        reasons.append("runtime_max applies to movie rows only")
    mode = raw.get("mode") or default_mode(ctx.discovery)
    if mode not in MODES:
        reasons.append(f"unknown mode {str(mode)[:20]!r}")
        mode = default_mode(ctx.discovery)
    if reasons:
        raise ThemeRejected(reasons)

    # owner constraints are merged (AND); a contradiction rejects the theme
    g_all |= set(c.genres_all)
    g_none |= set(c.genres_none)
    if c.genres_any:   # at least one of the row's genres (P4.5: a dashboard shelf's genre choice)
        if not (g_all | g_any):
            g_any = set(c.genres_any)
        elif not (g_all | g_any) & set(c.genres_any):
            reasons.append("genres outside the row's genre choice")
        elif g_any and not g_all & set(c.genres_any):
            g_any &= set(c.genres_any)
    if c.keywords_any:
        if keywords and not keywords <= {k.casefold() for k in c.keywords_any}:
            reasons.append("keywords outside the row's keyword constraint")
        keywords = keywords or {k.casefold() for k in c.keywords_any}
    for name, mine, theirs in (("language", language, c.language), ("country", country, c.country)):
        if theirs and mine and mine != theirs:
            reasons.append(f"{name} {mine} conflicts with the row constraint {theirs}")
    language, country = language or c.language, country or c.country
    if c.year_from:
        low = max(low or c.year_from, c.year_from)
    if c.year_to:
        high = min(high or c.year_to, c.year_to)
    if low and high and low > high:
        reasons.append("empty release window")
    if mode not in c.modes:
        reasons.append(f"mode {mode} is not allowed for this row")

    # avoid lists (profile + configuration) are hard
    avoided = s.avoided_genres(m)
    if (g_all | g_any) & avoided:
        reasons.append("theme uses an avoided genre")
    if keywords & s.avoid_keywords:
        reasons.append("theme uses an avoided keyword")
    if language and language in s.avoid_languages:
        reasons.append("theme uses an avoided language")
    if g_all & g_none or (g_any and g_any <= g_none):
        reasons.append("contradictory genres")
    # discovery level bounds the mode (coerced, not rejected; the title is re-checked below)
    if ctx.discovery >= 0.75 and mode == "popular":
        mode, notes = "balanced", notes + ["mode popular -> balanced (discovery level)"]
    if ctx.discovery <= 0.25 and mode == "gems":
        mode, notes = "balanced", notes + ["mode gems -> balanced (familiarity level)"]
    if not (g_all or g_any or keywords or company or language or country or low or high):
        reasons.append("theme has no content facet (genre, keyword, company, place or era)")
    if len(g_any) == 1:
        g_all, g_any = g_all | g_any, set()
    if reasons:
        raise ThemeRejected(reasons)

    params = canonical({
        "mode": mode, "genres_all": g_all, "genres_any": g_any, "genres_none": g_none | avoided,
        "keywords_any": keywords, "keywords_none": keywords_none | set(s.avoid_keywords),
        "languages_none": set(s.avoid_languages), "company": company, "language": language, "country": country,
        "year_from": low, "year_to": high, "runtime_max": runtime, "discovery": ctx.discovery,
    })
    # P8 final: a missing or rejected AI title gets a natural name, not the deterministic engine's literal one
    title, source = natural_title(params, m, ctx.today), "generated"
    proposed = " ".join(str(raw.get("title") or "").split())
    if proposed and ctx.title_policy == "validated":
        problems = check_title(proposed, params, m, ctx.today)
        if problems:
            better, outcome, removed = best_repair(proposed, params, m, ctx.today)   # P8b: keep what is defensible
            if outcome == "repaired":
                title, source = better, "ai"
                notes.append(f"ai title repaired: {proposed!r} -> {better!r}: removed "
                             f"{', '.join(repr(r) for r in removed)}")
            else:
                title = better
                notes.append(f"ai title rejected: {proposed!r} -> {better!r}: " + "; ".join(problems[:3]))
        else:
            title, source = proposed, "ai"
    params["title"] = title
    return ValidTheme("composed", params, title, source, rationale, tuple(notes))


def _describe(raw: Mapping[str, Any], ctx: ThemeContext, rationale: str) -> ValidTheme:
    """P12.2: an AI-written description, retrieved through the hybrid engine like a written instruction.

    The model chooses words; the engine decides what is true. The description is searched in the library (embedded
    on the host); facets become hard filters merged with the row's constraints; the title must be grounded in the
    description or the facets (titles.described_title_problems), otherwise the description itself names the shelf."""
    from ..semantic.described import AVAILABILITY, _cut_negations, _title
    from .titles import described_title_problems
    m, c, s = ctx.media_type, ctx.constraints, ctx.signals
    reasons: list[str] = []
    notes: list[str] = []

    def attempt(fn, *args):
        try:
            return fn(*args)
        except ThemeRejected as error:
            reasons.extend(error.reasons)
            return None

    text = " ".join(str(raw.get("description") or "").split())
    if len(text) > MAX_DESCRIPTION or len(text.split()) < 3:
        raise ThemeRejected([f"description must be 3+ words and at most {MAX_DESCRIPTION} characters"])
    if _ID_LIKE.search(text) or AVAILABILITY.search(text) or _URLISH_DESC.search(text):
        raise ThemeRejected(["media ids, urls or availability are not allowed in a description"])
    kept, removed = _cut_negations(text)
    description = " ".join(kept.split()).strip(" ,.;:-")
    if removed:
        notes.append("negation left out of the search (exclude_genres filters): " + "; ".join(removed)[:120])
    if len(description.split()) < 2:
        raise ThemeRejected(["description has nothing to search for once negations are removed"])

    g_any = {g for g in (attempt(genre_id, x, m) for x in _list(raw, "genres_any", 3)) if g is not None}
    g_all = {g for g in (attempt(genre_id, x, m) for x in _list(raw, "genres_all", 2)) if g is not None}
    g_none = {g for g in (attempt(genre_id, x, m) for x in _list(raw, "genres_none", 4)) if g is not None}
    language = attempt(_code, raw.get("language"), known_languages(), "language")
    if raw.get("country"):
        reasons.append("describe filters by language, not country")
    if raw.get("keywords_any") or raw.get("company") or raw.get("runtime_max"):
        reasons.append("describe has no keyword, company or runtime filters (put the subject in the description)")
    low = attempt(_year, raw.get("year_from"), ctx.today)
    high = attempt(_year, raw.get("year_to"), ctx.today)
    mode = raw.get("mode") or "balanced"
    if mode == "popular":
        mode = "balanced"
    if mode not in DESCRIBE_MODES:
        reasons.append(f"mode {str(mode)[:20]!r} is not available for describe")
    if reasons:
        raise ThemeRejected(reasons)

    # owner constraints (AND), as for discover; keywords and countries cannot be guaranteed by a description
    if c.keywords_any or c.country:
        reasons.append("describe cannot guarantee this row's keyword or country constraint")
    g_all |= set(c.genres_all)
    g_none |= set(c.genres_none)
    if c.genres_any:
        if not (g_all | g_any):
            g_any = set(c.genres_any)
        elif not (g_all | g_any) & set(c.genres_any):
            reasons.append("genres outside the row's genre choice")
        elif g_any and not g_all & set(c.genres_any):
            g_any &= set(c.genres_any)
    if c.language and language and language != c.language:
        reasons.append(f"language {language} conflicts with the row constraint {c.language}")
    language = language or c.language
    if c.year_from:
        low = max(low or c.year_from, c.year_from)
    if c.year_to:
        high = min(high or c.year_to, c.year_to)
    if low and high and low > high:
        reasons.append("empty release window")
    if mode not in c.modes and not (mode == "balanced" and "balanced" in c.modes):
        reasons.append(f"mode {mode} is not allowed for this row")
    avoided = s.avoided_genres(m)
    if (g_all | g_any) & avoided:
        reasons.append("theme uses an avoided genre")
    if language and language in s.avoid_languages:
        reasons.append("theme uses an avoided language")
    if g_all & g_none or (g_any and g_any <= g_none):
        reasons.append("contradictory genres")
    if ctx.discovery <= 0.25 and mode == "gems":
        mode = "balanced"
        notes.append("mode gems -> balanced (familiarity level)")
    if reasons:
        raise ThemeRejected(reasons)

    params: dict[str, Any] = {"q": description}
    anime = language == "ja" and 16 in (g_all | g_any)
    if anime:
        params["anime"] = True
        g_all, g_any = g_all | {16}, g_any - {16}
    params.update({"genres_all": sorted(g_all), "genres_any": sorted(g_any), "genres_none": sorted(g_none | avoided),
                   "lang": language, "languages_none": sorted(set(s.avoid_languages) - {language})})
    if low:
        params["date_min"] = f"{low}-01-01"
    if high:
        params["date_max"] = f"{high}-12-31"
    if mode == "recent" and not low:
        params["date_min"] = f"{ctx.today.year - 3}-01-01"
    if mode == "gems":
        params["gems"] = True
    elif mode == "acclaimed":
        params["rating_min"] = 7.5
    params = {k: v for k, v in params.items() if v not in (None, [], "")}
    if ctx.library:
        from ..coherence import query_supply
        from ..semantic.described import attribute
        from ..semantic.hybrid import current
        from ..strategist import MIN_SUPPLY
        session = current()
        if session is not None:
            supply = query_supply(session, description, "movie" if m is MOVIE else "tv", attribute(params))
            if supply < MIN_SUPPLY:
                raise ThemeRejected([f"the library holds too few titles for this description ({supply})"])
    proposed = " ".join(str(raw.get("title") or "").split())
    title, source = None, "generated"
    if proposed and ctx.title_policy == "validated":
        problems = described_title_problems(proposed, params, m, ctx.today)
        creative = [p for p in problems if p.endswith("is not in the description or the facets")]
        if problems and len(creative) == len(problems):
            # P12.3 creative freedom: words beyond the description are allowed when the library's best matches for
            # the description are described by the title too (coherence.title_lift); the built shelf is re-checked
            from ..coherence import TITLE_LIFT, title_lift
            from ..semantic.described import attribute
            from ..semantic.hybrid import current
            session = current()
            attr = {k: v for k, v in attribute(params).items() if k in ("lang", "anime")}
            lift = title_lift(session, proposed, description, "movie" if m is MOVIE else "tv", attr) \
                if session is not None else None
            if lift is not None and lift >= TITLE_LIFT:
                problems = []
                notes.append(f"creative title supported by the library (lift {lift:.2f})")
            elif lift is not None:
                problems = [f"the library does not support this title (lift {lift:.2f} < {TITLE_LIFT})"]
        if problems:
            notes.append(f"ai title rejected: {proposed!r}: " + "; ".join(problems[:3]))
        else:
            title, source = proposed, "ai"
    elif proposed:
        title, source = proposed, "ai"
    if title is None:
        title = _title(description, m, params)
        if title is None or described_title_problems(title, params, m, ctx.today):
            raise ThemeRejected(["no defensible title for this description"] + notes[-1:])
    params["title"] = title
    return ValidTheme("described", params, title, source, rationale, tuple(notes))


_URLISH_DESC = re.compile(r"https?:|www\.|\.com\b", re.I)


def _parse_variant(text: str | None, media_type: MediaType) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for part in filter(None, (p.strip() for p in str(text or "").split(","))):
        key, sep, value = part.partition("=")
        if not sep:
            raise ThemeRejected([f"variant part {part[:20]!r} is not key=value"])
        key, value = key.strip(), value.strip()
        if key == "genre" and not value.isdigit():
            value = genre_id(value, media_type)
        out[key] = int(value) if isinstance(value, str) and value.isdigit() else value
    return out


def _library(raw: Mapping[str, Any], ctx: ThemeContext, rationale: str) -> ValidTheme:
    m = ctx.media_type
    recipe_id = str(raw.get("recipe") or "")
    if recipe_id not in LIBRARY_RECIPES:
        raise ThemeRejected([f"recipe {recipe_id[:30]!r} is not in the library menu"])
    recipe = get_recipe(recipe_id)
    if m not in recipe.media_types:
        raise ThemeRejected([f"recipe {recipe_id} does not support {m.value}"])
    wanted = _parse_variant(raw.get("variant"), m)
    variants = recipe.variants(m, ctx.signals, ctx.today)
    match = next((v for v in variants if {k: str(x) for k, x in v.items()} == {k: str(x) for k, x in wanted.items()}),
                 None)
    if match is None and not wanted and len(variants) == 1:
        match = variants[0]
    if match is None:
        raise ThemeRejected([f"variant {str(raw.get('variant'))[:40]!r} is not offered by {recipe_id}"])
    avoided = ctx.signals.avoided_genres(m)
    genres = {int(g) for g in str(match.get("genres", match.get("genre", "")) or "").split(",") if g.strip().isdigit()}
    if genres & avoided or match.get("lang") in ctx.signals.avoid_languages:
        raise ThemeRejected(["library variant uses an avoided genre or language"])
    if ctx.generic_allowed is not None and is_generic(recipe_id, match) and recipe_id not in ctx.generic_allowed:
        raise ThemeRejected([f"generic theme {recipe_id} was not asked for by the instructions"])
    return ValidTheme(recipe_id, dict(match), None, "recipe", rationale)


def _person(raw: Mapping[str, Any], ctx: ThemeContext, rationale: str) -> ValidTheme:
    role = raw.get("role") or ("director" if ctx.media_type is MOVIE else "actor")
    if role not in ROLES:
        raise ThemeRejected([f"unknown role {str(role)[:20]!r}"])
    if role == "director" and ctx.media_type is SERIES:
        raise ThemeRejected(["director filmographies are movie rows only"])
    person = _name(raw.get("person"), "person")
    if len(person.split()) > 5:
        raise ThemeRejected(["person name is too long"])
    return ValidTheme(role, {"person": person}, None, "recipe", rationale)


def _more_like(raw: Mapping[str, Any], ctx: ThemeContext, rationale: str) -> ValidTheme:
    m = ctx.media_type
    ref = raw.get("seed_ref")
    if ref:
        if ref == "recent":
            pool = [r for r in ctx.title_refs.values() if r.key.media_type is m] or \
                   [r for r in ctx.signals.recent if r.key.media_type is m]
            if not pool:
                raise ThemeRejected(["no recent title of this type to use as a seed"])
            seed = max(pool, key=lambda r: r.weight)   # newest first on ties (recent is newest-first)
        else:
            seed = ctx.title_refs.get(str(ref))
            if seed is None:
                raise ThemeRejected([f"unknown seed_ref {str(ref)[:10]!r}"])
            if seed.key.media_type is not m:
                raise ThemeRejected(["seed_ref is a different media type than the row"])
        return ValidTheme("more_like", {"seed": str(seed.key), "seed_title": seed.title, "reason": "watched"},
                          None, "recipe", rationale)
    title = _name(raw.get("seed_title"), "seed title")
    year = raw.get("seed_year")
    if not isinstance(year, int) or isinstance(year, bool) or not 1900 <= year <= ctx.today.year:
        raise ThemeRejected(["seed_title needs a seed_year for exact matching"])
    return ValidTheme("more_like", {"seed_title": title, "year": year, "reason": "curated"}, None, "recipe", rationale)


def seed_key(params: Mapping[str, Any]) -> MediaKey | None:
    return MediaKey.parse(params["seed"]) if params.get("seed") else None


# ------------------------------------------------------------------ generic themes (P4.3)

GENERIC_RECIPES = ("trending", "popular", "new_releases", "upcoming", "rediscovered", "top_picks", "hidden_gems")
_GENERIC_REQUESTS = {
    "trending": r"\btrending\b|right now|this week|\bhot\b|buzz",
    "popular": r"\bpopular\b|crowd[- ]?pleas|mainstream|blockbusters?|\bhits\b|everyone(?:'s| is) watching",
    "new_releases": r"\bnew releases?\b|\bnewest\b|\blatest\b|just (?:came )?out|just released|\brecent releases?\b",
    "upcoming": r"\bupcoming\b|coming soon|not out yet|\bpremieres?\b",
    "rediscovered": r"\bclassics?\b|rediscover",
    "top_picks": r"\bfor me\b|\bmy (?:taste|picks)\b|personal(?:ized)? picks|\btop picks\b",
    "hidden_gems": r"hidden gems?|\bunderrated\b|\boverlooked\b|under the radar",
}


def is_generic(recipe_id: str, params: Mapping[str, Any]) -> bool:
    """A library theme without any facet of its own (hidden gems only without a genre)."""
    if recipe_id == "hidden_gems":
        return "genre" not in params
    return recipe_id in GENERIC_RECIPES


def generic_requested(*texts: str | None) -> frozenset[str]:
    """Generic recipes the owner's own instruction text explicitly asks for."""
    text = " ".join(t for t in texts if t).casefold()
    return frozenset(r for r, pattern in _GENERIC_REQUESTS.items() if re.search(pattern, text))


# ------------------------------------------------------------------ compact response format (P4.3)

COMPACT_KEYS = frozenset({"strategy", "title", "genres", "exclude_genres", "keywords", "place", "era", "mode",
                          "recipe", "variant", "person", "role", "seed", "description"})
_ERA_DECADE = re.compile(r"(?:(\d{4})|['’]?(\d)0)s")
_ERA_RANGE = re.compile(r"(\d{4})\s*(?:-|–|—|to)\s*(\d{4})")
_ERA_BOUND = re.compile(r"(before|pre|until|up to|after|since|from)[- ]?(\d{4})s?")
_SEED = re.compile(r"(.+?)\s*\((\d{4})\)")
_ERA_DECADES = re.compile(r"((?:\d{4}|['\u2019]?\d0)s)\s*(?:-|\u2013|\u2014|to|and|&)\s*((?:\d{4}|['\u2019]?\d0)s)")


def _decade_start(text: str) -> int | None:
    text = text.lstrip("'\u2019").rstrip("s")
    if len(text) == 4 and text.isdigit():
        return int(text) if int(text) % 10 == 0 else None
    if len(text) == 2 and text.isdigit():
        return (1900 if int(text[0]) >= 3 else 2000) + int(text)
    return None


def parse_era(text: Any, today: date) -> tuple[int | None, int | None, bool]:
    """'1990s', '80s', '1985-1999', 'before 2000', 'since 2015', '2019', 'recent' -> (from, to, recent)."""
    if text in (None, ""):
        return None, None, False
    era = " ".join(str(text).casefold().split()).replace("the ", "")
    if era in ("recent", "new", "latest", "current", "this year"):
        return None, None, True
    if m := _ERA_DECADE.fullmatch(era):
        start = int(m.group(1)) if m.group(1) else (1900 if int(m.group(2)) >= 3 else 2000) + int(m.group(2)) * 10
        if start % 10 == 0 and 1900 <= start <= today.year:
            return start, min(start + 9, today.year), False
    if m := _ERA_DECADES.fullmatch(era):
        first, last = (_decade_start(m.group(1)), _decade_start(m.group(2)))
        if first is not None and last is not None and 1900 <= first <= last <= today.year:
            return first, min(last + 9, today.year), False
    if m := _ERA_RANGE.fullmatch(era):
        low, high = int(m.group(1)), min(int(m.group(2)), today.year)
        if 1900 <= low <= high:
            return low, high, False
    if m := _ERA_BOUND.fullmatch(era):
        year = int(m.group(2))
        if 1900 <= year <= today.year + 1:
            if m.group(1) in ("before", "pre", "until", "up to"):
                return None, (year - 1 if m.group(1) in ("before", "pre") else year), False
            return (year + 1 if m.group(1) == "after" else year), None, False
    if era.isdigit() and 1900 <= int(era) <= today.year:
        return int(era), int(era), False
    raise ThemeRejected([f"era {str(text)[:20]!r} is not a decade, range or bound"])


def expand_compact(raw: Any, today: date) -> Any:
    """Translate a compact theme into the full theme format. Full-format themes pass through unchanged.

    Compact fields: strategy, title, genres (all required), exclude_genres, keywords, place (a language
    code like "ko" or a country code like "GB"), era, mode; recipe + variant; person + role; seed
    ("t1", "recent" or "Title (Year)"). Unused fields may be omitted or null.
    """
    if not isinstance(raw, Mapping) or set(raw) - COMPACT_KEYS:
        return raw
    strategy = raw.get("strategy")
    out: dict[str, Any] = {"strategy": strategy}
    if raw.get("title") is not None:
        out["title"] = raw["title"]
    if strategy == "discover":
        out["genres_all"] = list(raw.get("genres") or [])
        out["genres_none"] = list(raw.get("exclude_genres") or [])
        out["keywords_any"] = list(raw.get("keywords") or [])
        place = raw.get("place")
        if place:
            out["country" if str(place) in known_countries() else "language"] = place
        low, high, recent = parse_era(raw.get("era"), today)
        out["year_from"], out["year_to"] = low, high
        out["mode"] = raw.get("mode") or ("recent" if recent else None)
    elif strategy == "describe":
        # compact "genres" are alternatives here (any may apply): the description carries the subject
        out["description"] = raw.get("description")
        out["genres_any"] = list(raw.get("genres") or [])
        out["genres_none"] = list(raw.get("exclude_genres") or [])
        place = raw.get("place")
        if place:
            out["country" if str(place) in known_countries() else "language"] = place
        low, high, recent = parse_era(raw.get("era"), today)
        out["year_from"], out["year_to"] = low, high
        out["mode"] = raw.get("mode") or ("recent" if recent else None)
    elif strategy == "library":
        out["recipe"], out["variant"] = raw.get("recipe"), raw.get("variant")
    elif strategy == "person":
        out["person"], out["role"] = raw.get("person"), raw.get("role")
    elif strategy == "more_like":
        seed = " ".join(str(raw.get("seed") or "").split())
        if re.fullmatch(r"t\d{1,2}|recent", seed):
            out["seed_ref"] = seed
        elif m := _SEED.fullmatch(seed):
            out["seed_title"], out["seed_year"] = m.group(1), int(m.group(2))
        else:
            out["seed_title"] = seed or None
    return out
