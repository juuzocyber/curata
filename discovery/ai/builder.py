"""Build with AI: a natural-language description -> an editable configuration proposal (P7.10).

This is the engine side of the dashboard's "Build with AI" mode. It is distinct from the theme planner:
the planner chooses *themes* for configured shelves at each rotation; the builder proposes the
*configuration* once, for the owner to review, edit and confirm in the Studio.

Contract (``dashboard/proposals.py build_proposal``): ``proposer(prompt, context) -> dict`` with only
``name``, ``media``, ``count``, ``settings``, ``choices``, ``mode``, ``recipe``, ``pool``, ``notes``.
Studio review can also return ``review`` (requested settings and caveats) and ``suggestions``
(independent opt-in changes).
``settings`` keys come from the dashboard's PROPOSAL_SETTINGS, ``choices`` are Guided choices
(discovery.guided), ``notes`` (at most 3) explain assumptions and anything unsupported. Whether AI keeps
planning themes afterwards ("evolve") or the shelves continue with standard discovery ("build") is the
dashboard's ``usage`` field, not the proposer's.

Two interpreters, one output:

* **Deterministic** (always available, no network, no cost): a vocabulary-based reading of shelf count,
  media, schedule, personalization, balance, interests (TMDB genres), strategy preferences, themed
  scope and unsupported requests.
* **AI** (optional): one request through the existing OpenRouter client, only when the AI runtime is
  *active* (operator gates, credential, TMDB permission, budget) or a test transport is injected. The
  request carries the description and a fixed vocabulary only: no tracker history, watchlist, ids or
  credentials. Its answer is validated against the same allowed fields; anything else is dropped with a
  note, and the deterministic reading fills the gaps.

``illustrative_themes(...)`` gives example shelf names for a proposal from the strategy planner, offline:
no provider request, labelled as examples.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from typing import Any, Mapping, Sequence

from .. import vocab
from ..model import MediaType
from ..signals import PreferenceSignals
from ..strategist import GroupIntent, STRATEGY_PREFERENCES, Taste, ideas, interest_taste

M, S = MediaType.MOVIE, MediaType.SERIES
FORMAT = "curata.build-proposal/1"
KEYS = ("name", "media", "count", "settings", "choices", "mode", "recipe", "pool", "notes", "instruction", "instructions")
MAX_INSTRUCTION = 200       # P12.3: one shelf instruction (the Studio field allows 1200; a proposal stays short)
SETTINGS = ("intent", "balance", "source", "hours", "policy", "behavior", "rotate_names", "genres", "fixed_interests",
            "language", "country", "year_from", "year_to", "runtime_min", "runtime_max", "exclude_watched", "rating",
            "rating_max", "strategy_preferences", "exclude_genres")
CHOICES = {"discovery": ("standard", "personalized", "ai"), "balance": ("familiar", "balanced", "exploratory"),
           "rotation": ("new_themes", "fixed_themes", "none"), "ai_freedom": ("focused", "balanced", "adventurous")}
SHELF_MODES = ("dynamic", "guided", "fixed", "pool", "seed")
MAX_NOTES = 3
MAX_NOTE_LENGTH = 200
MAX_GENRES = 12
MAX_REVIEW_NOTES = 4
MAX_REVIEW_REQUESTS = 12
MAX_REVIEW_TEXT = 120
GENRE_LIMIT_NOTE = "Only the first 12 supported genre exclusions fit in this proposal."
FAMILY_SAFETY_NOTE = "Genre filters cannot guarantee that titles are appropriate for children."
FAMILY_WORDS = {"family", "kids", "children"}
STRATEGY_LABELS = {"watched": "similar to titles you watched", "genres": "centered on a genre",
                   "creators": "focused on actors or directors", "hidden_gems": "featuring hidden gems",
                   "exploration": "exploring unfamiliar themes"}

NUMBERS = {w: i for i, w in enumerate(("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
                                       "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen"))}
COUNT_LAYOUT = r"\s+(?:(?:movie|film|series|tv)\s+)?(?:shelves|shelf|rows|catalogs)\b"
# Interest vocabulary -> TMDB genre ids (movie and series ids where they differ).
GENRE_WORDS = {
    "science fiction": (878, 10765), "sci-fi": (878, 10765), "scifi": (878, 10765), "sci fi": (878, 10765),
    "thriller": (53,), "psychological thriller": (53,), "mystery": (9648,), "mysteries": (9648,),
    "crime": (80,), "horror": (27,), "comedy": (35,), "comedies": (35,), "romance": (10749,), "romantic": (10749,),
    "rom-com": (35, 10749), "drama": (18,), "dramas": (18,), "documentary": (99,), "documentaries": (99,),
    "fantasy": (14, 10765), "animation": (16,), "animated": (16,), "anime": (16,), "western": (37,), "westerns": (37,),
    "war": (10752, 10768), "historical": (36,), "history films": (36,), "history movies": (36,),
    "history series": (10768,), "period dramas": (36, 18), "action": (28, 10759), "adventure": (12, 10759),
    "family": (10751,), "music": (10402,), "musicals": (10402,),
    # P8: words the live validation showed owners use for exclusions ("nothing for kids", "not reality TV")
    "kids": (10762,), "children": (10762,), "reality tv": (10764,),
    "reality shows": (10764,), "reality series": (10764,), "talk shows": (10767,),
}
LANGUAGE_WORDS = {"korean": ("ko", "KR"), "japanese": ("ja", "JP"), "french": ("fr", "FR"), "spanish": ("es", "ES"),
                  "italian": ("it", "IT"), "german": ("de", "DE"), "indian": ("hi", "IN"), "hindi": ("hi", "IN"),
                  "danish": ("da", "DK"), "swedish": ("sv", "SE"), "british": ("en", "GB"), "chinese": ("zh", "CN")}
PROVIDERS = ("netflix", "hulu", "disney+", "disney plus", "prime video", "amazon prime", "max", "hbo", "apple tv",
             "paramount+", "peacock", "crunchyroll")
MOODS = ("cozy", "cosy", "feel-good", "feel good", "uplifting", "dark", "gritty", "wholesome", "comforting", "chill")
CONTENT_SEVERITY = {"gore", "gory", "scary", "graphic", "jump scares", "violent", "violence"}


class ProposalError(ValueError):
    pass


# ------------------------------------------------------------------ deterministic interpreter

def _has(text: str, *phrases: str) -> bool:
    return any(re.search(r"(?<![a-z])" + re.escape(p) + r"(?![a-z])", text) for p in phrases)


NEGATORS = ("no", "not", "without", "avoid", "avoiding", "except", "excluding", "exclude", "skip", "nothing", "never",
             "minus", "hate", "dislike", "zero", "none", "don't want", "do not want", "don't like", "no more")
SOFTENERS = ("some", "including", "include", "occasionally", "sometimes", "a few", "now and then", "also", "plus",
             "mix", "mixed", "mixing", "such as", "like")
WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "an": 1, "a": 1}


def _negated(text: str, start: int) -> bool:
    """A genre word is negated by a negator among the three preceding words of the same clause."""
    clause = re.split(r"[.;:!?]|\bbut\b|\bonly\b", text[:start])[-1]
    window = " ".join(clause.split()[-3:])
    return any(re.search(r"(?<![a-z'])" + re.escape(n) + r"(?![a-z'])", window) for n in NEGATORS)


LESS = ("less", "fewer", "not so much", "not as much", "no more", "stop", "don't lean", "do not lean", "without",
        "avoid", "skip", "fewer of")


def _level(text: str, phrases: Sequence[str]) -> str | None:
    """"more" when a strategy is asked for, "less" when the same clause asks for less of it ("lean less on what I
    recently watched"), None when it is not mentioned."""
    for phrase in phrases:
        m = re.search(r"(?<![a-z])" + re.escape(phrase) + r"(?![a-z])", text)
        if m:
            clause = re.split(r"[.;:!?,]|\band\b|\bbut\b", text[:m.start()])[-1]
            return "less" if any(re.search(r"(?<![a-z'])" + re.escape(w) + r"(?![a-z'])", clause) for w in LESS) \
                else "more"
    return None


NOT_EXCLUSIONS = ("personal", "personalized", "personalised", "history", "change", "changes", "longer", "shorter",
                  "more", "less", "made", "before", "after", "earlier", "later", "older", "newer", "too", "same",
                  "automatic", "need", "matter", "problem", "rush", "idea", "limit", "just", "only", "one", "a",
                  "an", "the", "so", "as", "very", "sure", "bad", "but", "normally", "usually", "always")


WATCHED = re.compile(r"(?:already|i've|i have|we've|previously)\s+(?:watched|seen)|(?:haven't|have not|not yet)\s+(?:watched|seen)")
# Release prep: hiding watched titles needs a skip/hide verb ("skip anything I've already watched", "only titles I
# haven't seen"). "More like what I've watched" is a taste signal, not a request to hide anything.
SKIP_WATCHED = re.compile(
    r"\b(?:skip|skipping|hide|hiding|exclude|excluding|remove|removing|without|avoid|avoiding|no|nothing|not|never|"
    r"don't show|do not show|leave out)\b[^.;:!?]{0,40}?(?:already|i've|i have|we've|previously|i)\s+"
    r"(?:already\s+)?(?:watched|seen)\b|\b(?:haven't|have not|not yet|never)\s+(?:watched|seen)\b")


def _taste_text(text: str) -> str:
    """The description without its skip-watched phrases: hiding watched titles says nothing about taste, so it never
    counts as asking for personalization or for more shelves like titles already watched."""
    return SKIP_WATCHED.sub(" ", text)


def _asks_more_watched(text: str) -> bool:
    """Positive evidence for Because-You-Watched shelves outside any skip-watched phrase."""
    return bool(re.search(r"\b(?:watched|watching|seen|recently)\b", _taste_text(text)))


def _except(text: str) -> str:
    """"anything but X" / "other than X" read as "except X" (a "but" otherwise ends the negated clause)."""
    return re.sub(r"\b(?:anything but|anywhere but|anyone but|other than|apart from)\b", "except", text)


def unrecognised_exclusions(text: str) -> list[str]:
    """P8: negated phrases that are neither a genre nor another reading ("nothing supernatural", "no jump scares"),
    so a proposal reports them instead of ignoring them silently."""
    text = _except(text)
    out = []
    for m in re.finditer(r"(?<![a-z'])(?:no|nothing|without|avoid|avoiding|except|excluding|skip|not)\s+"
                         r"((?:[a-z'-]+)(?:\s+[a-z'-]+)?)", text):
        phrase = m.group(1)
        if WATCHED.search(text[m.start():m.start() + 60]):    # "skip anything I've already watched": a setting
            continue
        words = phrase.split()
        if words[0] in ("the", "a", "an") and len(words) > 1:
            pass                              # "except the US": the article starts a real phrase
        elif (words[0] in NOT_EXCLUSIONS and not
              (len(words) > 1 and words[0] in ("too", "very") and words[1] in CONTENT_SEVERITY)) or re.match(r"\d", phrase):
            continue
        if words[0] not in CONTENT_SEVERITY and (_genre_reading(phrase)[0] or _genre_reading(phrase)[1] or any(
                re.search(r"(?<![a-z])" + re.escape(w) + r"s?(?![a-z])", phrase) for w in GENRE_WORDS)):
            continue
        phrase = words[0] if len(words) > 1 and words[1] in ("and", "or", "for", "in", "on", "at", "to", "please",
                                                              "but", "with") else phrase
        out.append(phrase)
    return list(dict.fromkeys(out))


def _join(labels: Sequence[str]) -> str:
    return labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]


def _decade(two: str, full: str | None) -> int:
    if full:
        return int(full)
    n = int(two)
    return 2000 + n if n <= 10 else 1900 + n


