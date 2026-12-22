"""Described themes (P12.1): a written description plus hard facets, answered by the hybrid engine.

A described theme sits between what someone *wrote* (the owner's shelf instruction today; an AI-proposed theme in
P12.2) and the existing retrieval:

* the description is embedded **on the host** by the library's own query model (bge-base) and searched in the
  discovery library; TMDB only hydrates and filters the titles found, exactly as for every semantic shelf;
* hard facets (genres to include or exclude, language, release years, hidden gems, rating floor) become filters;
* every title must pass the same calibrated evidence floor as the editorial concepts (coherence.query_floor), so a
  shelf may come out shorter but never drifts from what was asked;
* the planner uses one only when the library holds enough titles for it (coherence.query_supply).

:func:`compile_instruction` is the deterministic reader: no generative model, no network, nothing leaves the host,
no cost. It accepts a request only when it can name the shelf truthfully in the owner's own words; anything it
cannot enforce (streaming availability, content severity) is reported in ``notes``, never silently promised.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Mapping

from ..filters import Filters, all_of, any_of
from ..model import MediaType
from ..ranking import RankProfile
from ..recipes import CatalogRecipe, VariantPlan, _floor, _noise
from ..tmdb import SourceQuery
from ..vocab import genre_names
from .concepts import GEMS, LANG_ADJ
from .hybrid import LABEL, current

MAX_QUERY = 200          # characters embedded (the owner's description, cleaned)
MAX_TITLE_WORDS = 8
MAX_TITLE_CHARS = 60
MIN_DESCRIPTIVE = 1      # content words beyond genres, languages and format words; otherwise a composed theme fits

LEAD_INS = re.compile(r"^(?:please\s+)?(?:(?:show|give|find|get)\s+me|i\s+(?:want|would like|'d like|like|love)|"
                      r"we\s+(?:want|like)|something\s+like|some|a\s+shelf\s+(?:of|with|for)|shelf\s+(?:of|for)|"
                      r"a\s+row\s+of|more|lots of)\s+", re.I)
FORMAT = {"movies": "Movies", "movie": "Movies", "films": "Movies", "film": "Movies", "series": "Series",
          "shows": "Series", "show": "Series", "tv": "Series", "dramas": "Dramas", "drama": "Dramas"}
STOP = frozenset("""a an the and or of with about for from in on at to by that which who are is be some any more
    shelf row shelves rows please me i we want like love show give find get titles title stuff things something
    anything good great movies movie films film series shows tv set where whose their its it this these those
    lots very really just mostly mainly kind kinds type types sort only exclusively nothing but""".split())
GEM_WORDS = ("hidden gems", "hidden gem", "underrated", "lesser-known", "lesser known", "under the radar",
             "overlooked", "underseen", "under-seen")
ACCLAIM_WORDS = ("highly rated", "highly-rated", "top rated", "top-rated", "best rated", "well rated", "acclaimed")
RECENT_WORDS = ("recent", "new", "newer", "latest", "modern")
CLASSIC_WORDS = ("classic", "classics", "old", "older", "vintage")
UNENFORCEABLE = {"netflix", "hulu", "disney+", "prime video", "max", "hbo", "apple tv", "paramount+", "peacock",
                 "crunchyroll", "streaming", "free", "4k"}
SUBJECT = re.compile(r"\b(?:about|set in|set during|where|featuring|following|starring)\b[^,.;:!?()]*", re.I)
ERA_PHRASE = re.compile(r"(?:\b(?:from|in|of|during)\s+)?(?<![\w-])(?:the\s+)?(?:(?:19|20)\d0s|'?\d0s)(?![a-z])|"
                        r"\b(?:before|since|after|until|from)\s+(?:19|20)\d\d\b", re.I)
AVAILABILITY = re.compile(r"\b(?:(?:streaming|available|watchable)\s+)?(?:on|in|from)?\s*(?:netflix|hulu|disney\+|"
                          r"disney plus|prime video|amazon prime|max|hbo|apple tv\+?|paramount\+|peacock|"
                          r"crunchyroll)\b|\b(?:streaming|free to watch|in 4k)\b", re.I)
SEVERITY = ("gore", "gory", "graphic", "jump scares", "violence", "violent", "nudity", "sex", "swearing")


@dataclass
class Reading:
    """What a written instruction says, in engine terms (``params`` is None when it cannot become a shelf)."""
    params: dict[str, Any] | None
    reason: str = ""
    notes: list[str] = field(default_factory=list)
    recipe: str = "described"         # "composed" when the instruction names only genres, language, years or a mode


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z][a-z'\-]*", text.casefold())


def _cut_negations(text: str) -> tuple[str, list[str]]:
    """Remove "no gore", "without romance", "nothing before 1990" from the text that is embedded: an embedding of
    "no gore" is close to gore. Returns the kept text and the removed phrases."""
    from ..ai.builder import NEGATORS
    removed: list[str] = []
    neg = "|".join(sorted((re.escape(n) for n in NEGATORS if n not in ("a", "an")), key=len, reverse=True))
    pattern = re.compile(r"(?:(?<=^)|(?<=[\s,;(]))(?:but\s+|and\s+)?(?:" + neg + r")\b[^,.;:!?()]*", re.I)

    def cut(m):
        removed.append(m.group(0).strip())
        return " "
    return pattern.sub(cut, text), removed


def compile_instruction(text: str, media_type: MediaType, *, today: date | None = None) -> Reading:
    """A written shelf instruction -> ``described`` recipe params, deterministically (P12.1)."""
    from ..ai.builder import LANGUAGE_WORDS, _eras, _genre_reading, _has
    today = today or date.today()
    raw = " ".join(str(text or "").split())
    if not raw:
        return Reading(None, "empty instruction")
    low = raw.casefold()
    notes: list[str] = []
    params: dict[str, Any] = {}
    # genres: mentioned ones (valid for this medium) become an any-of filter; negated ones are excluded
    found, excluded, excluded_words, mentioned = _genre_reading(SUBJECT.sub(" ", low))
    from ..ai.builder import GENRE_WORDS
    names = genre_names(media_type)
    # a genre word with no genre for this medium ("romance" or "thrillers" for series) is searched, not filtered
    unmapped = {w for _pos, word in mentioned if not set(GENRE_WORDS.get(word, ())) & set(names) for w in word.split()}
    anime = _has(low, "anime") and not any(w == "anime" for w in excluded_words)
    params["genres_any"] = sorted(g for g in found if g in names)
    params["genres_none"] = sorted(g for g in excluded if g in names)
    # language: a named, non-negated nationality restricts the language ("British" is a country, not a language)
    for word, (code, _country) in LANGUAGE_WORDS.items():
        m = re.search(r"(?<![a-z])" + word + r"(?![a-z])", low)
        if m and code != "en":
            from ..ai.builder import _negated
            if _negated(low, m.start()):
                params.setdefault("languages_none", []).append(code)
            elif "lang" not in params:
                params["lang"] = code
    if anime:
        if params.get("lang") not in (None, "ja"):
            return Reading(None, "anime in a non-Japanese language is not a supported combination")
        params["lang"], params["anime"] = "ja", True
        params["genres_any"] = sorted(set(params["genres_any"]) - {16})
        params["genres_all"] = [16]
    # release years ("from the 90s", "before 2000", "nothing after 1989")
    years: dict[str, Any] = {}
    _eras(low, years, [], hard=True)
    if years.get("year_from"):
        params["date_min"] = f"{years['year_from']}-01-01"
    if years.get("year_to"):
        params["date_max"] = f"{years['year_to']}-12-31"
    if not years and _has(low, *RECENT_WORDS):
        params["date_min"] = f"{today.year - 3}-01-01"
    elif not years and _has(low, *CLASSIC_WORDS):
        params["date_max"] = f"{today.year - 20}-12-31"
    if _has(low, *GEM_WORDS):
        params["gems"] = True
    elif _has(low, *ACCLAIM_WORDS):
        params["rating_min"] = 7.5
    # what cannot be enforced is said, not promised
    for word in sorted(UNENFORCEABLE):
        if _has(low, word):
            notes.append(f"Not enforced: {word} (availability is not known to the discovery library).")
            break
    kept, removed = _cut_negations(raw)
    for phrase in removed:
        if any(s in phrase.casefold() for s in SEVERITY):
            notes.append(f"Not enforced: \"{phrase}\" (content intensity is not a reliable filter); the phrase is "
                         "left out of the search, so it is not sought either.")
    # the embedded description: the owner's words without lead-ins, negations, years and mode words
    query = LEAD_INS.sub("", kept.strip(" ,.;:"))
    query = AVAILABILITY.sub(" ", ERA_PHRASE.sub(" ", query))
    for w in (*GEM_WORDS, *ACCLAIM_WORDS):
        query = re.sub(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", " ", query, flags=re.I)
    query = " ".join(query.replace(" ,", ",").split()).strip(" ,.;:-")
    if not query:
        return _composed(params, media_type, notes)
    subject = {w for m in SUBJECT.finditer(query) for w in _words(m.group(0))[1:]}   # "about family" is a subject
    descriptive = [w for w in _words(query) if w not in STOP and w not in FORMAT
                   and (w in subject or w.rstrip("s") in {u.rstrip("s") for u in unmapped} or not any(w.rstrip("s") == g.rstrip("s") for g in _genre_vocab()))
                   and w not in LANGUAGE_WORDS and w not in RECENT_WORDS and w not in CLASSIC_WORDS]
    if len(descriptive) < MIN_DESCRIPTIVE:
        return _composed(params, media_type, notes)
    other = r"(?:movies?|films?)" if media_type is MediaType.SERIES else r"(?:series|shows?|tv)"
    query = re.sub(r"(?<![a-z])" + other + r"(?![a-z])", "series" if media_type is MediaType.SERIES else "movies",
                   query, flags=re.I)                     # the shelf's medium decides; the description stays
    params["q"] = query[:MAX_QUERY]
    title = _title(query, media_type, params)
    if title is None:
        return Reading(None, "too long to name a shelf in the owner's own words (AI planning can name it)", notes)
    params["title"] = title
    params["notes"] = notes[:3]
    return Reading({k: v for k, v in params.items() if v not in (None, [], "")}, "", notes)


def _composed(params: Mapping[str, Any], media_type: MediaType, notes: list[str]) -> Reading:
    """An instruction that names only facets ("Korean thrillers", "90s comedies") is a composed theme: TMDB discover
    with the same facets and the composed recipe's literal title. Nothing semantic is needed or claimed."""
    from ..composed import canonical, compose_title
    if not (params.get("genres_any") or params.get("genres_all") or params.get("lang") or params.get("date_min")
            or params.get("date_max")):
        return Reading(None, "nothing in the instruction can be searched for or filtered on", notes, "composed")
    mode = "gems" if params.get("gems") else "acclaimed" if params.get("rating_min") else "balanced"
    out = canonical({"mode": mode, "genres_all": params.get("genres_all"), "genres_any": params.get("genres_any"),
                     "genres_none": params.get("genres_none"), "language": params.get("lang"),
                     "languages_none": params.get("languages_none"),
                     "year_from": int(params["date_min"][:4]) if params.get("date_min") else None,
                     "year_to": int(params["date_max"][:4]) if params.get("date_max") else None})
    out["title"] = compose_title(out, media_type)
    return Reading(out, "", notes, "composed")


