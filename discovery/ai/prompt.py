"""Request construction: the only code that decides what is sent to the AI provider.

The request has two messages. The *system* message is static for a given PROMPT_VERSION:
instructions plus our own vocabulary (genre names, language and country codes, modes,
strategies and the library menu). The *user* message is :func:`build_payload`'s JSON:

``date``            today's date (for "recent" and era reasoning)
``themes_per_row``  how many alternatives to return per row
``group``           the owner's group instruction and discovery level
``rows``            opaque refs (row1..), type, mode, owner instruction, constraints, discovery
``homepage``        titles of other rows currently shown (to avoid duplicates)
``recent_themes``   titles this group showed recently (to avoid repeats)
``preferences``     (privacy level aggregate) bucketed genres, languages, countries and decades,
                    with recent-interest genres and vocabulary-backed exclusions

Never sent: row keys, profile name, seed, watched/watchlist/excluded lists, ratings, raw
affinity numbers, timestamps, any media id, TMDB response data (overviews, ratings,
candidate lists), credentials. :data:`PAYLOAD_KEYS` is asserted by the tests so this
documentation and the code cannot drift apart silently.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Mapping, Sequence

from .. import vocab
from ..composed import MODES
from ..model import MediaType
from ..recipes import get_recipe
from ..signals import PreferenceSignals, RecentInterest
from .config import PrivacyConfig
from .privacy import PrivateTitles
from .themes import DESCRIBE_MODES, LIBRARY_STRATEGIES, STRATEGIES, Constraints, known_countries, known_languages

PROMPT_VERSION = "p127-themes-11"
# P12.2: an active discovery library adds the "describe" strategy.
PROMPT_VERSION_LIBRARY = "p127-library-themes-11"


def prompt_version(library: bool) -> str:
    return PROMPT_VERSION_LIBRARY if library else PROMPT_VERSION
MOVIE, SERIES = MediaType.MOVIE, MediaType.SERIES
PAYLOAD_KEYS = frozenset({"date", "themes_per_row", "group", "rows", "homepage", "recent_themes", "preferences"})
ROW_KEYS = frozenset({"ref", "type", "mode", "instruction", "constraints", "discovery", "generic_ok"})
PREFERENCE_KEYS = frozenset({"likes", "dislikes", "avoid", "recent_interest_genres"})
MENU = ("trending", "popular", "upcoming", "new_releases", "rediscovered", "hidden_gems", "world_cinema",
        "top_rated_decade", "anime", "theme", "studio", "top_picks")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class PromptTooLarge(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class RowRequest:
    ref: str
    media_type: MediaType
    mode: str                                  # guided | dynamic
    instruction: str | None = None
    constraints: Constraints = Constraints()
    discovery: float = 0.5
    generic_allowed: frozenset[str] | None = None   # generic recipes the instructions ask for (None = any)


@dataclass(frozen=True, slots=True)
class PlanRequest:
    today: date
    rows: tuple[RowRequest, ...]
    group_instruction: str | None = None
    group_discovery: float = 0.5
    homepage: tuple[tuple[str, str], ...] = ()         # (type, title) of other rows
    recent_themes: tuple[str, ...] = ()
    signals: PreferenceSignals = PreferenceSignals()
    themes_per_row: int = 2
    theme_context: Mapping[str, Any] | None = None     # Agent 1's TrackerSignals.theme_context(profile)
    library: bool = False                               # P12.2: offer "describe" (never part of the payload)
    private_titles: PrivateTitles | None = None


@dataclass(slots=True)
class BuiltPrompt:
    messages: list[dict[str, str]]
    payload: dict[str, Any]
    schema: dict[str, Any]
    title_refs: dict[str, RecentInterest] = field(default_factory=dict)
    trimmed: list[str] = field(default_factory=list)
    estimated_tokens: int = 0
    version: str = PROMPT_VERSION


def estimate_tokens(text: str) -> int:
    """Conservative (over-)estimate: ~3.2 characters per token for JSON-heavy English."""
    return math.ceil(len(text) / 3.2) + 8


def clean_text(text: str | None, limit: int) -> str | None:
    if not text:
        return None
    text = " ".join(_CONTROL.sub(" ", str(text)).split())
    return text[:limit] or None


# ------------------------------------------------------------------ system message

def _variant_label(params: Mapping[str, Any], m: MediaType) -> str:
    names = vocab.genre_names(m)
    parts = []
    for k in sorted(params):
        v = params[k]
        parts.append(f"{k}={names[int(v)]}" if k == "genre" else f"{k}={v}")
    return ",".join(parts) or "(none)"


def library_menu(today: date) -> dict[str, dict[str, list[str]]]:
    """recipe -> {type: variant labels}. Generic recipes are marked so the model can respect generic_ok."""
    from .themes import GENERIC_RECIPES
    menu: dict[str, dict[str, list[str]]] = {}
    for rid in MENU:
        recipe = get_recipe(rid)
        entry: dict[str, list[str]] = {}
        for m in (MOVIE, SERIES):
            if m not in recipe.media_types:
                continue
            variants = recipe.variants(m, PreferenceSignals(), today)
            if rid == "top_picks":
                labels = ["(none)"]
            elif rid == "top_rated_decade":
                labels = [f"decade=YYYY0 for {variants[0]['decade']}..{variants[-1]['decade']}"]
            else:
                labels = [_variant_label(v, m) for v in variants]
            entry[m.value] = labels
        menu[rid + (" [generic]" if rid in GENERIC_RECIPES and rid != "hidden_gems" else "")] = entry
    return menu


RULES = """You plan themed rows ("catalogs") for a personal movie and TV homepage. A separate engine finds and
verifies the actual titles; you only design each row's theme. Return only JSON matching the response schema:
for every row ref, up to themes_per_row alternative themes, best first.