def _eras(text: str, settings: dict[str, Any], notes: list, *, hard: bool) -> None:
    """Decades ("the 1980s", "80s"), "before 2000", "since 2010" -> year bounds."""
    years: list[tuple[int, int]] = []
    for m in re.finditer(r"(?<![\w-])(?:the\s+)?(?:((?:19|20)\d0)s|'?(\d0)s)(?![a-z])", text):
        start = _decade(m.group(2) or "0", m.group(1))
        years.append((start, start + 9))
    low = high = None
    for m in re.finditer(r"\b(?:(before|pre-|prior to|older than|until)|(since|after|post-|from))\s*((?:19|20)\d\d)"
                         r"\b(?!s)", text):
        year, upper = int(m.group(3)), m.group(1) is not None
        if _negated(text, m.start()):     # "nothing after 1989" is an upper bound, "nothing before 1980" a lower one
            if upper:
                low = max(low or year, year)
            else:
                high = min(high or year, year)
        elif upper:
            high = min(high or year - 1, year - 1)
        else:
            low = max(low or 0, year + (1 if m.group(2) in ("after", "post-") else 0))
    if years:
        low = min(y[0] for y in years) if low is None else low
        high = max(y[1] for y in years) if high is None else high
    if low is None and high is None:
        return
    if not hard:
        label = f"{low}–{high}" if low and high else f"from {low}" if low else f"before {high + 1}"
        notes.append((1, f"Release years ({label}) are not applied to every shelf; set a year range in Advanced "
                         "to restrict them."))
        return
    if low is not None and 1900 <= low <= date.today().year + 2:
        settings["year_from"] = low
    if high is not None and 1900 <= high <= date.today().year + 2:
        settings["year_to"] = min(high, date.today().year + 2)


_ERA = re.compile(r"(?<![\w-])(?:(?:19|20)\d0s|'?\d0s)(?![a-z])|\b(?:before|since|after|until|from)\s+(?:19|20)\d\d\b")


def _shelf_era(text: str) -> bool:
    """P8 final (Haiku live, n04): "Three shelves: Spanish thrillers, Italian horror from the 70s, and Japanese ghost
    stories" dates one listed shelf, not the group. True when a list after a colon names an era in some items only."""
    m = re.search(r":\s*(.+)$", text)
    items = [i for i in re.split(r",\s*(?:and\s+)?|\s+and\s+", m.group(1)) if i.strip()] if m else []
    dated = [bool(_ERA.search(i)) for i in items]
    return len(items) >= 2 and any(dated) and not all(dated) and not _ERA.search(text[:m.start()])


def _limits(text: str, settings: dict[str, Any]) -> None:
    """Runtime ("under two hours", "less than 100 minutes") and a minimum rating ("rated at least 7")."""
    unit = r"(\d{1,3}|" + "|".join(WORD_NUMBERS) + r")\s*(?:-\s*)?(minutes?|mins?|hours?|hrs?|h)\b"
    for pattern, key in ((r"\b(?:under|less than|shorter than|no longer than|at most|max(?:imum)?|up to)\s+" + unit,
                          "runtime_max"),
                         (r"\b(?:over|more than|longer than|at least)\s+" + unit, "runtime_min")):
        m = re.search(pattern, text)
        if m:
            n = int(m.group(1)) if m.group(1).isdigit() else WORD_NUMBERS[m.group(1)]
            minutes = n * 60 if m.group(2).startswith("h") else n
            # "nothing longer than 45 minutes"; the negator must be in the same phrase (P8 final: "nothing before 1960,
            # at most two hours long" is a maximum, not a minimum)
            phrase = text[:m.start()].rsplit(",", 1)[-1]
            if _negated(phrase, len(phrase)) and "no longer" not in m.group(0):
                key = "runtime_max" if key == "runtime_min" else "runtime_min"
            if 1 <= minutes <= 400:
                settings[key] = minutes
    m = re.search(r"\b(?:rated|rating|ratings|score|scores|scored)\s+(?:of\s+)?(?:at least|above|over|of|>=?)?\s*"
                  r"(\d(?:\.\d)?)(?!\d)", text) or re.search(r"\b(\d(?:\.\d)?)\s*(?:\+|or (?:more|higher|above))\s*"
                                                           r"(?:rated|rating|stars?)?", text)
    if m and 0 < float(m.group(1)) <= 10 and re.search(r"rat|scor|star", text[m.start():m.end() + 8]):
        settings["rating"] = float(m.group(1)) if "." in m.group(1) else int(m.group(1))


def _genre_reading(text: str):
    """(interest ids, excluded ids, excluded labels, mentions) from a normalised description."""
    text = _except(text)
    found: list[int] = []
    excluded: list[int] = []
    excluded_words: list[str] = []
    mentioned: list[tuple[int, str]] = []          # (position, label) in the owner's own words and order
    taken: list[tuple[int, int]] = []
    hits = []
    for word, ids in sorted(GENRE_WORDS.items(), key=lambda kv: -len(kv[0])):
        for hit in re.finditer(r"(?<![a-z])" + re.escape(word) + r"s?(?![a-z])", text):
            if not any(a <= hit.start() < b for a, b in taken):
                taken.append((hit.start(), hit.end()))
                hits.append((hit.start(), hit.end(), word, ids))
    previous_negated_end = None
    for start, end, word, ids in sorted(hits):
        negated = _negated(text, start) or (previous_negated_end is not None
                                            and re.fullmatch(r"[\s,]*(?:and|or|nor|,)?[\s,]*(?:any\s+)?",
                                                             text[previous_negated_end:start]) is not None)
        if negated and word == "horror" and re.search(r"\b(?:gory|graphic|scary)\s+$", text[:start]):
            continue                           # “no gory horror” does not exclude every Horror title
        if negated:
            excluded += [g for g in ids if g not in excluded]
            excluded_words.append(word)
            previous_negated_end = end
            continue
        previous_negated_end = None
        found += [g for g in ids if g not in found]
        mentioned.append((start, word))
    found = [g for g in found if g not in excluded]
    return found, excluded, excluded_words, mentioned


def _genre_ids(context: Mapping[str, Any], media: Sequence[str] | None = None) -> set[int]:
    if context.get("kind") == "shelf":
        media = media if context.get("standalone") and media else [context.get("type")]
    else:
        media = media or context.get("media")
    known = {"movie": vocab.MOVIE_GENRES, "series": vocab.TV_GENRES}
    selected = [kind for kind in (media or ()) if kind in known] or list(known)
    return {genre for kind in selected for genre in known[kind]}


def _genre_exclusion_note(words: Sequence[str], genre_ids: set[int], exclusions: bool) -> str:
    missing = [word for word in dict.fromkeys(words) if not exclusions or genre_ids.isdisjoint(GENRE_WORDS[word])]
    labels = list(dict.fromkeys(LABELS.get(word, word.title()) for word in missing))
    if not labels:
        return ""
    if exclusions:
        return f"Excluding {_join(labels)} is unavailable for the selected media."
    return (f"Excluding {_join(labels)} is not set automatically; "
            f"add {'it' if len(labels) == 1 else 'them'} under Exclude genres in Advanced.")


def _family_horror(context: Mapping[str, Any], media: Sequence[str] | None, requested: Sequence[int],
                   found: Sequence[int], vague: Sequence[str]) -> dict[str, Any] | None:
    if (27 in _genre_ids(context, media) and 27 not in found and 27 not in requested
            and any(_has(phrase, "scary") for phrase in vague)):
        return {"id": "family-horror", "label": "Exclude Horror",
                "reason": "Leave out movies tagged Horror. Other genres can still include scary scenes.",
                "settings": {"exclude_genres": [27]}}
    return None


def _family_request(text: str, mentioned: Sequence[tuple[int, str]]) -> bool:
    if any(word in FAMILY_WORDS for _, word in mentioned):
        return True
    return any(not _negated(text, match.start()) for match in re.finditer(r"\b(?:kid|child)[- ]friendly\b", text))