def _genre_vocab() -> frozenset[str]:
    from ..ai.builder import GENRE_WORDS
    return frozenset(w for k in GENRE_WORDS for w in k.split())


def _title(query: str, media_type: MediaType, params: Mapping[str, Any]) -> str | None:
    """The owner's own phrase as a shelf name: short, without claims, with the right media noun. A long description
    is named by its leading clause ("Strangers stuck together in one place who slowly stop trusting each other" ->
    "Strangers Stuck Together in One Place"): the owner's words, promising no more than the description."""
    if re.search(r"https?:|www\.|\d{5,}", query):
        return None
    if len(query.split()) > MAX_TITLE_WORDS or len(query) > MAX_TITLE_CHARS:
        lead = re.split(r"\s+(?:who|that|which|where|when|while|whose)\s+|,\s*", query, maxsplit=1)[0]
        if lead == query or len(lead.split()) < 2:
            return None
        query = lead
    words = query.replace(",", " ").split()
    if not words or len(words) > MAX_TITLE_WORDS or len(query) > MAX_TITLE_CHARS:
        return None
    noun = "Movies" if media_type is MediaType.MOVIE else "Series"
    out = []
    for w in words:
        key = w.casefold()
        if key in ("movies", "movie", "films", "film", "series", "shows", "show", "tv"):
            w, key = noun, noun.casefold()
        small = key in ("of", "and", "or", "in", "the", "with", "a", "an", "about", "for", "to", "on", "at") and out
        out.append(w if (w.isupper() and len(w) > 1) or any(c.isupper() for c in w[1:])
                   else key if small else "-".join(x[:1].upper() + x[1:] for x in key.split("-")))
    title = " ".join(out)
    if params.get("lang") and not params.get("anime"):
        adjective = LANG_ADJ.get(params["lang"])
        if adjective is None:
            return None
        if adjective.split("-")[0] not in title:
            title = f"{adjective} {title}"       # a language filter is always named (it is true: it filters)
    if params.get("anime") and "anime" not in title.casefold():
        title = f"{title} in Anime"              # so is the anime format
    if params.get("gems"):
        title = f"Underrated {title}"
    elif params.get("rating_min"):
        title = f"Highly Rated {title}"
    if params.get("date_min") and params.get("date_max"):
        lo, hi = int(params["date_min"][:4]), int(params["date_max"][:4])
        if hi - lo == 9 and lo % 10 == 0:
            title = f"{title} of the {lo}s"
        else:
            title = f"{title} ({lo}–{hi})"
    elif params.get("date_min") and int(params["date_min"][:4]) < date.today().year - 3:
        title = f"{title} Since {params['date_min'][:4]}"
    elif params.get("date_max") and int(params["date_max"][:4]) < date.today().year - 20:
        title = f"{title} Before {int(params['date_max'][:4]) + 1}"
    return title if len(title) <= MAX_TITLE_CHARS + 16 else None