What makes a good theme
- Distinctive and cohesive: something a thoughtful curator would put on one shelf. Combine 2-3 facets:
  genre + era, genre + place, genre + keyword, or keywords that capture a mood or interest.
- Personal: anchor themes in the persona's strong likes and recent interests. Never use the avoid lists;
  steer away from dislikes.
- Faithful: follow the group and row instructions literally (eras, places, moods, audiences, "lighter",
  "older"). Translate moods and interests into genres and keywords: cozy -> Comedy, Romance, Family;
  slow-burn -> Mystery, Drama; cooking -> keyword "cooking"; underdogs -> keyword "underdog".
- A varied page: plan the rows together, like the editor of a streaming homepage. Each row is a different reason
  to browse. Spread them across angles: a creator named in an instruction, a favourite genre in another place
  or era, a concrete subject (keyword), an emerging interest
  (recent_interest_genres), an under-the-radar pick (mode gems) next to a familiar favourite (popular or
  balanced). Use moderate likes and decades, not only the strongest like.
- No more than two rows of a request on the same genre, the same place or the same era, and none repeating a
  homepage or recent_themes title or subject. The exception is a group or row instruction that narrows the
  subject: a group about Korean cinema stays Korean (vary genre, era and angle inside it).
- The two alternatives for one row must differ in focus (another genre, place, era or strategy), never two
  wordings of one shelf: the engine chooses between them to keep the whole page varied.
- Generic library themes (marked [generic], and hidden_gems without a genre) only for rows with generic_ok.
- Fillable: a row shows about 20 titles, so keep themes broad enough: usually 2-3 facets, rarely 4.
- Movie rows use movie_genres; series rows use series_genres only (series have no Thriller, Horror,
  Romance, Science Fiction or History genre: use Crime, Mystery, Sci-Fi & Fantasy, Drama or keywords).
- Rows with constraints must use strategy discover (the engine merges the constraints into it).
- Keywords are concrete TMDB-style subjects, settings or plot elements ("heist", "time travel",
  "small town", "serial killer", "cooking", "road trip"), never moods or adjectives ("bleak", "cozy",
  "dark", "wintry"): a mood guides which genres, keywords, places and eras you choose.

Page for a persona who likes Korean thrillers (strong), crime and the 2000s (moderate), director Park Chan-wook:
  bad: Korean Crime Thrillers / Korean Mystery Thrillers / Korean Psychological Thrillers / Korean Crime Movies.
  good: person Park Chan-wook / Korean Revenge Thrillers / Underrated Japanese Crime Films of the 2000s /
        keyword "conspiracy" Thrillers / a familiar crowd-pleasing crime pick.