def interpret(prompt: str, context: Mapping[str, Any], *, tracker_connected: bool = False,
              strategy_preferences: bool = True, exclusions: bool = False,
              review_suggestions: bool = False) -> dict[str, Any]:
    """The deterministic reading of a description (no network). ``exclusions``: emit ``settings.exclude_genres``
    for negated genres ("no horror"); otherwise they are reported in a note (never turned into interests)."""
    text = " ".join(str(prompt).casefold().split())
    group = context.get("kind", "group") == "group"
    out: dict[str, Any] = {}
    settings: dict[str, Any] = {}
    choices: dict[str, str] = {}
    notes: list[tuple[int, str]] = []          # (priority, text): 0 unsupported, 1 ambiguous, 2 assumption

    # shelf count (groups only)
    count = None
    match = re.search(r"\b(\d{1,2})" + COUNT_LAYOUT, text)
    if match:
        count = int(match.group(1))
    else:
        for word, n in NUMBERS.items():
            if re.search(rf"\b{word}" + COUNT_LAYOUT, text):
                count = n
        if count is None and _has(text, "a few shelves", "some shelves", "several shelves"):
            count = 4
            notes.append((1, "“A few shelves” read as 4 shelves; change the count if you prefer."))
    if group and count is not None:
        if not 1 <= count <= 16:
            notes.append((1, f"{count} shelves is outside 1–16; using {max(1, min(16, count))}."))
            count = max(1, min(16, count))
        out["count"] = count

    # media (P8: words inside an exclusion, "not reality TV or talk shows", say nothing about the media wanted)
    wanted = re.sub(r"(?<![a-z'])(?:no|not|nothing|without|avoid|avoiding|except|excluding|skip)\b[^.,;:!?]*", " ",
                    _except(text))
    movies = _has(wanted, "movie", "movies", "film", "films", "cinema")
    series = _has(wanted, "series", "shows", "tv", "television", "anime series")
    if movies and not series:
        out["media"] = ["movie"]
    elif series and not movies:
        out["media"] = ["series"]
    if not group and "media" in out and not context.get("standalone"):
        out.pop("media")                       # a shelf inside a group keeps its media type

    # schedule
    match = re.search(r"every\s+(\d{1,3}|" + "|".join(NUMBERS) + r")\s+(hour|hours|minute|minutes|day|days)", text)
    hours = None
    if match:
        n = int(match.group(1)) if match.group(1).isdigit() else NUMBERS[match.group(1)]
        unit = match.group(2)
        hours = n if unit.startswith("hour") else n / 60 if unit.startswith("minute") else n * 24
    elif _has(text, "hourly", "every hour"):
        hours = 1
    elif _has(text, "twice a day"):
        hours = 12
    elif _has(text, "twice a week"):
        hours = 84
    elif _has(text, "three times a week"):
        hours = 56
    elif _has(text, "daily", "every day", "each day", "once a day"):
        hours = 24
    elif _has(text, "weekly", "every week", "once a week"):
        hours = 168
    static = _has(text, "never change", "don't change", "do not change", "keep them the same", "no automatic changes",
                  "static")
    if hours is not None and (group or context.get("standalone")):
        settings.update(policy="interval", hours=round(hours, 4))
    if static:
        choices["rotation"] = "none"
    elif _has(text, "same themes", "keep the themes", "fixed themes", "keep the names", "same names"):
        choices["rotation"] = "fixed_themes"
    elif hours is not None or _has(text, "refresh", "rotate", "new themes", "change"):
        choices["rotation"] = "new_themes"

    # personalization (tracker use) and discovery balance
    personal = _has(text, "trakt", "viewing history", "watch history", "watching history", "what i watch",
                    "what i've watched", "my history", "my taste", "personalized", "personalised", "for me")
    general = _has(text, "don't use my history", "do not use my history", "without my history", "no personalization",
                   "not personalized", "nothing personal", "not personal")
    if general:
        choices["discovery"] = "standard"
    elif personal:
        choices["discovery"] = "personalized"
        if not tracker_connected:
            notes.append((1, "Personalized discovery needs a synced Trakt profile; until then shelves use your "
                             "stated interests."))
    surprise = _has(text, "surprise", "surprising", "something different", "outside my comfort zone", "explore",
                    "exploratory", "discover new")
    occasional = _has(text, "occasionally", "sometimes", "now and then", "every so often", "once in a while")
    if _has(text, "familiar", "popular", "mainstream", "safe picks", "crowd pleasers"):
        choices["balance"] = "familiar"
    elif surprise and not occasional:
        choices["balance"] = "exploratory"
    elif surprise or _has(text, "balanced"):
        choices["balance"] = "balanced"

    # Guided strategy preferences (only names the engine implements)
    prefs: dict[str, str] = {}
    if surprise:
        prefs["exploration"] = "more"
    for name, phrases in (("hidden_gems", ("hidden gems", "hidden gem", "underrated", "lesser-known", "lesser known",
                                           "obscure")),
                          ("creators", ("directors i love", "favorite directors", "favourite directors",
                                        "favorite actors", "favourite actors", "actors i love", "directors", "actors")),
                          ("watched", ("recently watched", "because i watched", "what i just watched",
                                       "similar to what i watched", "what i watched", "what i've watched"))):
        level = _level(text, phrases)
        if level:
            prefs[name] = level
    if strategy_preferences and prefs and all(k in STRATEGY_PREFERENCES for k in prefs):
        settings["strategy_preferences"] = prefs

    # interests (soft) or constraints (hard, with "only"); negated genres ("no horror") are exclusions, never interests
    found, excluded, excluded_words, mentioned = _genre_reading(text)
    only = _has(text, "only", "just", "exclusively", "nothing but")
    anime = _has(text, "anime") and 16 not in excluded
    languages = [(w, codes) for w, codes in LANGUAGE_WORDS.items() if _has(text, w)]
    shelf = not group or bool(context.get("standalone"))
    if found:
        if only:
            settings["genres"] = found[:12]
            if not shelf:
                notes.append((2, "“Only” makes these genres a hard filter for every shelf."))
        else:
            settings["fixed_interests"] = found[:12]
    if anime and only and group:
        settings.update(intent="themed", genres=[16], language="ja")
    if excluded:
        known_genres = _genre_ids(context, out.get("media"))
        allowed = [genre for genre in excluded if genre in known_genres]
        if exclusions and allowed:
            settings["exclude_genres"] = allowed[:MAX_GENRES]
            if len(allowed) > MAX_GENRES:
                notes.append((0, GENRE_LIMIT_NOTE))
        note = _genre_exclusion_note(excluded_words, known_genres, exclusions)
        if note:
            notes.append((0, note))
    if SKIP_WATCHED.search(text):                # P8b live: hiding watched titles is a real (default-on) setting
        settings["exclude_watched"] = True
    vague = unrecognised_exclusions(text)
    if vague:
        notes.append((0, "Not a filter: " + _join([f"“{v}”" for v in vague[:3 if review_suggestions else 2]]) +
                         " cannot be set as a metadata exclusion."))
    if review_suggestions and _family_request(text, mentioned):
        notes.append((-1, FAMILY_SAFETY_NOTE))
        suggestion = _family_horror(context, out.get("media"), excluded, found, vague) if exclusions else None
        if suggestion:
            out["suggestions"] = [suggestion]
    if languages:
        word, (language, country) = languages[0]
        if only or shelf:                     # a single shelf is about one thing: its language is a constraint
            settings.update(language=language) if word != "british" else settings.update(country=country)
            if group and not context.get("standalone"):
                settings["intent"] = "themed"
            others = [w.title() for w, _ in languages[1:]]
            if others:                            # P8b live: "Korean and Japanese" kept only Korean, silently
                notes.append((0, f"Not enforced: only one language can be a filter; {word.title()} is set, "
                                 f"{_join(others)} is not."))
        else:
            notes.append((1, f"{word.title()} titles are favoured through your history; add the language as a "
                             "constraint in Advanced to restrict shelves to it."))
    _eras(text, settings, notes, hard=(only or shelf or not _has(text, *SOFTENERS)) and not (not shelf and _shelf_era(text)))
    _limits(text, settings)
    # intent (groups)
    if group and "intent" not in settings:
        if _has(text, "trending", "new releases", "what's new", "whats new"):
            settings["intent"] = "trending"
        elif personal and not general:
            settings["intent"] = "for_you"
        elif surprise and not personal:
            settings["intent"] = "discover"

    # unsupported requests are reported, never approximated silently
    services = [p for p in PROVIDERS if _has(text, p)]
    if services:
        notes.append((0, f"Streaming-service filters ({', '.join(sorted(set(services)))}) are not set automatically; "
                         "choose providers in Advanced."))
    moods = [m for m in MOODS if _has(text, m)]
    if moods:
        notes.append((0, f"Moods such as “{moods[0]}” are not a verified metadata filter; themes come from genres "
                         "and keywords instead."))
    if _has(text, "ai", "artificial intelligence") and _has(text, "keep", "continue", "every rotation", "each rotation",
                                                             "each time", "going forward"):
        notes.append((2, "Choose “AI keeps planning themes” to let AI suggest themes at each rotation."))
    if not (found or excluded or languages or anime or personal or count or hours or prefs or static
            or any(k in settings for k in ("year_from", "year_to", "runtime_min", "runtime_max", "rating"))):
        notes.append((1, "Nothing specific was recognised; the proposal uses the template defaults."))

    # P12.3: what the description says about the shelves' subject, kept in the owner's words as shelf instructions
    # (read on the host by discovery.semantic.described; moods and premises become searchable, not filters)
    if _instructions_on():
        media = out.get("media") or list(context.get("media") or ["movie"])
        if group:
            listed = listed_instructions(prompt, media, out.get("count"))
            if listed:
                out["instructions"] = listed
                # what one listed shelf names (an era, a language) belongs to that shelf's instruction, not the group
                dated = [bool(_ERA.search(i.casefold())) for i in listed]
                if any(dated) and not all(dated):
                    settings.pop("year_from", None)
                    settings.pop("year_to", None)
                notes = [(r, t) for r, t in notes if not t.startswith("Release years (") and not (
                    t.endswith("add the language as a constraint in Advanced to restrict shelves to it."))]
                notes.append((2, "Each listed shelf follows its own instruction (its language, era and subject)."))
                if out.get("count", len(listed)) != len(listed):
                    notes.append((1, f"{len(listed)} shelves were listed; the shelf count follows the list."))
                out["count"] = len(listed)
        else:
            kind = context.get("type") or media[0]
            instruction = shelf_instruction(prompt, kind)
            if instruction:
                out["instruction"] = instruction
        searched = " ".join([out.get("instruction") or "", *out.get("instructions", ())]).casefold()
        if searched:
            notes = [(rank, text) if not text.startswith("Moods such as") or not any(
                _has(searched, m) for m in MOODS) else (2, MOOD_SEARCHED_NOTE.format(
                next(m for m in MOODS if _has(searched, m)))) for rank, text in notes]
    if settings:
        out["settings"] = settings
    if choices:
        out["choices"] = choices
    name = _name(mentioned, languages, settings)
    if name:
        out["name"] = name
    out["notes"] = [n[:MAX_NOTE_LENGTH] for _, n in sorted(notes, key=lambda x: x[0])][:MAX_NOTES]
    if review_suggestions:
        _attach_review(out, (), [n for _, n in notes])
    return out


MOOD_SEARCHED_NOTE = ("Moods such as “{}” are searched through the shelf instruction (library descriptions), "
                      "not filtered.")
_INSTRUCTION_LEAD = re.compile(r"^(?:please\s+)?(?:(?:find|show|give|get|build|make|create|recommend|suggest|add|"
                               r"pick)(?:\s+me)?|i\s+(?:want|would like|'d like)|we\s+want|something\s+like)\s+"
                               r"(?:(?:a|one|some)\s+)?(?:(?:shelf|row|catalog|collection)\s+(?:of|with|for|about)\s+)?",
                               re.I)
_LIMIT_PHRASE = re.compile(r"\b(?:under|less than|shorter than|no longer than|at most|over|more than|longer than|at "
                           r"least)\s+(?:\d{1,3}|one|two|three|four|an?)\s*(?:-\s*)?(?:minutes?|mins?|hours?|hrs?|h)"
                           r"(?:\s+long)?\b|\b(?:rated|rating|score)\s+(?:of\s+)?(?:at least|above|over)?\s*\d(?:\.\d)?"
                           r"\+?|\bfor (?:film|movie|date|family|game) night\b|\bfor (?:me|us|the family)\b", re.I)


_VAGUE = re.compile(r"^(?:something|anything|stuff|whatever|movies? to|shows? to|films? to)\b|"
                    r"\bwhen (?:friends|family|guests|people|my|we|i)\b|"
                    r"\bfor (?:a |the )?(?:date|family|movie|game|girls'?|guys'?|rainy|lazy|sunday|weekend|long)\b|"
                    r"\bwith (?:my|friends|family|the kids|kids|parents|the family)\b", re.I)


def clear_instruction(text: str | None) -> bool:
    """A local instruction states the shelf clearly: it is authoritative over an AI reading (P12.6). Vague or
    occasion-based requests ("Something to put on when friends come over") are not; the AI may interpret those."""
    if not text:
        return False
    return not _VAGUE.search(" ".join(str(text).split()))


def _instructions_on() -> bool:
    from ..curation import on
    return on("instructions")


_SHELF_OF = re.compile(r"^(?:a|an|one|my|the)\s+((?:[\w'-]+\s+){0,2}?)(?:shelf|row|catalog|collection)\s+"
                       r"(?:of|with|for|about|full of)\s+", re.I)


def _instruction_text(clause: str) -> str:
    text = _INSTRUCTION_LEAD.sub("", " ".join(clause.split()).strip(" .;:!,"))
    text = _SHELF_OF.sub(lambda m: m.group(1), text)          # "A cozy shelf of mysteries" -> "cozy mysteries"
    text = _LIMIT_PHRASE.sub(" ", text)
    return " ".join(text.split()).strip(" ,.;:-")


def shelf_instruction(prompt: str, media: str) -> str | None:
    """P12.3: the descriptive part of a one-shelf description, in the owner's words, when it says more than genres,
    languages and years (those are settings already). Sentences that only exclude ("Avoid romance.") are left out."""
    from ..model import MediaType
    from ..semantic.described import compile_instruction
    kind = MediaType.MOVIE if media == "movie" else MediaType.SERIES
    for sentence in re.split(r"(?<=[.!?;])\s+", str(prompt)):
        if not sentence.strip() or re.match(r"\s*(?:no|not|nothing|avoid|without|skip|never|except|excluding|"
                                            r"please don't|don't)\b", sentence, re.I):
            continue
        text = _instruction_text(sentence)
        if not text or len(text) > MAX_INSTRUCTION:
            continue
        reading = compile_instruction(text, kind)
        if reading.params is not None and reading.recipe == "described":
            return text
        return None          # the first descriptive sentence names only facets: settings cover it
    return None