class DescribedTheme(CatalogRecipe):
    """A shelf for a written description (P12.1). Never proposed by enumeration: only an instruction (or, later, a
    validated AI theme) creates one, and only while a library session is active."""
    id = "described"
    description = "A written description retrieved semantically from the discovery library, with hard facets."
    requires_library = True

    def variants(self, media_type, signals, today):
        return []

    def facets(self, params, media_type):
        facets = {f"described:{str(params.get('q', '')).casefold()[:80]}"}
        facets |= {f"genre:{g}" for g in params.get("genres_all") or ()}
        facets |= {f"genre:{g}" for g in params.get("genres_any") or ()}
        if params.get("lang"):
            facets.add(f"lang:{params['lang']}")
        if params.get("anime"):
            facets.add("anime")
        return frozenset(facets)

    def build(self, params, ctx):
        q = str(params.get("q") or "").strip()
        title = str(params.get("title") or "").strip()
        if not q or not title or current() is None:
            return None
        m = ctx.media_type
        movie = m is MediaType.MOVIE
        names = genre_names(m)
        required = tuple(int(g) for g in params.get("genres_all") or () if int(g) in names)
        optional = tuple(int(g) for g in params.get("genres_any") or () if int(g) in names)
        none = frozenset(int(g) for g in params.get("genres_none") or ()) - set(required) - set(optional)
        votes_min, votes_max, rating_min = _floor(m, 100, 40), None, 6.3
        if params.get("gems"):
            votes_min, votes_max, rating_min = GEMS["movie" if movie else "series"]
        elif params.get("rating_min"):
            rating_min = max(rating_min, float(params["rating_min"]))
        lang = params.get("lang")
        f = _noise(m) & Filters(genres=all_of(*required) + (any_of(*optional) if optional else ()),
                                genres_none=none, votes_min=votes_min, votes_max=votes_max, rating_min=rating_min,
                                date_min=params.get("date_min"), date_max=params.get("date_max"),
                                languages=frozenset({lang}) if lang else frozenset(),
                                languages_none=frozenset(params.get("languages_none") or ()))
        only = (("only", f"lang:{lang}"),) if lang and not params.get("anime") else \
            (("only", "anime"),) if params.get("anime") else ()
        years = _years(params)
        if years != (None, None):       # P12: release years are applied in the library too, not only at hydration
            only += (("years", f"{years[0] or ''}-{years[1] or ''}"),)
        source = SourceQuery("semantic", m, params=(("mode", "text"), ("k", "200"), ("q", q), *only),
                             weight=1.0, label=LABEL)
        return VariantPlan(
            title=title, sources=(source,), filters=f, min_items=8, required_labels=frozenset({LABEL}),
            rank=RankProfile(quality=0.3, confidence=0.1, popularity=0.05, novelty=0.05, relevance=0.45,
                             affinity=0.05, temperature=0.04, diversity=0.25, genre_cap=1.0, language_cap=0.6),
            explanation=f"Described theme: library retrieval for {q!r}; hard filters genres {list(required)} "
                        f"any of {list(optional)}, none of {sorted(none)}"
                        f"{', language ' + lang if lang else ''}; votes and rating floors.",
        )