Good: {"strategy":"discover","title":"Korean Revenge Thrillers","genres":["Crime","Thriller"],
       "exclude_genres":[],"keywords":["revenge"],"place":"ko","era":null,"mode":"gems"}
Good: {"strategy":"discover","title":"Paranoid '70s Conspiracy Thrillers","genres":["Thriller"],
       "exclude_genres":[],"keywords":["conspiracy"],"place":null,"era":"1970s","mode":"acclaimed"}
Bad: "Hidden Gems" or "Great Movies" (no theme), "Netflix Favourites" (availability), "Disney-Style
Adventures" (brand comparison), "Cult Horror" (status), "Brooding French Dramas" (mood nothing filters).

Fields
- discover: genres (all must apply), exclude_genres, keywords (plain TMDB-style keyword phrases, at most 3,
  any may apply), place (one language code OR one country code from the vocabulary), era ("1990s", "80s",
  "1985-1999", "before 2000", "since 2015", "recent"), mode, title.
- library: recipe + variant exactly as listed in the library menu (variant null when it lists "(none)").
- person: person (exact common name) + role: director (movies only) or actor.
- more_like: seed = a title explicitly requested as a reference in the instruction. Never infer a viewing history.
Titles: at most 60 characters and literally true of the theme. Name any place or era the theme is
restricted to. No streaming services, availability, awards, critics, "acclaimed", box office, rankings or
"for you" (ratings are audience ratings). "Hidden/Underrated" only with mode gems; "Highly Rated/Best/
Highest-Rated" only with acclaimed or gems;
"Popular" only with popular or balanced; "New/Recent" only with mode recent or a recent era; "Classic" only
for titles 20+ years old. Never "series/shows" in a movie row or "movies/films" in a series row.
Titles promise only what the theme's genres, keywords, place, era and mode guarantee. A mood or tone word
only when a genre or keyword carries it (Thriller -> "tense", Horror -> "eerie", keyword "conspiracy" ->
"paranoid", keyword "slow burn" -> "slow-burn"); imagery and settings ("neon", "coastal", "village") only with
a matching keyword. No studio or brand names or "-style" comparisons unless the theme is restricted to that
company. No "cult", "iconic", "legendary", "prestige" or "must-see". Creative and specific beats generic.
Never output media ids, URLs or specific titles to include.
Discovery level per row: 0 = familiar crowd favourites, 1 = adventurous and obscure (mode gems).

Vocabulary:
"""


DESCRIBE_RULES = """
Library descriptions (strategy describe, available for this request)
- describe: a plain description of what the shelf is about (premise, story, mood, setting, subject), 4-25 words,
  searched in a library of plot and article summaries. Use it for themes genres and keywords cannot express
  ("strangers trapped together slowly turn on each other", "quiet stories about grief and starting over").
- Its facets are hard filters: genres (any may apply), exclude_genres, place (a language code only), era, mode
  (balanced, gems, acclaimed or recent). Keep facets few: the description does the work.
- Never put negations, titles, people, studios or availability in a description; use exclude_genres instead.
- The title may paraphrase the description creatively, but it must be true of the titles it finds, with the same
  title rules. Curata checks names against the titles found.