def listed_instructions(prompt: str, media: Sequence[str], count: int | None = None) -> list[str]:
    """P12.3: "Three shelves: Spanish thrillers, Italian horror from the 70s, and Japanese ghost stories" -> one
    instruction per listed shelf (in order; shelf media alternate as the group's media do). Only a list after a colon
    or after "shelves of/for/with" counts, and every item must be readable on its own; otherwise nothing is listed."""
    from ..model import MediaType
    from ..semantic.described import compile_instruction
    text = " ".join(str(prompt).split())
    m = re.search(r"(?:shelves|shelf|rows|catalogs)\b[^:.]{0,40}:\s*(.+?)(?:[.!?](?:\s|$)|$)", text, re.I) or \
        re.search(r"\b(?:shelves|rows|catalogs)\s+(?:of|for|with|about)\s+(.+?)(?:[.!?](?:\s|$)|$)", text, re.I)
    if not m:
        return []
    items = [i.strip() for i in re.split(r",\s*(?:and\s+|or\s+)?|;\s*", m.group(1)) if i.strip()]
    if count and len(items) < count and items and " and " in items[-1]:
        items = items[:-1] + [i.strip() for i in items[-1].split(" and ", count - len(items)) if i.strip()]
    if len(items) < 2 or len(items) > 16:
        return []
    out = []
    for i, item in enumerate(items):
        text_i = _instruction_text(re.sub(r"^(?:and|or)\s+", "", item, flags=re.I))
        kind = MediaType.MOVIE if media[i % len(media)] == "movie" else MediaType.SERIES
        if not text_i or len(text_i) > MAX_INSTRUCTION or compile_instruction(text_i, kind).params is None:
            return []
        out.append(text_i)
    return out


LABELS = {"science fiction": "Sci-Fi", "sci-fi": "Sci-Fi", "scifi": "Sci-Fi", "sci fi": "Sci-Fi",
          "psychological thriller": "Psychological Thrillers", "thriller": "Thrillers", "anime": "Anime",
          "mystery": "Mysteries", "mysteries": "Mysteries", "comedy": "Comedies", "comedies": "Comedies",
          "documentary": "Documentaries", "documentaries": "Documentaries", "western": "Westerns", "westerns": "Westerns",
          "drama": "Dramas", "dramas": "Dramas", "rom-com": "Romantic Comedies",
          "musicals": "Musicals", "historical": "Historical", "history films": "History", "kids": "Kids",
          "children": "Kids", "reality tv": "Reality TV",
          "reality shows": "Reality TV", "reality series": "Reality TV", "talk shows": "Talk Shows",
          "history movies": "History", "history series": "History", "period dramas": "Period Dramas"}


def _spans(mentioned):
    return [(pos, word) for pos, word in mentioned]


def _name(mentioned, languages, settings: Mapping[str, Any]) -> str | None:
    """A proposal name from the interests in the owner's own words and order (synonyms merged)."""
    labels = list(dict.fromkeys(LABELS.get(word, word.title()) for _pos, word in sorted(mentioned)))[:3]
    place = languages[0][0].title() if languages and (settings.get("intent") == "themed" or settings.get("language")
                                                      or settings.get("country")) else None
    if not labels:
        return place
    text = labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " & " + labels[-1]
    return (f"{place} {text}" if place else text)[:100]       # "Korean Crime", "Japanese Horror & Mysteries"


# ------------------------------------------------------------------ validation (AI answers and the final proposal)

def _unset(value: Any) -> bool:
    """null, or the empty value the union-free schema uses instead ("", 0, []); never a boolean."""
    return value is None or value == [] or value == "" or (type(value) in (int, float) and value == 0)


def _normalised(raw: Mapping[str, Any]) -> dict[str, Any]:
    """P8: shapes the live models produced that carry valid content: ``notes`` as one string (Claude Haiku 5.5)
    and fields one level off (DeepSeek V4 Flash: ``intent``/``hours`` beside ``settings``, ``balance`` as a Guided
    choice inside ``settings``). They are moved where they belong; their values are still validated."""
    raw = {k: v for k, v in raw.items() if not _unset(v) and k != "interpretation"}   # P8b strict schema: null = unset
    for section in ("settings", "choices"):
        if isinstance(raw.get(section), Mapping):
            raw[section] = {k: v for k, v in raw[section].items() if not _unset(v)}
    prefs = (raw.get("settings") or {}).get("strategy_preferences")
    if isinstance(prefs, Mapping):
        prefs = {k: v for k, v in prefs.items() if not _unset(v)}
        if prefs:
            raw["settings"]["strategy_preferences"] = prefs
        else:
            raw["settings"].pop("strategy_preferences")
    if isinstance(raw.get("notes"), str):
        raw["notes"] = [n.strip() for n in re.split(r"(?<=[.!?])\s+", raw["notes"]) if n.strip()]
    settings = dict(raw["settings"]) if isinstance(raw.get("settings"), Mapping) else {}
    choices = dict(raw["choices"]) if isinstance(raw.get("choices"), Mapping) else {}
    for key in [k for k in raw if k not in KEYS]:
        value = raw[key]
        if key in CHOICES and isinstance(value, str) and value in CHOICES[key]:
            choices.setdefault(key, raw.pop(key))
        elif key in SETTINGS:
            settings.setdefault(key, raw.pop(key))
    for key in [k for k in settings if k in CHOICES]:
        if isinstance(settings[key], str) and settings[key] in CHOICES[key]:
            choices.setdefault(key, settings.pop(key))
    if settings or "settings" in raw:
        raw["settings"] = settings
    if choices or "choices" in raw:
        raw["choices"] = choices
    return raw


def validate(raw: Any, context: Mapping[str, Any], *, exclusions: bool = False) -> tuple[dict[str, Any], list[str]]:
    """Keep only supported keys and values; return (proposal, problems). Never raises on bad AI output."""
    problems: list[str] = []
    if not isinstance(raw, Mapping):
        return {}, ["the answer was not an object"]
    raw = _normalised(raw)
    out: dict[str, Any] = {}
    group = context.get("kind", "group") == "group"
    for key, value in raw.items():
        if key not in KEYS:
            problems.append(f"unsupported field {key!r}")
            continue
        if key == "name" and isinstance(value, str) and 0 < len(value.strip()) <= 100:
            out["name"] = value.strip()
        elif key == "media" and isinstance(value, list) and value and all(
                kind in ("movie", "series") for kind in value) and (
                not context.get("standalone") or group or len(set(value)) == 1):
            out["media"] = list(dict.fromkeys(value))
        elif key == "count" and group and isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 16:
            out["count"] = value
        elif key == "settings" and isinstance(value, Mapping):
            kept = {k: v for k, v in value.items() if k in SETTINGS and (k != "exclude_genres" or exclusions)
                    and _valid_setting(k, v)}
            problems += [f"unsupported setting {k!r}" for k in value if k not in kept]
            if kept:
                out["settings"] = kept
        elif key == "choices" and isinstance(value, Mapping):
            kept = {k: v for k, v in value.items() if k in CHOICES and v in CHOICES[k]}
            problems += [f"unsupported choice {k!r}" for k in value if k not in kept]
            if kept:
                out["choices"] = kept
        elif key == "mode" and not group and value in SHELF_MODES:
            out["mode"] = value
        elif key == "notes" and isinstance(value, list):
            out["notes"] = [_clip(n, MAX_NOTE_LENGTH) for n in value if isinstance(n, str) and n.strip()][:MAX_NOTES]
        elif key in ("recipe", "pool"):
            problems.append(f"{key} is chosen by the engine, not proposed")
        elif key == "instruction" and not group and _instructions_on():
            text, problem = _valid_instruction(value, context.get("type") or "movie")
            if text:
                out["instruction"] = text
            else:
                problems.append(problem)
        elif key == "instructions" and group and _instructions_on() and isinstance(value, list) and value:
            media = list(raw.get("media") or context.get("media") or ["movie"])
            checked = [_valid_instruction(v, media[i % len(media)]) for i, v in enumerate(value[:16])]
            if all(text for text, _ in checked):
                out["instructions"] = [text for text, _ in checked]
            else:
                problems.append(next(problem for text, problem in checked if not text))
        else:
            problems.append(f"invalid {key}")
    settings = out.get("settings") or {}
    if "exclude_genres" in settings:
        genres = settings.pop("exclude_genres")
        supported = _genre_ids(context, out.get("media"))
        valid = list(dict.fromkeys(genre for genre in genres if genre in supported))
        if valid:
            settings["exclude_genres"] = valid
        elif not settings:
            out.pop("settings")
        if any(genre not in supported for genre in genres):
            problems.append("genre exclusions unavailable for the selected media")
    return out, problems


_INSTRUCTION_UNSAFE = re.compile(r"https?:|www\.|\btt\d{5,}|\b(?:tmdb|imdb|trakt)\b|\bid\s*[:=#]", re.I)


def _valid_instruction(value: Any, media: str) -> tuple[str | None, str]:
    """An AI-proposed shelf instruction: short plain text the host can read (compile_instruction), never ids or URLs.
    Streaming services and negations are allowed in the text: the reader reports them as not enforced."""
    from ..model import MediaType
    from ..semantic.described import compile_instruction
    if not isinstance(value, str):
        return None, "invalid instruction"
    text = " ".join(value.split()).strip(" .;:")
    if not 3 <= len(text) <= MAX_INSTRUCTION or len(text.split()) < 2 or _INSTRUCTION_UNSAFE.search(text):
        return None, "invalid instruction"
    if compile_instruction(text, MediaType.MOVIE if media == "movie" else MediaType.SERIES).params is None:
        return None, "instruction cannot be read without AI"
    return text, ""


def _valid_setting(key: str, value: Any) -> bool:
    genres = set(vocab.MOVIE_GENRES) | set(vocab.TV_GENRES)
    if key in ("genres", "fixed_interests", "exclude_genres"):
        return isinstance(value, list) and 0 < len(value) <= MAX_GENRES and all(type(g) is int and g in genres for g in value)
    if key == "intent":
        return value in ("", "for_you", "discover", "themed", "trending")
    if key == "source":
        return value in ("metadata", "tracker", "adaptive")
    if key == "policy":
        return value in ("static", "interval", "manual")
    if key == "behavior":
        return value in ("keep", "fixed", "dynamic")
    if key == "hours":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and 1 / 60 <= value <= 365 * 24
    if key == "balance":
        return isinstance(value, int) and 0 <= value <= 100
    if key in ("rotate_names", "exclude_watched"):
        return isinstance(value, bool)
    if key == "language":
        return isinstance(value, str) and len(value) == 2 and value in vocab.LANGUAGE_ADJ
    if key == "country":
        return isinstance(value, str) and len(value) == 2 and value in vocab.COUNTRY_ADJ
    if key in ("year_from", "year_to"):
        return isinstance(value, int) and 1900 <= value <= date.today().year + 2
    if key in ("runtime_min", "runtime_max"):
        return isinstance(value, int) and 1 <= value <= 400
    if key in ("rating", "rating_max"):
        return isinstance(value, (int, float)) and 0 <= value <= 10
    if key == "strategy_preferences":
        return isinstance(value, Mapping) and set(value) <= set(STRATEGY_PREFERENCES) and \
            all(v in ("less", "balanced", "more") for v in value.values())
    return False


# ------------------------------------------------------------------ the proposer