def _years(params: Mapping[str, Any]) -> tuple[int | None, int | None]:
    low = int(str(params["date_min"])[:4]) if params.get("date_min") else None
    high = int(str(params["date_max"])[:4]) if params.get("date_max") else None
    return low, high


def attribute(params: Mapping[str, Any]) -> dict[str, Any]:
    """The library-side attribute of a described theme (for query_floor, query_supply and the pool prefilter)."""
    out: dict[str, Any] = {}
    if params.get("anime"):
        out["anime"] = True
    elif params.get("lang"):
        out["lang"] = params["lang"]
    years = _years(params)
    if years != (None, None):
        out["years"] = years
    return out


from ..recipes import LIBRARY as _LIBRARY  # noqa: E402

_LIBRARY[DescribedTheme.id] = DescribedTheme()


# ------------------------------------------------------------------ P12.7 local-first routing

ROUTE_CONFIDENCE = 0.59     # best library match for the description (P12.6: readings that worked 0.606-0.688;
                            # "shows like Severance but less corporate" 0.572)
_REFERENCE = re.compile(r"\b(?:like|similar to|in the style of|reminds? (?:me|us) of|such as)\s+(?:the\s+)?[A-Z0-9]")


def instruction_route(text: str, media_type: MediaType, session=None) -> tuple[str, str]:
    """("local" | "ai", why). Clear instructions the library answers confidently stay with the local reading;
    vague, occasion-based or title-referencing requests, and weak library matches, go to the AI planner."""
    from ..ai.builder import clear_instruction
    from ..coherence import query_hits, query_supply
    from ..strategist import MIN_SUPPLY
    reading = compile_instruction(text, media_type)
    if reading.params is None:
        return "ai", f"not readable locally ({reading.reason})"
    if not clear_instruction(text):
        return "ai", "vague or occasion-based request"
    if _REFERENCE.search(" ".join(str(text).split())):
        return "ai", "refers to a title"
    if reading.recipe == "composed":
        return "local", "genres, languages or years only"
    if session is None:
        return "ai", "no discovery library to read it with"
    media = "movie" if media_type is MediaType.MOVIE else "tv"
    supply = query_supply(session, reading.params["q"], media, attribute(reading.params))
    if supply < MIN_SUPPLY:
        return "ai", f"the library holds too few matching titles ({supply})"
    hits = query_hits(session, reading.params["q"], media)
    top = float(hits[0].score) if hits else 0.0
    if top < ROUTE_CONFIDENCE:
        return "ai", f"weak library match ({top:.2f})"
    return "local", f"library match {top:.2f}, {supply} titles"