Good: {"strategy":"describe","title":"Strangers Who Turn on Each Other","description":"strangers trapped together
       slowly turn on each other","genres":["Thriller"],"exclude_genres":[],"place":null,"era":null,"mode":null}

Editorial direction (the homepage as a whole)
- Every shelf is a distinct reason to browse: a story idea, a character dynamic, a consequence or an atmosphere the
  persona's tastes suggest. Lists of a genre with a rating, a decade or a country are a last resort.
- Restrict only what the idea needs. Add a decade, a country or a second genre only when the idea is about them;
  every extra restriction leaves fewer titles, and a shelf needs about 20.
- One concept per homepage: never repeat a homepage or recent title's idea with another decade, country, rating,
  wording or media type, and never two shelves on the same person or the same watched title.
- Breadth across the page: at most two shelves on one language or country, and at most two anime shelves, unless the
  group or row instruction asks for it. Several interests deserve shelves, not only the strongest.
"""


def system_message(today: date, library: bool = False) -> str:
    movie = sorted(n for g, n in vocab.MOVIE_GENRES.items() if g not in vocab.MOVIE_NOISE_GENRES)
    series = sorted(n for g, n in vocab.TV_GENRES.items() if g not in vocab.TV_NOISE_GENRES)
    vocabulary = {
        "movie_genres": movie, "series_genres": series,
        "languages": known_languages(), "countries": known_countries(),
        "modes": {"balanced": "well-liked, broad appeal", "popular": "widely seen crowd favourites",
                  "acclaimed": "highest audience ratings with many votes",
                  "gems": "high ratings but few votes (under the radar)",
                  "recent": "released in roughly the last 18 months"},
        "library": library_menu(today),
    }
    if not library:
        return RULES + json.dumps(vocabulary, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    head, _sep, tail = RULES.rpartition("Vocabulary:\n")
    return head + DESCRIBE_RULES.lstrip("\n") + "\nVocabulary:\n" + tail + json.dumps(
        vocabulary, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


# ------------------------------------------------------------------ response schema

SCHEMA_STYLES = ("compact", "flat")


def _genre_names() -> list[str]:
    return sorted(set(vocab.MOVIE_GENRES.values()) | set(vocab.TV_GENRES.values()))


def _places() -> list[str]:
    return sorted(known_languages()) + sorted(known_countries())


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False, "properties": properties,
            "required": sorted(properties)}


def theme_schemas(style: str = "compact", library: bool = False) -> dict[str, Any]:
    """compact: one strict object per strategy (anyOf), each with only its own fields.
    flat: one strict object with all 13 compact fields, nullable (for providers without anyOf support)."""
    names = {"type": "array", "items": {"type": "string", "enum": _genre_names()}}
    words = {"type": "array", "items": {"type": "string"}}
    nullable_string = {"type": ["string", "null"]}

    def enum(values, nullable=False):
        if nullable:   # anyOf form: some providers (Anthropic) reject enums on a ["string", "null"] type
            return {"anyOf": [{"type": "string", "enum": list(values)}, {"type": "null"}]}
        return {"type": "string", "enum": list(values)}
    strategies = STRATEGIES + (LIBRARY_STRATEGIES if library else ())
    if style == "flat":
        fields = {"strategy": enum(strategies), "title": nullable_string, "genres": names,
                  "exclude_genres": names, "keywords": words, "place": enum(_places(), True),
                  "era": nullable_string, "mode": enum(MODES, True), "recipe": enum(MENU, True),
                  "variant": nullable_string, "person": nullable_string,
                  "role": enum(("director", "actor"), True), "seed": nullable_string}
        if library:
            fields["description"] = nullable_string
        return _object(fields)
    describe = [_object({"strategy": enum(["describe"]), "title": {"type": "string"},
                         "description": {"type": "string"}, "genres": names, "exclude_genres": names,
                         "place": enum(sorted(known_languages()), True), "era": nullable_string,
                         "mode": enum(DESCRIBE_MODES, True)})] if library else []
    return {"anyOf": [
        _object({"strategy": enum(["discover"]), "title": {"type": "string"}, "genres": names,
                 "exclude_genres": names, "keywords": words, "place": enum(_places(), True),
                 "era": nullable_string, "mode": enum(MODES, True)}),
        _object({"strategy": enum(["library"]), "recipe": enum(MENU), "variant": nullable_string}),
        _object({"strategy": enum(["person"]), "person": {"type": "string"}, "role": enum(("director", "actor"))}),
        _object({"strategy": enum(["more_like"]), "seed": {"type": "string"}}),
        *describe,
    ]}


def response_schema(row_refs: Sequence[str], style: str = "compact", library: bool = False) -> dict[str, Any]:
    return _object({"rows": {"type": "array", "items": _object({
        "row": {"type": "string", "enum": list(row_refs)},
        "themes": {"type": "array", "items": theme_schemas(style, library)}})}})


# ------------------------------------------------------------------ user payload

def _strength(weight: float) -> str:
    return "strong" if weight >= 0.6 else "moderate" if weight >= 0.3 else "mild"


def _relative(score: float, top: float) -> str:
    ratio = abs(score) / top if top else 0.0
    return "strong" if ratio >= 0.75 else "moderate" if ratio >= 0.4 else "mild"


def _theme_facets(context: Mapping[str, Any] | None, horizon: str, category: str, sign: str) -> list[dict[str, Any]]:
    """Rows of Agent 1's ``TrackerSignals.theme_context()`` (schema_version 1); [] when absent or malformed."""
    try:
        rows = context["preferences"][horizon][category][sign]
        return [r for r in rows if isinstance(r, Mapping) and isinstance(r.get("score"), (int, float))]
    except (KeyError, TypeError):
        return []


def _genre_labels(rows: list[dict[str, Any]], media_type: MediaType, limit: int) -> list[tuple[str, float]]:
    names, out = vocab.genre_names(media_type), []
    for r in rows:
        kind, _, gid = str(r.get("key", "")).partition("/")
        if kind == media_type.value and gid.isdigit() and int(gid) in names and int(gid) not in vocab.noise_genres(media_type):
            out.append((names[int(gid)], float(r["score"])))
    return out[:limit]


def _tracker_section(context: Mapping[str, Any] | None, likes: dict, dislikes: dict, recent: dict) -> None:
    """Project recent and long-term facets onto Curata's vocabulary."""
    if not context or context.get("schema_version") != 1:
        return
    for m, key in ((MOVIE, "movie_genres"), (SERIES, "series_genres")):
        if key not in likes:
            rows = _genre_labels(_theme_facets(context, "long_term", "genres", "positive"), m, 5)
            if rows:
                top = max(abs(s) for _, s in rows)
                likes[key] = [{"name": n, "strength": _relative(s, top)} for n, s in rows]
        rows = _genre_labels(_theme_facets(context, "long_term", "genres", "negative"), m, 3)
        if rows and key not in dislikes:
            dislikes[key] = [n for n, _ in rows]
        if m.value not in recent:
            rows = _genre_labels(_theme_facets(context, "recent", "genres", "positive"), m, 3)
            if rows:
                recent[m.value] = [n for n, _ in rows]
    countries = [r for r in _theme_facets(context, "long_term", "countries", "positive")
                 if r.get("key") in known_countries()][:3]
    if countries:
        top = max(abs(r["score"]) for r in countries)
        likes["countries"] = [{"code": r["key"], "strength": _relative(r["score"], top)} for r in countries]


def preferences(signals: PreferenceSignals, privacy: PrivacyConfig,
                theme_context: Mapping[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, RecentInterest]]:
    """Bucketed, id-free summary. Returns (payload section, title refs).

    ``likes`` and ``dislikes`` are soft (inferred). ``avoid`` holds only explicit avoid lists, which
    validation also enforces in code.
    """
    level = privacy.effective_level            # P12 ceiling: watched titles never leave the host
    if level == "minimal":
        return {}, {}
    likes: dict[str, Any] = {}
    for m, key in ((MOVIE, "movie_genres"), (SERIES, "series_genres")):
        names = vocab.genre_names(m)
        ranked = sorted(((w, g) for (t, g), w in signals.genre_affinity.items() if t is m and w > 0 and g in names),
                        key=lambda x: (-x[0], x[1]))[:5]
        if ranked:
            likes[key] = [{"name": names[g], "strength": _strength(w)} for w, g in ranked]
    languages = sorted(((w, c) for c, w in signals.language_affinity.items() if w > 0 and c in known_languages()),
                       key=lambda x: (-x[0], x[1]))[:3]
    if languages:
        likes["languages"] = [{"code": c, "strength": _strength(w)} for w, c in languages]
    decades = sorted(((w, d) for d, w in signals.decade_affinity.items() if w > 0), key=lambda x: (-x[0], x[1]))[:3]
    if decades:
        likes["decades"] = [{"decade": d, "strength": _strength(w)} for w, d in decades]
    avoid: dict[str, Any] = {}
    dislikes: dict[str, Any] = {}
    for m, key in ((MOVIE, "movie_genres"), (SERIES, "series_genres")):
        names = vocab.genre_names(m)
        explicit = signals.avoided_genres(m)
        if explicit:
            avoid[key] = sorted(names[g] for g in explicit if g in names)
        soft = {g for (t, g), w in signals.genre_affinity.items() if t is m and w <= -0.5} - explicit
        if soft:
            dislikes[key] = sorted(names[g] for g in soft if g in names)
    if signals.avoid_languages:
        avoid["languages"] = sorted(set(signals.avoid_languages) & known_languages().keys())[:10]
    recent_genres: dict[str, list[str]] = {}
    for m in (MOVIE, SERIES):
        names = vocab.genre_names(m)
        totals: dict[int, float] = {}
        for r in signals.recent:
            if r.key.media_type is m:
                for g in r.genres:
                    if g in names and g not in vocab.noise_genres(m):
                        totals[g] = totals.get(g, 0.0) + r.weight
        top = sorted(totals.items(), key=lambda x: (-x[1], x[0]))[:3]
        if top:
            recent_genres[m.value] = [names[g] for g, _ in top]
    _tracker_section(theme_context, likes, dislikes, recent_genres)
    section: dict[str, Any] = {}
    for name, value in (("likes", likes), ("dislikes", dislikes), ("avoid", avoid),
                        ("recent_interest_genres", recent_genres)):
        if value:
            section[name] = value
    return section, {}


def build_payload(request: PlanRequest, privacy: PrivacyConfig, *, lean: int = 0) -> tuple[dict[str, Any], dict]:
    """``lean`` > 0 progressively drops optional context to fit the input token cap."""
    instructions = privacy.send_instructions
    private = request.private_titles or PrivateTitles(request.signals)
    group: dict[str, Any] = {"discovery": round(request.group_discovery, 2)}
    if instructions and request.group_instruction and private.permits(request.group_instruction):
        group["instruction"] = clean_text(request.group_instruction, 500 if lean < 3 else 200)
    rows = []
    for r in request.rows:
        row: dict[str, Any] = {"ref": r.ref, "type": r.media_type.value, "mode": r.mode,
                               "discovery": round(r.discovery, 2)}
        if instructions and r.instruction and private.permits(r.instruction):
            row["instruction"] = clean_text(r.instruction, 300 if lean < 3 else 120)
        constraints = r.constraints.external(r.media_type)
        if constraints:
            row["constraints"] = constraints
        if r.generic_allowed is None or r.generic_allowed:
            row["generic_ok"] = True
        rows.append(row)
    homepage = [{"type": t, "title": clean_text(title, 80)} for t, title in request.homepage if private.permits(title)]
    recent = [clean_text(t, 80) for t in request.recent_themes if private.permits(t)]
    payload: dict[str, Any] = {
        "date": request.today.isoformat(), "themes_per_row": request.themes_per_row, "group": group, "rows": rows,
        "homepage": homepage[: (24, 12, 6, 0)[min(lean, 3)]], "recent_themes": recent[: (18, 10, 5, 3)[min(lean, 3)]],
    }
    prefs, refs = preferences(request.signals, privacy, request.theme_context)
    if prefs:
        payload["preferences"] = prefs
    return payload, refs


def build_prompt(request: PlanRequest, privacy: PrivacyConfig, *, max_input_tokens: int,
                 structured: bool = True, schema_style: str = "compact") -> BuiltPrompt:
    system = system_message(request.today, request.library)
    refs = [r.ref for r in request.rows]
    schema = response_schema(refs, schema_style, request.library)
    trimmed: list[str] = []
    for lean in range(4):
        payload, title_refs = build_payload(request, privacy, lean=lean)
        user = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if not structured:
            user += "\n\nRespond with one JSON object matching this JSON Schema:\n" + json.dumps(schema, sort_keys=True)
        tokens = estimate_tokens(system) + estimate_tokens(user)
        if tokens <= max_input_tokens:
            return BuiltPrompt([{"role": "system", "content": system}, {"role": "user", "content": user}],
                               payload, schema, title_refs, trimmed, tokens, prompt_version(request.library))
        trimmed.append(f"lean{lean + 1}")
    raise PromptTooLarge(f"prompt needs ~{tokens} tokens, cap is {max_input_tokens}")