class ConfigurationProposer:
    """``proposer(prompt, context)`` for ``dashboard.proposals.build_proposal``.

    ``runtime``: a :class:`discovery.ai.handoff.AIRuntime`; the AI pass runs only when it is configured,
    *active* (all gates and budget) and the privacy settings allow sending instructions. The preset's models are
    tried in order (Balanced: Claude Haiku 5.5, then DeepSeek V4 Flash); when none answers usably the deterministic
    reading is returned. ``store``: the discovery store holding the AI ledger (spend counts toward the same daily
    and monthly limits). ``strategy_preferences``: emit ``settings.strategy_preferences`` (the dashboard accepts it).
    ``exclusions``: emit ``settings.exclude_genres`` for "no horror"; off until the dashboard's PROPOSAL_SETTINGS
    accepts that key (until then exclusions are reported in a note).
    ``review_suggestions``: keep inference separate from saved settings so the owner can opt in during review.
    """

    def __init__(self, runtime=None, *, store=None, clock=None, tracker_connected: bool = False,
                 strategy_preferences: bool = False, exclusions: bool = False, review_suggestions: bool = False,
                 private_titles=None) -> None:
        self.runtime, self.store, self.clock = runtime, store, clock
        self.tracker_connected = tracker_connected
        self.strategy_preferences = strategy_preferences
        self.exclusions = exclusions
        self.review_suggestions = review_suggestions
        self.private_titles = private_titles
        self.last: dict[str, Any] = {}        # diagnostics of the last call (source, problems, request)

    def __call__(self, prompt: str, context: Mapping[str, Any]) -> dict[str, Any]:
        base = interpret(prompt, context, tracker_connected=self.tracker_connected,
                         strategy_preferences=self.strategy_preferences, exclusions=self.exclusions,
                         review_suggestions=self.review_suggestions)
        self.last = {"source": "deterministic", "problems": []}
        answer = self._ai(prompt, context)
        if answer is None:
            self.last["interpretation"] = interpretation(base)
            return base
        merged, problems = merge(base, answer, context, prompt=prompt, strategy_preferences=self.strategy_preferences,
                                 exclusions=self.exclusions, review_suggestions=self.review_suggestions)
        # P8b: hard / soft / unsupported / ambiguous, for the Studio to show beside the proposal
        self.last.update(source="ai", problems=problems,
                         interpretation=interpretation(merged, None if self.review_suggestions else answer))
        return merged

    # ---- AI pass

    def _ai(self, prompt: str, context: Mapping[str, Any]) -> Any | None:
        runtime = self.runtime
        if runtime is None or not runtime.configured or self.store is None:
            return None
        ai = runtime.ai
        if not ai.privacy.send_instructions:
            self.last["skipped"] = "instructions are not sent to the AI provider (privacy setting)"
            return None
        from .factory import build_client
        from .store import AIStore
        client, label = build_client(ai, self.clock or runtime.clock, online=True, transport=runtime._transport,
                                     allow_mock=False, tmdb_online=False, secret=runtime._secret)
        if client is None:
            self.last["skipped"] = label
            return None
        ledger = AIStore(self.store)
        clock = self.clock or runtime.clock

        def budget(worst: float) -> str | None:
            now = clock.time()
            day, month = ledger.spend(now, period="day"), ledger.spend(now, period="month")
            if worst > ai.budget.per_request_usd or day.usd + worst > ai.budget.daily_usd or \
                    month.usd + worst > ai.budget.monthly_usd or day.requests >= ai.budget.requests_per_day:
                return "AI budget"
            return None

        answer, diagnostics = ask(prompt, context, ai, client, ledger, clock, tracker_connected=self.tracker_connected,
                                  admit=budget, exclusions=self.exclusions, private_titles=self.private_titles)
        self.last.update({k: v for k, v in diagnostics.items() if k in ("request", "model", "skipped", "attempts")})
        return answer


def negated_genres(prompt: str) -> set[int]:
    """Genre ids the description excludes ("no horror", "avoid comedies and romance")."""
    return set(_genre_reading(" ".join(str(prompt).casefold().split()))[1])


PERSONAL_WORDS = ("trakt", "viewing history", "watch history", "watching history", "what i watch", "what i've watched",
                  "my history", "my taste", "personalized", "personalised", "for me", "recently watched", "i watched",
                  "i love", "i like", "my favourite", "my favorite")


PREFERENCE_WORDS = {
    "watched": ("watched", "watching", "seen", "recently"),
    "genres": ("genre", "genres"),
    "creators": ("director", "directors", "actor", "actors", "creator", "creators", "filmmaker", "filmmakers"),
    "hidden_gems": ("hidden gem", "hidden gems", "underrated", "obscure", "lesser-known", "lesser known", "overlooked"),
    "exploration": ("surprise", "explore", "exploring", "different", "unfamiliar", "new to me", "outside my",
                    "wouldn't normally", "mix it up"),
}
REVIEW_HARD_SETTINGS = frozenset(("genres", "language", "country", "year_from", "year_to", "runtime_min", "runtime_max",
                                  "rating", "rating_max", "exclude_watched"))
YEAR = r"((?:19|20)\d\d)\b"
REVIEW_YEAR_EVIDENCE = {
    "year_from": (r"\b(?:nothing|no titles?|no films?|no movies?|no shows?|not)\s+(?:older|earlier)\s+than\s+" + YEAR,
                  r"\b" + YEAR + r"\s+or\s+(?:later|newer)\b"),
    "year_to": (r"\b(?:nothing|no titles?|no films?|no movies?|no shows?|not)\s+(?:newer|later)\s+than\s+" + YEAR,
                r"\b" + YEAR + r"\s+or\s+(?:earlier|older)\b", r"\bthrough(?: the end of)?\s+" + YEAR),
}
EXPLORE_EVIDENCE = (
    r"\b(?:(?:less|lower)\s+(?:emphasis|focus|weight)\s+on|fewer)\s+(?:popular|mainstream)"
    r"(?:\s+(?:titles|movies|films|shows|picks|hits))?\b|\bmix it up\b"
)
REVIEW_CHOICE_EVIDENCE = {
    ("discovery", "standard"): r"\b(?:(?:don['’]t|do not)\s+personali[sz]e|without\s+(?:using\s+)?my\s+"
                               r"(?:(?:watch|viewing)\s+)?history)\b",
    ("balance", "exploratory"): EXPLORE_EVIDENCE,
}
REVIEW_INTEREST_EVIDENCE = {53: r"\bedge of (?:my|your|the) seat\b", 9648: r"\bwhodunn?its?\b"}
REVIEW_BOTH_MEDIA = (r"\b(?:both\s+)?(?:movies?|films?)\s+and\s+(?:shows?|series|tv)\b|"
                     r"\b(?:both\s+)?(?:shows?|series|tv)\s+and\s+(?:movies?|films?)\b")
GUARD_NOTES = (
    ("genres stay soft without \"only\"", ("hard", "filter", "must match", "requir"),
     "Genres are preferences, not filters; say “only” to restrict every shelf to them."),
    ("a group language or country stays a preference without \"only\"", ("language", "country", "british", "hard"),
     "Language and country stay preferences for a group; say “only” to restrict every shelf."),
    ("a shelf count was not given", ("count", "number of shelves", "shelves"),
     "The shelf count stays as it is; add a number to change it."),
    ("personalization was not asked for", ("personaliz", "personalis", "trakt", "viewing history"),
     "Personalization is left as the template sets it; mention your viewing history to ask for it."),
)


def _contract_guards(merged: dict[str, Any], base: Mapping[str, Any], context: Mapping[str, Any],
                     prompt: str) -> list[str]:
    """P8: the AI follows the documented reading rules (§3), measured as the live models' main overreach:
    personalization switched on without a word about history, a group's genres made a hard filter without
    "only", and a shelf count the description never gave. The AI's other readings stand."""
    if not prompt:
        return []
    text = _taste_text(" ".join(str(prompt).casefold().split()))
    problems = []
    choices = merged.get("choices") or {}
    if choices.get("discovery") == "personalized" and (base.get("choices") or {}).get("discovery") != "personalized"             and not _has(text, *PERSONAL_WORDS):
        choices.pop("discovery")
        problems.append("personalization was not asked for")
    settings = merged.get("settings") or {}
    group = context.get("kind", "group") == "group"
    if group and settings.get("genres") and "genres" not in (base.get("settings") or {}) and             not _has(text, "only", "exclusively", "nothing but", "just"):
        soft = list(dict.fromkeys([*(settings.get("fixed_interests") or ()), *settings.pop("genres")]))[:12]
        settings["fixed_interests"] = soft
        problems.append("genres stay soft without \"only\"")
    if settings.get("intent") == "for_you" and (base.get("settings") or {}).get("intent") != "for_you" \
            and not _has(text, *PERSONAL_WORDS):
        settings.pop("intent")
        problems.append("personalization was not asked for")
    prefs = settings.get("strategy_preferences")
    if isinstance(prefs, Mapping) and prefs.get("watched") == "more" and \
            ((base.get("settings") or {}).get("strategy_preferences") or {}).get("watched") != "more" and \
            not _asks_more_watched(" ".join(str(prompt).casefold().split())):
        prefs = {k: v for k, v in prefs.items() if k != "watched"}      # "skip what I've watched" is not "more of it"
        settings["strategy_preferences"] = prefs
        problems.append("skipping watched titles is not a request for more personalization")
    if isinstance(prefs, Mapping):
        # "balanced" is the default: an echo, not a choice. Unstated non-default biases are soft and stay for now
        # (Agent 1's test_dashboard keeps AI-proposed biases through Guided editing); PREFERENCE_WORDS is ready for a
        # stricter rule once agreed (P8b live: DeepSeek proposed all five for "family movie nights").
        kept = {k: v for k, v in prefs.items() if v != "balanced"}
        if kept:
            settings["strategy_preferences"] = kept
        else:
            settings.pop("strategy_preferences")
    if group and not _has(text, "only", "exclusively", "nothing but", "just"):
        for key in ("language", "country"):
            if settings.get(key) and settings[key] != (base.get("settings") or {}).get(key):
                settings.pop(key)
                problems.append("a group language or country stays a preference without \"only\"")
    if "count" in merged and "count" not in base and not re.search(
            r"\b(?:\d{1,2}|" + "|".join(NUMBERS) + r"|a few|some|several)" + COUNT_LAYOUT, text):
        merged.pop("count")
        problems.append("a shelf count was not given")
    return problems


def _review_match(prompt: str, pattern: str, *, positive: bool = False) -> re.Match | None:
    for match in re.finditer(pattern, prompt, re.I):
        if not positive or not _negated(prompt.casefold(), match.start()):
            return match
    return None


def _review_year(prompt: str, field: str, value: int) -> str:
    for pattern in REVIEW_YEAR_EVIDENCE[field]:
        for match in re.finditer(pattern, prompt, re.I):
            if int(match[1]) == value:
                return match[0]
    return ""


def _review_interests(prompt: str, values: Sequence[int], media: set[int]) -> tuple[list[int], list[str]]:
    genres, excerpts = [], []
    for genre in values:
        match = _review_match(prompt, REVIEW_INTEREST_EVIDENCE[genre], positive=True) \
            if genre in media and genre in REVIEW_INTEREST_EVIDENCE else None
        if match:
            genres.append(genre)
            excerpts.append(match[0])
    return genres, excerpts


def _mark_requested(field: str, value: Any, excerpt: str) -> dict[str, Any]:
    return {"field": field, "value": value, "source": "ai", "excerpt": _clip(excerpt, MAX_REVIEW_TEXT)}


def _review_ai_changes(proposal: dict[str, Any], base: Mapping[str, Any], context: Mapping[str, Any],
                       prompt: str, problems: list[str], *, strategy_preferences: bool
                       ) -> tuple[dict[str, str], list[dict[str, Any]], list[str]]:
    """Accept validated AI readings with evidence in the owner's description."""
    settings = proposal.pop("settings", {})
    choices = proposal.pop("choices", {})
    media = proposal.pop("media", None)
    explicit = base.get("settings") or {}
    explicit_choices = base.get("choices") or {}
    inferred = settings.pop("strategy_preferences", {})
    requested, ambiguous = [], []
    accepted = {}
    chosen = {}
    for key, value in choices.items():
        pattern = REVIEW_CHOICE_EVIDENCE.get((key, value))
        if key not in explicit_choices and pattern:
            match = _review_match(prompt, pattern, positive=key != "discovery")
            if match:
                chosen[key] = value
                requested.append(_mark_requested(f"choices.{key}", value, match[0]))
    if (context.get("kind", "group") == "group" and "media" not in base and set(media or ()) == {"movie", "series"}
            and (match := _review_match(prompt, REVIEW_BOTH_MEDIA, positive=True))):
        proposal["media"] = media
        requested.append(_mark_requested("media", media, match[0]))
    available_genres = _genre_ids(context, proposal.get("media") or base.get("media"))
    for key, value in settings.items():
        if key in REVIEW_YEAR_EVIDENCE and key not in explicit:
            excerpt = _review_year(prompt, key, value)
            if excerpt:
                accepted[key] = value
                requested.append(_mark_requested(f"settings.{key}", value, excerpt))
                continue
            if _review_match(prompt, r"\b(?:older|newer|classic|recent)\b") and not re.search(YEAR, prompt):
                ambiguous.append("A release era was mentioned without a clear year. Add a year range in the proposal if needed.")
        if key == "fixed_interests":
            prior = explicit.get(key) or []
            extra, excerpts = _review_interests(prompt, [genre for genre in value if genre not in prior], available_genres)
            if extra:
                accepted[key] = list(dict.fromkeys([*prior, *extra]))[:MAX_GENRES]
                requested.append(_mark_requested("settings.fixed_interests", accepted[key], _join(excerpts)))
        elif key == "language" and key not in explicit and value == "ja" and context.get("kind") == "shelf":
            match = _review_match(prompt, r"\banime\b", positive=True)
            if match:
                accepted[key] = value
                requested.append(_mark_requested("settings.language", value, match[0]))
                continue
        if key in REVIEW_HARD_SETTINGS and value != explicit.get(key):
            problems.append(f"{key} was not requested as a hard setting")
    for key in ("count", "mode"):
        proposal.pop(key, None)
    if any(note == FAMILY_SAFETY_NOTE or note.startswith("Not a filter: ") for note in base.get("notes", ())):
        proposal.pop("name", None)
    optional = {}
    if (strategy_preferences and explicit.get("intent", "for_you") == "for_you"
            and (context.get("kind", "group") == "group" or context.get("standalone"))):
        original = explicit.get("strategy_preferences") or {}
        optional = {key: inferred[key] for key in STRATEGY_LABELS if inferred.get(key) in ("more", "less")
                    and key not in original}
        if optional.get("watched") == "more" and not _asks_more_watched(" ".join(str(prompt).casefold().split())):
            optional.pop("watched")                 # skipping watched titles is not a request for more of them
        if optional.get("exploration") == "more" and (match := _review_match(prompt, EXPLORE_EVIDENCE, positive=True)):
            accepted["strategy_preferences"] = {**original, "exploration": optional.pop("exploration")}
            requested.append(_mark_requested("settings.strategy_preferences.exploration", "more", match[0]))
    if accepted:
        proposal["settings"] = accepted
    if chosen:
        proposal["choices"] = chosen
    return optional, requested, ambiguous


def _attach_review(proposal: dict[str, Any], requested: Sequence[dict[str, Any]], notes: Sequence[str],
                   ambiguous: Sequence[str] = ()) -> None:
    actual = []
    for mark in requested:
        value: Any = proposal
        for field in mark["field"].split("."):
            value = value.get(field) if isinstance(value, Mapping) else None
        if value == mark["value"]:
            actual.append(mark)
    limits = [n for n in notes if n.startswith(UNSUPPORTED_NOTES) or n == FAMILY_SAFETY_NOTE]
    assumptions = [n for n in notes if n.startswith(("“A few shelves”", "Release years ("))]
    clean = lambda items: list(dict.fromkeys(_clip(item, MAX_REVIEW_TEXT) for item in items))[:MAX_REVIEW_NOTES]
    review = {"requested": actual[:MAX_REVIEW_REQUESTS], "ambiguous": clean([*assumptions, *ambiguous]),
              "unsupported": clean(limits)}
    if any(review.values()):
        proposal["review"] = review
    else:
        proposal.pop("review", None)


def _strategy_suggestions(strategies: Mapping[str, str]) -> list[dict[str, Any]]:
    return [{"id": f"strategy-{key}", "label": f"{level.capitalize()} shelves {STRATEGY_LABELS[key]}",
             "reason": "Adjusts which themes Curata prioritizes in For You discovery.",
             "settings": {"strategy_preferences": {key: level}}} for key, level in strategies.items()]


def merge(base: Mapping[str, Any], answer: Any, context: Mapping[str, Any], *, prompt: str = "",
          strategy_preferences: bool = True, exclusions: bool = False,
          review_suggestions: bool = False) -> tuple[dict[str, Any], list[str]]:
    """The AI answer, validated, over the deterministic reading (which fills the gaps). Returns (proposal,
    problems). A genre the description negates never comes back as a genre or an interest."""
    proposed_context = dict(context)
    if "media" in base:
        proposed_context["media"] = base["media"]
        if context.get("standalone") and context.get("kind") == "shelf":
            proposed_context["type"] = base["media"][0]
        if isinstance(answer, Mapping):
            answer = {key: value for key, value in answer.items() if key != "media"}
    proposal, problems = validate(answer, proposed_context, exclusions=exclusions)
    settings = proposal.get("settings")
    optional_preferences = {}
    requested_review, ambiguous_review = [], []
    if review_suggestions:
        optional_preferences, requested_review, ambiguous_review = _review_ai_changes(
            proposal, base, context, prompt, problems, strategy_preferences=strategy_preferences)
    elif settings is not None and not strategy_preferences:
        settings.pop("strategy_preferences", None)
    merged = dict(base)
    for key, value in proposal.items():
        if key in ("settings", "choices"):
            merged[key] = {**base.get(key, {}), **value}
        elif key != "notes":
            merged[key] = value
    # P12.6: the local reading is authoritative for instructions the description states clearly (P12.5: the model
    # added an unrequested subject, "atmospheric small-town mysteries"); the AI's only fill shelves the local reader
    # could not read, and a list repeating itself ("comedies for the weekend" three times) is refused
    for key in ("instruction", "instructions"):
        texts = base.get(key) if key == "instructions" else [base.get(key)] if base.get(key) else []
        if texts and all(clear_instruction(t) for t in texts):
            if key in proposal and proposal[key] != base[key]:
                problems.append(f"{key}: the local reading of the description was kept")
            merged[key] = base[key]
    if "instructions" in proposal and not base.get("instructions"):
        texts = [" ".join(str(t).casefold().split()) for t in proposal["instructions"]]
        if len(set(texts)) < len(texts):
            merged.pop("instructions", None)
            problems.append("instructions repeated themselves across shelves")
    if merged.get("instructions") and merged.get("count") not in (None, len(merged["instructions"])):
        if "instructions" in proposal and "count" not in proposal:
            merged["count"] = len(merged["instructions"])
        else:
            merged.pop("instructions")       # a count that disagrees with the list: the count wins, nothing is guessed
            problems.append("instructions did not match the shelf count")
    if optional_preferences:
        merged["suggestions"] = [*base.get("suggestions", ()), *_strategy_suggestions(optional_preferences)]
    problems += _contract_guards(merged, base, context, prompt)
    merged_settings = dict(merged.get("settings") or {})
    text = " ".join(str(prompt).casefold().split())
    found, requested, words, _ = _genre_reading(text)
    model_exclusions = set((settings or {}).get("exclude_genres") or ())
    if prompt and model_exclusions.difference(requested):
        problems.append("unrequested genre exclusions")
    supported = _genre_ids(context, merged.get("media"))
    proposed = requested if prompt else list(merged_settings.get("exclude_genres") or ())
    available = [genre for genre in proposed if genre in supported] if exclusions else []
    accepted = available[:MAX_GENRES]
    merged_settings.pop("exclude_genres", None)
    if accepted:
        merged_settings["exclude_genres"] = accepted
    excluded = set(requested) | set(accepted)
    unsupported = unrecognised_exclusions(text)
    severity = any(phrase in CONTENT_SEVERITY or phrase.split()[0] in CONTENT_SEVERITY for phrase in unsupported)
    if 27 not in found and severity:
        excluded.add(27)
    for key in ("genres", "fixed_interests"):
        values = merged_settings.get(key)
        if values and excluded & set(values):
            kept = [g for g in values if g not in excluded]
            problems.append(f"{key} contained an excluded genre")
            if kept:
                merged_settings[key] = kept
            else:
                merged_settings.pop(key)
    if merged_settings or "settings" in merged:
        merged["settings"] = merged_settings
    # State unsupported exclusions before AI commentary, using the final media selection for scope.
    base_notes = [n for n in base.get("notes", ()) if not prompt or not n.startswith("Excluding ") and n != GENRE_LIMIT_NOTE]
    pinned = [n for n in base_notes if n.startswith(EXCLUSION_NOTES) or n == FAMILY_SAFETY_NOTE]
    exclusion_note = _genre_exclusion_note(words, supported, exclusions)
    if exclusion_note and exclusion_note not in pinned:
        pinned.insert(0, exclusion_note)
    if len(available) > MAX_GENRES:
        pinned.append(GENRE_LIMIT_NOTE)
    # P8b: the model's own reading, unsupported first; deterministic mood/streaming notes it covers give way to it
    reading = interpretation_notes(answer, " ".join(pinned), {**merged, "settings": merged_settings}, problems)
    ai_notes = [n for n in proposal.get("notes", ()) if n not in pinned]
    if review_suggestions:
        # Provider commentary can describe settings the reviewer has not accepted. Keep verified caveats only.
        ai_notes = []
        reading = [] if FAMILY_SAFETY_NOTE in pinned else [n for n in reading if n.startswith("Not enforced: ")]
    if optional_preferences:
        phrases = [phrase for key in optional_preferences for phrase in PREFERENCE_WORDS[key]]
        reading = [n for n in reading if not _has(n.casefold(), *phrases)]
    covered = " ".join(reading).casefold()
    base_notes = [n for n in base_notes if not (n.startswith(("Streaming-service", "Moods such as")) and all(
        term.casefold() in covered for term in re.findall(r"[(“\"]([^)”\"]+)[)”\"]", n)))]
    if pinned or any("exclusion" in problem or "exclude_genres" in problem for problem in problems):
        ai_notes = [n for n in ai_notes if not re.search(
            r"\b(?:exclud\w*|remov\w*|omit\w*|left out|filter\w* out|block\w*|enforc\w*|prevent\w*)\b", n, re.I)]
    if unsupported:
        terms = [*unsupported, *CONTENT_SEVERITY] if severity else unsupported
        ai_notes = [n for n in ai_notes if not _has(n.casefold(), *terms) or "not a filter" in n.casefold()]
    # a guard reverted part of the answer: the AI's notes about it would now be false, and one true note replaces them
    for problem, words, note in GUARD_NOTES:
        if problem in problems:
            ai_notes = [n for n in ai_notes if not any(w in n.casefold() for w in words)]
            pinned.append(note)
    unsupported = [n for n in base_notes if n.startswith(UNSUPPORTED_NOTES) and n not in pinned]
    notes = pinned + reading[:1] + unsupported + reading[1:] + ai_notes + [
        n for n in base_notes if n not in pinned and n not in ai_notes and n not in unsupported]
    if problems:
        notes.append("Some AI suggestions were not supported and were left out.")
    merged["notes"] = [_clip(note, MAX_NOTE_LENGTH) for note in notes[:MAX_NOTES]]
    if review_suggestions:
        _attach_review(merged, requested_review, notes, ambiguous_review)
    return merged, problems


BUILDER_PROMPT_VERSION = "p9-builder-3"   # release: today's date in the request; p9-builder-2: union-free schema
EXCLUSION_NOTES = ("Excluding ", "Not a filter: ", "Not enforced: ")
BUILDER_MAX_OUTPUT = 700                     # a strict-schema answer (every field, null when unset) is ~250-350 tokens
INTERPRETATION = ("hard", "soft", "unsupported", "ambiguous")
UNSUPPORTED_NOTES = (*EXCLUSION_NOTES, "Streaming-service", "Moods such as", "Excluding")


def _interpretation_of(answer: Any) -> dict[str, list[str]]:
    raw = answer.get("interpretation") if isinstance(answer, Mapping) else None
    out: dict[str, list[str]] = {}
    for kind in INTERPRETATION:
        items = (raw or {}).get(kind) if isinstance(raw, Mapping) else None
        out[kind] = [_clip(" ".join(str(i).split()), 120) for i in items or () if isinstance(i, str) and i.strip()
                     and not NOTHING.match(" ".join(str(i).split()))][:4] if isinstance(items, list) else []
    return out


NOTHING = re.compile(r"(?i)^(?:none|n/?a|nothing|no (?:other |additional )?(?:unsupported|ambiguous)|"
                     r"the description does not (?:specify|mention|include)|not applicable|-)\b")


def _clip(text: str, limit: int) -> str:
    """At most ``limit`` characters, cut at a word boundary with an ellipsis (never mid-word)."""
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    cut = text[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:.")
    return cut + "…"


def _contradicts(item: str, proposal: Mapping[str, Any] | None) -> bool:
    """A model 'unsupported' item that claims a field cannot be set while the proposal sets it (P8b live: "language
    'ko' not available as a hard filter for series" beside language ko)."""
    settings = (proposal or {}).get("settings") or {}
    prefs = settings.get("strategy_preferences") or {}
    text = item.casefold()
    if any(word in text and settings.get(key) not in (None, [], "") for key, word in
           (("language", "language"), ("country", "country"), ("year_from", "year"), ("year_to", "year"),
            ("runtime_max", "runtime"), ("runtime_min", "runtime"), ("rating", "rating"))):
        return True
    if settings.get("exclude_watched") and re.search(r"\b(?:watched|seen)\b", text):
        return True                                   # hiding watched titles is set
    return any(prefs.get(key) and re.search(pattern, text) for key, pattern in
               (("creators", r"\b(?:director|actor|creator)s?\b"), ("hidden_gems", r"\b(?:hidden gem|underrated)"),
                ("exploration", r"\b(?:surprise|explor)"), ("watched", r"\b(?:watched|recent)")))


_EXCLUDING = re.compile(r"\b(?:exclud\w*|proxy|filter(?:ed|s)? out|remov\w*)\b", re.I)


def _reverted(item: str, proposal: Mapping[str, Any] | None, guards: Sequence[str] = ()) -> bool:
    """P8 final (Haiku live): an assumption describing what a guard undid. "'nothing violent' interpreted as excluding
    Action, Crime ..." after the unrequested exclusions were removed; "'good' read as ... viewing history" after
    personalization was reverted. ``guards``: the guard problems that fired."""
    text = item.casefold()
    if _EXCLUDING.search(item):
        excluded = set(((proposal or {}).get("settings") or {}).get("exclude_genres") or ())
        names = {**vocab.MOVIE_GENRES, **vocab.TV_GENRES}
        claimed = {g for g, name in names.items() if name.casefold() in text or re.search(rf"\b{g}\b", text)}
        if claimed - excluded:
            return True
    return any(problem in guards and any(w in text for w in words) for problem, words, _ in GUARD_NOTES)


def _guards_in(proposal: Mapping[str, Any] | None) -> list[str]:
    notes = set((proposal or {}).get("notes") or ())
    return [problem for problem, _, note in GUARD_NOTES if note in notes]


def interpretation_notes(answer: Any, covered: str = "", proposal: Mapping[str, Any] | None = None,
                         guards: Sequence[str] = ()) -> list[str]:
    """Owner notes from the model's own reading (P8b): what cannot be enforced, then what was assumed. Items an
    existing note already covers (``covered``: their text) are left out, and so are assumptions a guard undid."""
    found = _interpretation_of(answer)
    words = set(re.findall(r"[a-z]{4,}", covered.casefold()))
    fresh = [i for i in found["unsupported"] if not set(re.findall(r"[a-z]{4,}", i.casefold())) & words
             and not _contradicts(i, proposal)]
    assumed = [i for i in found["ambiguous"] if not _contradicts(i, proposal) and not _reverted(i, proposal, guards)]
    notes = []
    if fresh:
        notes.append(_sentence("Not enforced: " + "; ".join(fresh)))
    if assumed:
        notes.append(_sentence("Assumed: " + "; ".join(assumed)))
    return notes


def _sentence(text: str) -> str:
    return text if text.endswith((".", "…", "!", "?")) else text + "."


def interpretation(proposal: Mapping[str, Any], answer: Any = None) -> dict[str, list[str]]:
    """What the proposal enforces, prefers, cannot enforce and had to assume (P8b). Hard and soft are derived from
    the final settings, so they are true of the configuration; unsupported and ambiguous combine the model's own
    reading with the deterministic notes. For the Studio to show beside the proposal (``proposer.last``)."""
    names = {**vocab.MOVIE_GENRES, **vocab.TV_GENRES}
    settings = proposal.get("settings") or {}
    genres = lambda ids: "/".join(names.get(g, str(g)) for g in ids)  # noqa: E731
    hard, soft = [], []
    if settings.get("genres"):
        hard.append(f"only {genres(settings['genres'])}")
    if settings.get("exclude_genres"):
        hard.append(f"no {genres(settings['exclude_genres'])}")
    for key, label in (("language", "language"), ("country", "country"), ("year_from", "from"), ("year_to", "until"),
                       ("runtime_min", "at least (min)"), ("runtime_max", "at most (min)"), ("rating", "rating at least")):
        if settings.get(key) is not None:
            hard.append(f"{label} {settings[key]}")
    if proposal.get("media"):
        hard.append("+".join(proposal["media"]))
    if settings.get("fixed_interests"):
        soft.append(f"prefer {genres(settings['fixed_interests'])}")
    for key, level in (settings.get("strategy_preferences") or {}).items():
        soft.append(f"{key.replace('_', ' ')}: {level}")
    for key, value in (proposal.get("choices") or {}).items():
        soft.append(f"{key}: {value}")
    model = _interpretation_of(answer)
    notes = [n for n in proposal.get("notes") or () if not n.startswith(("Not enforced: ", "Assumed: "))]
    flagged = [n for n in notes if n.startswith(UNSUPPORTED_NOTES)]
    unsupported = list(dict.fromkeys([*flagged, *(i for i in model["unsupported"] if not _contradicts(i, proposal))]))
    guards = _guards_in(proposal)
    ambiguous = list(dict.fromkeys([*(i for i in model["ambiguous"] if not _contradicts(i, proposal)
                                      and not _reverted(i, proposal, guards)),
                                    *(n for n in notes if n not in flagged)]))
    return {"hard": hard, "soft": soft, "unsupported": unsupported, "ambiguous": ambiguous}


# Anthropic structured outputs accept at most 16 parameters that use anyOf or a type array per request (provider
# documentation, checked 2026-11-30); the nullable schema has 26. For those models every field stays present and
# "unset" is an empty value instead of null: "" for strings and choices, 0 for numbers, [] for lists (P8 final).
UNION_LIMITED_MODELS = ("anthropic/",)
UNION_LIMIT = 16


def union_free(model) -> bool:
    return str(getattr(model, "id", model) or "").startswith(UNION_LIMITED_MODELS)


def proposal_schema(*, exclusions: bool = False, unions: bool = True, instructions: bool = False) -> dict[str, Any]:
    """Strict JSON schema for the answer (P8b): every field present, null when the description does not set it.
    ``unions=False`` (Anthropic models): no null and no anyOf; an empty value means unset (see ``_unset``)."""
    genre_ids = sorted({**vocab.MOVIE_GENRES, **vocab.TV_GENRES})

    def nullable(schema: dict[str, Any]) -> dict[str, Any]:
        if not unions:
            return dict(schema, enum=["", *schema["enum"]]) if "enum" in schema and schema["type"] == "string" \
                else schema
        # P8b live: Anthropic rejected every request whose enums sat on a ["string", "null"] union (HTTP 400);
        # the planner has used anyOf for nullable enums since P4.3. Plain scalars keep the type union.
        if "enum" in schema or schema.get("type") in ("object", "array"):
            return {"anyOf": [schema, {"type": "null"}]}
        return dict(schema, type=[schema["type"], "null"])

    def obj(properties: dict[str, Any]) -> dict[str, Any]:
        return {"type": "object", "additionalProperties": False, "properties": properties,
                "required": list(properties)}

    ids = {"type": "array", "items": {"type": "integer", "enum": genre_ids}}
    level = {"type": "string", "enum": ["less", "balanced", "more"]}
    settings = {
        "intent": nullable({"type": "string", "enum": ["for_you", "discover", "themed", "trending"]}),
        "policy": nullable({"type": "string", "enum": ["interval", "static"]}),
        "hours": nullable({"type": "number"}),
        "genres": nullable(ids), "fixed_interests": nullable(ids),
        "language": nullable({"type": "string", "enum": sorted(vocab.LANGUAGE_ADJ)}),
        "country": nullable({"type": "string", "enum": sorted(vocab.COUNTRY_ADJ)}),
        "year_from": nullable({"type": "integer"}), "year_to": nullable({"type": "integer"}),
        "runtime_min": nullable({"type": "integer"}), "runtime_max": nullable({"type": "integer"}),
        "rating": nullable({"type": "number"}),
        "strategy_preferences": nullable(obj({k: nullable(level) for k in STRATEGY_PREFERENCES})),
    }
    if exclusions:
        settings["exclude_genres"] = nullable(ids)
    choices = {k: nullable({"type": "string", "enum": list(v)}) for k, v in CHOICES.items() if k != "ai_freedom"}
    texts = {"type": "array", "items": {"type": "string"}}
    fields = {
        "name": nullable({"type": "string"}),
        "media": nullable({"type": "array", "items": {"type": "string", "enum": ["movie", "series"]}}),
        "count": nullable({"type": "integer"}),
        "mode": nullable({"type": "string", "enum": ["dynamic", "guided", "fixed"]}),
        "settings": obj(settings), "choices": obj(choices),
        "interpretation": obj({kind: texts for kind in INTERPRETATION}),
    }
    if instructions:            # P12.3: shelf instructions (the P9 schema is unchanged without them)
        fields["instruction"] = nullable({"type": "string"})
        fields["instructions"] = nullable(texts)
    return obj(fields)


INSTRUCTION_RULES = (
    " instruction (shelves) / instructions (groups, one per listed shelf, in order; count must equal their number): "
    "what a shelf shows in the owner's words: premise, story, mood, setting or subject, 2-12 words (\"atmospheric "
    "small-town mysteries\", \"strangers trapped together who turn on each other\"). Curata searches a library of "
    "plot and article summaries for it, so moods and subjects belong here and count as soft, not unsupported. Never "
    "put titles, people, studios, streaming services, ids or URLs in it; years, languages and genres the description "
    "requires still go to settings. Leave it empty when the description names only genres, languages or years.")
BUILDER_PROMPT_VERSION_INSTRUCTIONS = "p12-builder-4"


def builder_prompt_version(instructions: bool) -> str:
    return BUILDER_PROMPT_VERSION_INSTRUCTIONS if instructions else BUILDER_PROMPT_VERSION


def system_message(*, exclusions: bool = False, unions: bool = True, instructions: bool = False) -> str:
    """Field semantics for the model. Everything it may set is in the vocabulary of the user message."""
    unset = "use null" if unions else "use an empty value (\"\" for text and choices, 0 for numbers, [] for lists)"
    exclude = ("exclude_genres: genre ids explicitly excluded by the description (hard) and supported by the "
               "selected media in genre_ids_by_media. Do not use broad genres as substitutes for specific content "
               "such as gore or jump scares. Put exclusions without a valid metadata filter in interpretation.unsupported. "
               if exclusions else
               "Excluded genres (\"no horror\") cannot be set: say so in a note. ")
    return (
        "You turn a Curata homepage description into configuration fields for a group of shelves (context.kind "
        "\"group\") or for one shelf (\"shelf\"). Answer with one JSON object in the response schema. Every field is "
        "present; " + unset + " for anything the description does not state. today is the current date: use it "
        "for \"this year\", \"recent\" or \"the last five years\" (release years). Never fill a field with a default: "
        "context shows the current configuration, not a suggestion, and tracker_connected only says whether "
        "personalization is possible. "
        "name: a short title in the owner's words. media: only when the description names films or series "
        "(groups and standalone shelves only). count: only when the description gives a number of shelves (groups "
        "only). mode (shelves only): dynamic (new themes each rotation), guided, fixed (one theme). "
        "Personalization (choices.discovery \"personalized\", intent \"for_you\") only when the description mentions "
        "viewing history, Trakt or the owner's taste. "
        "interpretation: list every requirement of the description, in the owner's words, under exactly one of: "
        "hard (set as a filter above), soft (set as a preference above), unsupported (cannot be enforced by these "
        "fields: moods, streaming services, people, studios, countries to avoid, anything without a field), "
        "ambiguous (you chose one reading; say which). Never let the fields imply an unsupported requirement is "
        "met. "
        "settings: genres = TMDB genre ids every shelf must match (hard: only when the description says \"only\", "
        "\"exclusively\" or \"nothing but\"); fixed_interests = preferred genre ids (soft: the default for genres "
        "the owner likes); " + exclude +
        "language = original language code (hard); country = production country code (hard); year_from/year_to = "
        "release years (hard); runtime_min/runtime_max in minutes; rating = minimum TMDB rating 0-10; "
        "intent (groups): for_you (personal, from viewing history), discover (exploration), themed (the whole group "
        "stays inside genres, language, country or years), trending (popular now); policy \"interval\" with hours = "
        "refresh interval in hours, or policy \"static\"; strategy_preferences = {watched|genres|creators|hidden_gems|"
        "exploration: less|balanced|more}. You can suggest an unstated strategy preference for separate review. "
        "choices: discovery = standard (no viewing history) or personalized (Trakt history; only when "
        "tracker_connected); balance = familiar|balanced|exploratory; rotation = new_themes|fixed_themes|none. "
        "Anime is genres [16] with language \"ja\". Never put an excluded genre in genres or fixed_interests. "
        "Genre filters cannot guarantee an absence of scary, gory or violent scenes or suitability for children. "
        "Streaming services and moods are not filters: list them as unsupported. Do not invent titles, people, ids, "
        "keywords or providers." + (INSTRUCTION_RULES if instructions else ""))


def today_utc(clock=None) -> date:
    """The request date: from the injected clock (tests and validation pin it), else the system clock (UTC)."""
    now = clock.time() if clock is not None else datetime.now(timezone.utc).timestamp()
    return datetime.fromtimestamp(now, timezone.utc).date()


def request_body(prompt: str, context: Mapping[str, Any], ai, *, tracker_connected: bool, model=None,
                 exclusions: bool = False, today: date | None = None,
                 instructions: bool | None = None) -> dict[str, Any]:
    """Exactly what is sent: the owner's description, the shelf or group context, today's date and a fixed
    vocabulary.

    No tracker history, watchlist, ratings, titles, ids or credentials are included; ``tracker_connected``
    is a single boolean so the model can avoid proposing personalization that cannot work."""
    from .config import provider_policy

    model = model or ai.models[0]
    settings = [key for key in SETTINGS if exclusions or key != "exclude_genres"]
    # with a strict schema the fields and their values are in the schema; the vocabulary keeps the names
    vocabulary = ({} if model.structured_outputs else
                  {"settings": settings, "choices": {k: list(v) for k, v in CHOICES.items()},
                   "shelf_modes": list(SHELF_MODES), "strategy_preferences": list(STRATEGY_PREFERENCES)})
    vocabulary |= {"genres": {str(k): v for k, v in sorted({**vocab.MOVIE_GENRES, **vocab.TV_GENRES}.items())},
                  "languages": dict(sorted(vocab.LANGUAGE_ADJ.items())),
                  "countries": dict(sorted(vocab.COUNTRY_ADJ.items()))}
    if exclusions:
        vocabulary["genre_ids_by_media"] = {"movie": sorted(vocab.MOVIE_GENRES), "series": sorted(vocab.TV_GENRES)}
    payload = {"description": " ".join(str(prompt).split())[:1200],
               "context": {"kind": context.get("kind"), "media": list(context.get("media") or ()),
                           "standalone": bool(context.get("standalone")), "type": context.get("type")},
               "today": (today or today_utc()).isoformat(),
               "tracker_connected": bool(tracker_connected), "vocabulary": vocabulary}
    if instructions is None:
        instructions = _instructions_on()      # P12.3: shelf instructions (p12-builder-4); off = the P9 request
    body = {"model": model.id, "messages": [{"role": "system", "content": system_message(
        exclusions=exclusions, unions=not (union_free(model) and model.structured_outputs),
        instructions=instructions)},
                                            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
            "max_tokens": min(BUILDER_MAX_OUTPUT, ai.budget.max_output_tokens),
            "response_format": ({"type": "json_schema", "json_schema": {"name": "curata_build_proposal", "strict": True,
                                                                         "schema": proposal_schema(
                                                                             exclusions=exclusions,
                                                                             unions=not union_free(model),
                                                                             instructions=instructions)}}
                                if model.structured_outputs else {"type": "json_object"}),
            "provider": provider_policy(model)}
    body.update(model.extra or {})       # e.g. {"reasoning": {"enabled": false}}: the preset's own settings
    for name in model.omit:
        body.pop(name, None)
    return body


def worst_cost(body: Mapping[str, Any], model) -> float:
    """Upper bound for one attempt: prompt estimated at 1 token per 3 characters plus 200, full output."""
    return model.cost(len(json.dumps(body, ensure_ascii=False)) // 3 + 200, int(body.get("max_tokens") or 0))


class _Refused(Exception):
    pass


def ask(prompt: str, context: Mapping[str, Any], ai, client, ledger, clock, *, tracker_connected: bool,
        admit=None, purpose: str = "builder", exclusions: bool = False,
        today: date | None = None, private_titles=None) -> tuple[Any | None, dict[str, Any]]:
    """One proposal request: the preset's models in order, all requiring ZDR. Every attempt is
    reserved in ``ledger`` before it is sent and settled after. ``admit(worst_usd) -> reason | None`` refuses an
    attempt (budget); a refusal ends the pass. Returns (parsed answer or None, diagnostics)."""
    from .openrouter import extract_json
    from .privacy import PrivateTitles
    diagnostics: dict[str, Any] = {"attempts": [], "cost_usd": 0.0, "seconds": 0.0}
    if not (private_titles or PrivateTitles()).permits(prompt):
        return None, diagnostics | {"skipped": "description stays local for viewing-history privacy"}
    today = today or today_utc(clock)
    for model in ai.models:
        body = request_body(prompt, context, ai, tracker_connected=tracker_connected, model=model,
                            exclusions=exclusions, today=today)
        worst = worst_cost(body, model)
        entries: list[int] = []

        def before(attempt: int, worst=worst, model=model, entries=entries) -> None:
            reason = admit(worst) if admit is not None else None
            if reason:
                raise _Refused(reason)
            entries.append(ledger.reserve(clock.time(), purpose, model.id, worst, "builder"))

        client.before_attempt = before
        completion, failure = None, None
        try:
            completion = client.complete(body)
        except _Refused as error:
            diagnostics["skipped"] = str(error)
            return None, diagnostics
        except Exception as error:          # next ZDR model or deterministic interpretation
            failure = error
        finally:
            client.before_attempt = None
        attempts = completion.attempts if completion is not None else getattr(failure, "attempts", [])
        for index, entry in enumerate(entries):
            info = attempts[index] if index < len(attempts) else {"outcome": "refused", "billable": False}
            if completion is not None and index == len(entries) - 1:
                cost = completion.cost_usd if completion.cost_usd is not None else \
                    model.cost(completion.prompt_tokens, completion.completion_tokens)
                ledger.settle(entry, "ok", cost, completion.prompt_tokens, completion.completion_tokens)
                diagnostics["cost_usd"] += cost
            elif info.get("billable"):
                ledger.settle(entry, str(info["outcome"]), worst)     # unknown outcome: assume charged
                diagnostics["cost_usd"] += worst
            else:
                ledger.settle(entry, str(info.get("outcome")), 0.0)
            diagnostics["seconds"] += float(info.get("seconds") or 0.0)
        record = {"model": model.id, "zdr": True, "outcome": "ok" if failure is None else type(failure).__name__}
        if failure is not None:     # P8 final: the provider's reason (P8b recorded only the class)
            record["error"] = " ".join(str(failure).split())[:300]
        diagnostics["attempts"].append(record)
        if failure is not None:
            continue                        # next model, with the same privacy policy
        diagnostics.update(request=body, model=model.id, prompt_tokens=completion.prompt_tokens,
                           completion_tokens=completion.completion_tokens, finish=completion.finish_reason)
        try:
            parsed = extract_json(completion.content)
        except Exception:
            parsed = None
        if isinstance(parsed, Mapping):
            return parsed, diagnostics
        record["outcome"] = "unreadable"
    diagnostics.setdefault("skipped", "no model produced a usable answer")
    return None, diagnostics


# ------------------------------------------------------------------ illustrative themes (no provider requests)

def illustrative_themes(proposal: Mapping[str, Any], context: Mapping[str, Any], *,
                        signals: PreferenceSignals | None = None, theme_context: Mapping[str, Any] | None = None,
                        today: date | None = None, limit: int = 6) -> list[dict[str, str]]:
    """Example shelf names the shared planner could produce for this proposal: offline, no provider request.

    Real shelves depend on the metadata found at refresh; these only illustrate the strategies."""
    settings = proposal.get("settings") or {}
    kind = settings.get("intent") or "for_you"
    scope: dict[str, Any] = {}
    if kind == "themed":
        if settings.get("genres") == [16] and settings.get("language") == "ja":
            scope = {"anime": True}
        else:
            scope = {k: settings[k] for k in ("language", "country") if settings.get(k)}
            if settings.get("genres"):
                scope["genres_any"] = list(settings["genres"])
    intent = GroupIntent(kind if kind in ("for_you", "discover", "themed", "trending") else "for_you", scope,
                         strategy_preferences=settings.get("strategy_preferences") or {},
                         interests=tuple(settings.get("fixed_interests") or settings.get("genres") or ()))
    taste = Taste.build(signals or PreferenceSignals(), theme_context)
    media = proposal.get("media") or context.get("media") or ["movie", "series"]
    out: list[dict[str, str]] = []
    for kind_ in media:
        m = MediaType(kind_)
        pool = ideas(intent, m, interest_taste(taste, intent.interests, m), today or date.today())
        if intent.interests:
            pool.sort(key=lambda i: -len(set(intent.interests) & set(i.params.get("genres_all") or ())))
        for idea in pool:
            title = idea.params.get("title") or _recipe_title(idea, m)
            if title and title not in {x["title"] for x in out}:
                out.append({"title": title, "media": kind_, "strategy": idea.family, "example": "true"})
            if len([x for x in out if x["media"] == kind_]) >= max(1, limit // len(media)):
                break
    return out[:limit]


def _recipe_title(idea, m: MediaType) -> str | None:
    from ..strategist import preview_title
    title = preview_title(idea.recipe, idea.params, m)
    return title if title and len(title.split()) > 1 else None
