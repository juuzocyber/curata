"""Deterministic claim checker for planner-written row titles.

A creative title is welcome; an untrue one is not. :func:`check_title` returns the list of
problems with a title for a canonical composed spec (empty = acceptable). The rules:

* shape: 4-60 characters, at most 10 words, no URLs, ids or unusual symbols;
* media noun matches the row type (no "Series" in a movie row and vice versa);
* no availability or platform claims (streaming services, "now streaming", 4K, theaters);
* no unsupported quality claims (awards, critics, acclaim, box office, rankings, "of all time"). TMDB ratings
  are audience ratings, so "Acclaimed" or "Celebrated" would imply critic or award recognition (P7.11);
* no personalization claims ("for you", "because"): composed themes are not personal;
* mode words need the matching mode ("Hidden/Underrated" -> gems, "Highly Rated/Best" ->
  acclaimed or gems, "Popular/Crowd-pleasing" -> popular or balanced, "New/Recent" -> a recent
  window, "Classic" -> released 20+ years ago);
* every year or decade named must match the spec's release window;
* every nationality/language named must match the spec's language or country, and a
  language/country restriction must be named;
* every genre word must be required by the spec (or disclosed among its alternatives), or be
  part of a resolved keyword;
* the title must be grounded: at least one descriptive anchor from the spec.

P8b (owner, 2026-11-30): creative but defensible.

* no brand or "-style" comparisons ("Disney-Style Adventures") unless the theme is restricted to that
  company (verified studio metadata);
* no status claims ("cult", "iconic", "legendary", "prestige", "must-see") unless a theme keyword backs them;
* tone and imagery words promise what viewers will feel or see: each needs a genre or keyword in the theme
  that carries it ("Tense" with Thriller, "Eerie" with Horror, "Paranoid" with keyword "conspiracy",
  "Slow-Burn" with keyword "slow burn"); "Brooding French Crime Dramas" is not substantiated;
* a subject phrase ("... with Sword Fights", "...: Heists & Cons", "... Under the Sea") must be carried by the
  theme's keywords.

:func:`repair_title` removes only the unsupported words or phrase and re-checks, so the rest of a creative
title survives ("Brooding French Crime Dramas of the 1970s" -> "French Crime Dramas of the 1970s").
Other unknown words stay allowed.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Mapping

from .. import vocab
from ..model import MediaType

MOVIE, SERIES = MediaType.MOVIE, MediaType.SERIES
MAX_LEN = 60

_ALLOWED = re.compile(r"[\w\s'’&:,.!?()\-–—/+]+", re.UNICODE)
_PLATFORM = re.compile(r"\b(netflix|hulu|prime video|amazon|disney\s*\+|disney plus|hbo|apple tv|peacock|paramount\s*\+?"
                       r"|crunchyroll|mubi|criterion|tubi|pluto|youtube|stremio|plex|jellyfin)\b", re.I)
_AVAILABILITY = re.compile(r"\b(stream(s|ing)?|available|watch(able)? now|free|leaving|just added|now playing|"
                           r"in theaters?|theatrical|on demand|rent(al)?|buy|4k|uhd|hdr|imax|dolby|download)\b", re.I)
_CLAIMS = re.compile(r"\b(critic(s|al|ally)?|awards?|award-winning|oscars?|academy|emmys?|golden globes?|bafta|cannes|"
                     r"acclaim(ed)?|critically|celebrated|palme|sundance|berlinale|festivals?|box[- ]office|record[- ]breaking|top\s?\d+|no\.\s?1|"
                     r"number one|of all time|ever|greatest|masterpieces?|banned|censored|controversial|viral|"
                     r"trending)\b|#\s?\d", re.I)
_PERSONAL = re.compile(r"\b(for you|you|your|yours|because|personal(ized)?|picked for)\b", re.I)
_URLISH = re.compile(r"(https?:|www\.|\.com\b|\btt\d{5,}|\btmdb\b|\bimdb\b|\bid\s*[:=#])", re.I)

_MODE_WORDS = {
    "gems": (re.compile(r"\b(hidden|underrated|overlooked|under[- ]the[- ]radar|lesser[- ]known|gems?|obscure|unsung|"
                        r"deep cuts?|sleepers?|undiscovered)\b", re.I), {"gems"}),
    "acclaimed": (re.compile(r"\b(highly[- ]rated|highest[- ]rated|top[- ]rated|best|finest|essentials?|"
                             r"standouts?|great)\b", re.I), {"acclaimed", "gems"}),
    "popular": (re.compile(r"\b(popular|crowd[- ]pleas\w*|hits?|blockbusters?|favou?rites|fan[- ]favou?rites?|"
                           r"beloved)\b", re.I), {"popular", "balanced"}),
}
_RECENT = re.compile(r"\b(new|newest|recent|latest|fresh|this year|current)\b", re.I)
_CLASSIC = re.compile(r"\b(classics?|vintage|old[- ]school|golden age|retro|timeless)\b", re.I)
_YEAR = re.compile(r"\b((?:18|19|20)\d\d)(s?)\b")
_SHORT_DECADE = re.compile(r"['’](\d)0s\b")
_DECADE_WORDS = {"twenties": 1920, "thirties": 1930, "forties": 1940, "fifties": 1950, "sixties": 1960,
                 "seventies": 1970, "eighties": 1980, "nineties": 1990}
_CENTURY = re.compile(r"\b(20th|21st)[- ]century\b", re.I)

_MOVIE_NOUNS = re.compile(r"\b(series|shows?|tv|television|seasons?|episodes?|sitcoms?|docuseries|miniseries|"
                          r"k-dramas?|telenovelas?)\b", re.I)
_SERIES_NOUNS = re.compile(r"\b(movies?|films?|cinema|features?|flicks?|motion pictures?)\b", re.I)

# word pattern -> (movie genre ids, series genre ids); an empty set means "only via a keyword"
_GENRE_WORDS: tuple[tuple[re.Pattern, frozenset[int], frozenset[int]], ...] = tuple(
    (re.compile(p, re.I), frozenset(mv), frozenset(tv)) for p, mv, tv in (
        (r"\baction\b", {28}, {10759}),
        (r"\badventures?\b", {12}, {10759}),
        (r"\b(animated|animation|cartoons?)\b", {16}, {16}),
        (r"\b(comed(y|ies)|comedic|funny|laughs?|sitcoms?|rom-?coms?)\b", {35}, {35}),
        (r"\b(crime|gangsters?|mob|mafia)\b", {80}, {80}),
        (r"\b(documentar(y|ies)|docs|docuseries)\b", {99}, {99}),
        (r"\b(drama|dramas|dramatic)\b", {18}, {18}),
        (r"\b(family|kids|children's)\b", {10751}, {10751, 10762}),
        (r"\b(fantasy|fantasies|fantastical)\b", {14}, {10765}),
        (r"\b(history|historical|period pieces?)\b", {36}, {10768}),
        (r"\b(horror|scary|terrifying|frights?|chillers?|slashers?)\b", {27}, set()),
        (r"\b(musicals?|music)\b", {10402}, set()),
        (r"\b(myster(y|ies)|whodunn?its?|detectives?)\b", {9648}, {9648}),
        (r"\b(romance|romances|romantic|love stor(y|ies))\b", {10749}, set()),
        (r"\b(sci-?fi|science fiction)\b", {878}, {10765}),
        (r"\b(thrillers?|suspense(ful)?)\b", {53}, set()),
        (r"\bwar\b", {10752}, {10768}),
        (r"\bwesterns?\b", {37}, {37}),
        (r"\bpolitic(s|al)\b", set(), {10768}),
    ))

# nationality word -> (language codes, country codes)
_NATIONS: dict[str, tuple[frozenset[str], frozenset[str]]] = {}


def _nation(word: str, langs=(), countries=()) -> None:
    old = _NATIONS.get(word.casefold(), (frozenset(), frozenset()))
    _NATIONS[word.casefold()] = (old[0] | frozenset(langs), old[1] | frozenset(countries))


for _code, _adj in vocab.LANGUAGE_ADJ.items():
    _nation(_adj.replace("-Language", ""), langs=[_code])
for _code, _adj in vocab.COUNTRY_ADJ.items():
    _nation(_adj, countries=[_code])
for _word, _langs, _countries in (
        ("American", ["en"], ["US"]), ("Hollywood", ["en"], ["US"]), ("Bollywood", ["hi"], ["IN"]),
        ("K-Drama", ["ko"], ["KR"]), ("K-Dramas", ["ko"], ["KR"]), ("Iranian", ["fa"], ["IR"]),
        ("Hong Kong", ["zh", "cn"], ["HK"]), ("Taiwanese", [], ["TW"]), ("Irish", [], ["IE"]),
        ("Russian", ["ru"], ["RU"]), ("Dutch", ["nl"], ["NL"]), ("Belgian", [], ["BE"]), ("Greek", ["el"], ["GR"]),
        ("Argentine", [], ["AR"]), ("Argentinian", [], ["AR"]), ("Chilean", [], ["CL"]), ("Colombian", [], ["CO"]),
        ("Cuban", [], ["CU"]), ("Brazilian", ["pt"], ["BR"]), ("Portuguese", ["pt"], ["PT"]), ("Finnish", ["fi"], ["FI"]),
        ("Icelandic", ["is"], ["IS"]), ("Czech", ["cs"], ["CZ"]), ("Hungarian", ["hu"], ["HU"]),
        ("Romanian", ["ro"], ["RO"]), ("Austrian", [], ["AT"]), ("Swiss", [], ["CH"]), ("Scottish", [], ["GB"]),
        ("Welsh", [], ["GB"]), ("English", ["en"], ["GB"]), ("Israeli", ["he"], ["IL"]), ("Nigerian", [], ["NG"]),
        ("Egyptian", ["ar"], ["EG"]), ("Arabic", ["ar"], []), ("Filipino", ["tl"], ["PH"]),
        ("Indonesian", ["id"], ["ID"]), ("Vietnamese", ["vi"], ["VN"]), ("Australian", [], ["AU"]),
        ("New Zealand", [], ["NZ"]), ("Canadian", [], ["CA"]), ("Nordic", [], []), ("Scandinavian", [], []),
        ("European", [], []), ("Asian", [], []), ("Latin American", [], []), ("African", [], []),
        ("Spanish-Language", ["es"], []), ("Chinese-Language", ["zh"], []), ("Mandarin", ["zh"], []),
        ("Cantonese", ["cn"], ["HK"]), ("Tamil", ["ta"], ["IN"]), ("Telugu", ["te"], ["IN"]),
):
    _nation(_word, _langs, _countries)
_NATION_RE = re.compile(r"(?<![\w-])(" + "|".join(sorted((re.escape(w) for w in _NATIONS), key=len, reverse=True))
                        + r")(?![\w-])", re.I)
_ANIME = re.compile(r"\banime\b", re.I)


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", text.casefold()) if len(t) >= 4}


def _spec_genres(p: Mapping[str, Any]) -> tuple[set[int], set[int]]:
    return set(p.get("genres_all", ())), set(p.get("genres_any", ()))


def check_title(title: str, p: Mapping[str, Any], media_type: MediaType, today: date) -> list[str]:
    problems: list[str] = []
    text = " ".join(str(title or "").split())
    if not 4 <= len(text) <= MAX_LEN:
        return [f"length {len(text)} outside 4..{MAX_LEN}"]
    if len(text.split()) > 10:
        problems.append("more than 10 words")
    if not _ALLOWED.fullmatch(text) or _URLISH.search(text):
        problems.append("unsupported characters, url or id")
    nouns = _MOVIE_NOUNS if media_type is MOVIE else _SERIES_NOUNS
    if (m := nouns.search(text)) and not (media_type is SERIES and m.group(0).casefold().startswith("k-drama")):
        problems.append(f"media noun {m.group(0)!r} contradicts a {media_type.value} row")
    for pattern, label in ((_PLATFORM, "platform"), (_AVAILABILITY, "availability claim"),
                           (_CLAIMS, "unsupported claim"), (_PERSONAL, "personalization claim")):
        if m := pattern.search(text):
            problems.append(f"{label} {m.group(0)!r}")

    mode = p.get("mode", "balanced")
    anchors = 0
    for name, (pattern, allowed) in _MODE_WORDS.items():
        if m := pattern.search(text):
            anchors += 1
            if mode not in allowed:
                problems.append(f"{m.group(0)!r} needs mode {'/'.join(sorted(allowed))}, theme is {mode}")
    low, high = p.get("year_from"), p.get("year_to")
    if m := _RECENT.search(text):
        anchors += 1
        if not (mode == "recent" or (low and low >= today.year - 2)):
            problems.append(f"{m.group(0)!r} needs a recent release window")
    if m := _CLASSIC.search(text):
        anchors += 1
        if not (high and high <= today.year - 20):
            problems.append(f"{m.group(0)!r} needs titles released 20+ years ago")

    # eras: each named period must contain the spec's whole window
    periods: list[tuple[int, int, str]] = []
    for m in _YEAR.finditer(text):
        year = int(m.group(1))
        periods.append((year, year + 9, m.group(0)) if m.group(2) else (year, year, m.group(0)))
    for m in _SHORT_DECADE.finditer(text):
        digit = int(m.group(1))
        start = (1900 if digit >= 2 else 2000) + digit * 10
        periods.append((start, start + 9, m.group(0)))
    for word, start in _DECADE_WORDS.items():
        if re.search(rf"\b{word}\b", text, re.I):
            periods.append((start, start + 9, word))
    for m in _CENTURY.finditer(text):
        periods.append((1900, 1999, m.group(0)) if m.group(1) == "20th" else (2000, 2099, m.group(0)))
    for start, end, label in periods:
        anchors += 1
        single = start == end
        # a single year must be a bound ("Since 1994", "of 2019") or adjacent to one ("Before 1970")
        if single and start not in {low, high, (high or -9) + 1, (low or -9) - 1}:
            problems.append(f"year {label!r} is not a bound of the theme's window")
        elif not single and not (low and high and start <= low and high <= end):
            problems.append(f"period {label!r} does not contain the theme's window {low}..{high}")
    if (low or high) and not periods and not _CLASSIC.search(text) and not _RECENT.search(text):
        problems.append("theme is restricted to an era the title does not name")

    # nationality and language
    named = [m.group(0) for m in _NATION_RE.finditer(text)]
    language, country = p.get("language"), p.get("country")
    for word in named:
        anchors += 1
        langs, countries = _NATIONS[word.casefold()]
        if not ((language and language in langs) or (country and country in countries)):
            problems.append(f"{word!r} does not match the theme's language/country")
    if (language or country) and not named and not _ANIME.search(text):
        if not (language == "en" and not country):
            problems.append("theme is restricted to a language/country the title does not name")
    if _ANIME.search(text):
        anchors += 1
        if not (16 in p.get("genres_all", ()) and language == "ja"):
            problems.append("'anime' needs Animation and Japanese original language")

    # genres
    required, alternatives = _spec_genres(p)
    keyword_tokens = set().union(*(_tokens(k) for k in p.get("keywords_any", ()))) if p.get("keywords_any") else set()
    mentioned_alternatives: set[int] = set()
    for pattern, movie_ids, series_ids in _GENRE_WORDS:
        m = pattern.search(text)
        if not m:
            continue
        anchors += 1
        ids = movie_ids if media_type is MOVIE else series_ids
        if ids & required:
            continue
        if ids & alternatives:
            mentioned_alternatives |= ids & alternatives
            continue
        if _tokens(m.group(0)) & keyword_tokens:
            continue
        problems.append(f"genre word {m.group(0)!r} is not required by the theme")
    if mentioned_alternatives and mentioned_alternatives != alternatives:
        problems.append("title names some but not all of the theme's alternative genres")

    if keyword_tokens & _tokens(text):
        anchors += 1
    if p.get("company"):
        if p["company"].casefold() in text.casefold():
            anchors += 1
        else:
            problems.append("theme is restricted to a company the title does not name")
    if p.get("runtime_max") and re.search(r"\b(minutes?|mins?|short|quick|brief)\b", text, re.I):
        anchors += 1
    if anchors == 0:
        problems.append("title is not grounded in the theme (no genre, era, place, keyword or mode)")
    problems += [problem for _, problem in claim_problems(text, p, media_type)]     # P8b
    return problems


# ------------------------------------------------------------------ P8b: brands, status claims, tone, subjects

_BRANDS = ("disney", "pixar", "dreamworks", "ghibli", "marvel", "lucasfilm", "warner", "universal", "a24",
           "blumhouse", "hammer", "toho", "shaw brothers", "laika", "aardman", "illumination", "amblin", "miramax",
           "lionsgate", "mgm", "bbc", "nickelodeon", "cartoon network", "searchlight", "focus features", "sony",
           "paramount", "columbia", "legendary pictures", "studiocanal", "gaumont", "toei", "kyoto animation")
_BRAND_RE = re.compile(r"\b(" + "|".join(re.escape(b) for b in _BRANDS) + r")\b", re.I)
_STYLE_RE = re.compile(r"\b[\w'’]+[- ](?:style|styled|esque|inspired)\b|\bin the (?:style|vein|spirit) of\b|\bà la\b",
                       re.I)
_STATUS_RE = re.compile(r"\b(cult(?:[- ]classics?| favou?rites?| hits?)?|legendary|iconic|landmark|groundbreaking|"
                        r"ground-breaking|seminal|must[- ](?:see|watch)|definitive|prestige|prestigious|revered|"
                        r"renowned|influential|game[- ]changing)\b", re.I)
# tone/imagery pattern -> (movie genres, series genres, keyword stems) that substantiate it
_TONES = tuple(
    (re.compile(p, re.I), frozenset(mv), frozenset(tv), kw) for p, mv, tv, kw in (
        (r"\b(eerie|creepy|chilling|spooky|haunting|sinister|unsettling|nightmarish|macabre)\b", {27}, set(),
         ("horror", "ghost", "haunt", "supernatural", "occult", "monster", "creature", "zombie", "vampire", "demon",
          "witch", "slasher")),
        (r"\b(tense|gripping|nail[- ]biting|edge[- ]of[- ](?:your|the)[- ]seat|pulse[- ]pounding|taut|"
         r"nerve[- ]shredding|high[- ]stakes)\b", {53}, {9648},
         ("thriller", "suspense", "heist", "manhunt", "hostage", "chase", "revenge", "kidnap", "conspiracy")),
        (r"\b(hilarious|light[- ]?hearted|playful|witty|zany|goofy|silly|quirky|offbeat)\b", {35}, {35},
         ("comedy", "satire", "parody")),
        (r"\b(feel[- ]good|heart[- ]?warming|wholesome|uplifting|charming|sweet|cozy|cosy|gentle|comforting|"
         r"warm[- ]hearted)\b", {10751}, {10751, 10762},
         ("feel good", "friendship", "coming of age", "holiday", "christmas", "small town", "cozy")),
        (r"\b(action[- ]packed|explosive|high[- ]octane|adrenaline[- ]\w+|hard[- ]hitting)\b", {28}, {10759},
         ("martial arts", "shootout", "car chase", "explosion")),
        (r"\b(epic|sweeping)\b", {12, 14, 36, 10752}, {10759, 10765, 10768}, ("epic", "battle", "quest", "empire")),
        (r"\b(mind[- ]bending|twisty|reality[- ]bending|trippy|cerebral|thought[- ]provoking|puzzling|surreal)\b",
         set(), set(), ("mind", "psycholog", "surreal", "time travel", "time loop", "dream", "twist", "paradox",
                        "reality", "simulat", "memory", "alternate", "parallel")),
        (r"\b(paranoid|paranoia)\b", set(), set(), ("paranoia", "conspiracy", "surveillance", "cover-up", "cover up")),
        (r"\b(dark|darker|bleak|grim|brooding|gritty|moody|somber|sombre|harrowing|brutal|noir)\b", set(), set(),
         ("noir", "dystop", "serial killer", "revenge", "organized crime", "gangster", "drug", "corruption",
          "post-apocalyptic", "psychological", "war crime", "bleak", "dark")),
        (r"\b(slow[- ]burn(?:ing)?|slowly|fast[- ]paced|breakneck|leisurely)\b", set(), set(),
         ("slow burn", "slow-burn")),
        (r"\b(coastal|seaside|small[- ]town|village|rural|urban|desert|arctic|island|underwater|suburban|backwoods|"
         r"frontier|wilderness|snowbound)\b", set(), set(),
         ("coast", "sea", "beach", "island", "small town", "village", "rural", "farm", "city", "desert", "arctic", "snow",
          "underwater", "ocean", "suburb", "wilderness", "frontier", "forest", "mountain")),
        (r"\b(atmospheric|dreamy|stylish|melanchol\w*|nostalgic|wistful|quiet|wintry|sun[- ]drenched|"
         r"rain[- ]soaked|neon[- ]?(?:soaked|lit)?|candle[- ]?lit|smoky)\b", set(), set(), ()),
    ))
_PHRASE_RE = re.compile(r"(?:(?<![\w-])(?:with|featuring|about|through|under|starring|involving|full of)(?=\s)"
                        r"(?!\s+the[- ]radar)|:)\s*(.+)$", re.I)
_SOFT_TOKENS = frozenset({"the", "and", "from", "since", "before", "after", "series", "movies", "films", "film",
                          "shows", "show", "everyone", "ages", "time", "times", "world", "around", "onward", "onwards",
                          "decades", "decade", "years"})


def _keyword_text(p: Mapping[str, Any]) -> str:
    return " ".join(str(k).casefold() for k in (p.get("keywords_any") or ()))


def _company_named(word: str, p: Mapping[str, Any]) -> bool:
    company = str(p.get("company") or "").casefold()
    word = word.casefold()
    return bool(company) and (word in company or company in word)


def _anchor_tokens(text: str) -> set[str]:
    """Tokens already governed by the other rules (genres, places, eras, modes, media nouns, tones)."""
    patterns = [g[0] for g in _GENRE_WORDS] + [_NATION_RE, _ANIME, _RECENT, _CLASSIC, _MOVIE_NOUNS, _SERIES_NOUNS]
    patterns += [pattern for pattern, _ in _MODE_WORDS.values()] + [t[0] for t in _TONES]
    found = set(_DECADE_WORDS)
    for pattern in patterns:
        for m in pattern.finditer(text):
            found |= set(re.findall(r"[a-z]+", m.group(0).casefold()))
    return found


def claim_problems(title: str, p: Mapping[str, Any], media_type: MediaType) -> list[tuple[str, str]]:
    """(offending text, problem) for the P8b rules; empty when the title is defensible."""
    text = " ".join(str(title or "").split())
    keywords = _keyword_text(p)
    keyword_words = re.findall(r"[a-z]+", keywords)
    genres = set(p.get("genres_all") or ()) | set(p.get("genres_any") or ())
    out: list[tuple[str, str]] = []
    for m in _STYLE_RE.finditer(text):
        head = re.split(r"[- ]", m.group(0))[0]
        if not _company_named(head, p):
            out.append((m.group(0), f"comparison {m.group(0)!r} is not a property of the theme"))
    for m in _BRAND_RE.finditer(text):
        if not _company_named(m.group(0), p) and not any(m.group(0).casefold() in o.casefold() for o, _ in out):
            out.append((m.group(0), f"brand {m.group(0)!r} without a matching company restriction"))
    for m in _STATUS_RE.finditer(text):
        if not (m.group(0).casefold().startswith("cult") and "cult" in keyword_words):
            out.append((m.group(0), f"status claim {m.group(0)!r} without evidence"))
    for pattern, movie_ids, series_ids, stems in _TONES:
        for m in pattern.finditer(text):
            ids = movie_ids if media_type is MOVIE else series_ids
            head = re.split(r"[- ]", m.group(0).casefold())[0]
            backed = bool(ids & genres) or any(stem in keywords for stem in stems) or \
                any(k.startswith(head[:5]) for k in keyword_words)
            if not backed:
                out.append((m.group(0), f"tone {m.group(0)!r} is not carried by the theme's genres or keywords"))
    phrase = _PHRASE_RE.search(text)
    if phrase:
        known = _anchor_tokens(phrase.group(1))
        content = [t for t in re.findall(r"[a-z]+", phrase.group(1).casefold())
                   if len(t) >= 4 and t not in _SOFT_TOKENS and t not in known and t.rstrip("s") not in known
                   and t.rstrip("s") not in _SOFT_TOKENS]
        if any(not any(k.startswith(t[:5]) or t.startswith(k[:5]) for k in keyword_words if len(k) >= 3)
               for t in content):
            out.append((phrase.group(0), f"phrase {phrase.group(0).strip()!r} promises content the theme does not "
                                         "filter"))
    return out


def repair_title(title: str, p: Mapping[str, Any], media_type: MediaType, today: date) -> tuple[str | None, list[str]]:
    """Remove only the unsupported words or phrase (P8b) and re-check the rest. Returns (title or None, removed)."""
    text = " ".join(str(title or "").split())
    problems = claim_problems(text, p, media_type)
    if not problems:
        return None, []
    removed, kept = [], []
    for offending, _ in sorted(problems, key=lambda x: -len(x[0])):
        if offending in text:
            # an era named inside a removed phrase still describes the theme ("...: Heists Since 2000")
            kept += re.findall(r"(?:\b(?:since|before|after|from|of the|in the)\s+)?(?:\b(?:19|20)\d\ds?\b|['’]\d0s\b)",
                               offending, re.I)
            text = text.replace(offending, " ")
            removed.append(offending.strip(" :"))
    text = " ".join([text, *kept]) if kept and not any(k in text for k in kept) else text
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([,:])", r"\1", text)
    for _ in range(2):
        text = re.sub(r"\s+\w+(?:ing|ly)$", "", text) if removed else text    # a verb left dangling by the removal
        text = re.sub(r"^[\s,:&–—-]+|[\s,:&–—-]+$", "", text)
        text = re.sub(r"^(?:and|with|of|the|for|from)\s+|\s+(?:and|with|of|the|for|from|&)$", "", text, flags=re.I)
    if len(text.split()) < 2 or check_title(text, p, media_type, today) or claim_problems(text, p, media_type):
        return None, removed
    return text[:1].upper() + text[1:], removed


# ------------------------------------------------------------------ P8 final: natural fallback names

# Keywords that describe how a title was made, not what it is about: never a title word.
_PRODUCTION_KEYWORD = re.compile(r"\b(based on|director|sequel|prequel|remake|credits?stinger|independent film|"
                                 r"anthology|miniseries|adaptation|duringcreditsstinger|aftercreditsstinger|"
                                 r"live action|black and white|silent film|short film)\b", re.I)
_BROAD = {MOVIE: frozenset({18, 35, 10749, 10751}), SERIES: frozenset({18, 35, 10751})}
_FILLER = frozenset({"of", "the", "and", "since", "before", "from", "in", "a", "an", "to", "under", "series", "movies",
                     "films", "shows", "cinema"})
# two-word keywords that read naturally as a lead word; other multi-word keywords stay out of the name
_ADJUNCT_PHRASES = {"small town": "Small-Town", "road trip": "Road-Trip", "found footage": "Found-Footage",
                    "martial arts": "Martial-Arts", "haunted house": "Haunted-House", "time loop": "Time-Loop",
                    "cosmic horror": "Cosmic-Horror", "space opera": "Space-Opera", "film noir": "Noir"}
# Editorial names for a single curated keyword: (keyword, required genre ids per media (any), name). Used only when the
# theme has no place, era, company or runtime the name would have to carry, and still checked like any title.
EDITORIAL_KEYWORDS = (
    ("small town", {MOVIE: {9648, 80, 53}, SERIES: {9648, 80}}, "Secrets in Small Towns"),
    ("time loop", {MOVIE: {878, 53, 9648, 35}, SERIES: {10765, 9648, 35}}, "Stuck in a Time Loop"),
    ("alternate reality", {MOVIE: {878, 53, 9648}, SERIES: {10765, 9648}}, "Reality Is Not What It Seems"),
    ("simulated reality", {MOVIE: {878, 53}, SERIES: {10765}}, "Reality Is Not What It Seems"),
    ("heist", {MOVIE: {80, 53, 28, 35}, SERIES: {80}}, "The Perfect Heist"),
    ("road trip", {MOVIE: {35, 18, 12}, SERIES: {35, 18}}, "Life on the Road"),
)


def _keyword_adjunct(keyword: str) -> str | None:
    """A keyword as a noun adjunct ("Cooking Mysteries", "Small-Town Mysteries"), or None when it would read badly."""
    from ..composed import KEYWORD_ADJ
    k = " ".join(str(keyword).casefold().split())
    if k in KEYWORD_ADJ or k in _ADJUNCT_PHRASES:
        return KEYWORD_ADJ.get(k) or _ADJUNCT_PHRASES[k]
    if " " in k or _PRODUCTION_KEYWORD.search(k) or not k.isalpha():
        return None
    return k[:1].upper() + k[1:]


def _curated_lead(keyword: str) -> bool:
    from ..composed import KEYWORD_ADJ
    k = " ".join(str(keyword).casefold().split())
    return k in KEYWORD_ADJ or k in _ADJUNCT_PHRASES


def _natural_core(p: Mapping[str, Any], m: MediaType, single: bool = False) -> str:
    """At most two genres (one with ``single``), a hand-titled blend when one fits: never "Drama Crime Romance
    Movies"."""
    from ..composed import _genre_core
    from ..recipes import GENRE_BLENDS
    g_all = [int(g) for g in p.get("genres_all") or ()]
    if len(g_all) < 2 or p.get("genres_any") or (p.get("language") == "ja" and 16 in g_all):
        return _genre_core(p, m)
    for (a, b), title in GENRE_BLENDS[m].items():
        if a in g_all and b in g_all and not (single and len(title.split()) > 2):
            return title
    # two genres stay two ("Comedy Mystery Series"); three or more keep the sharpest (broad genres go first)
    sharp = g_all if len(g_all) == 2 and not single else [g for g in g_all if g not in _BROAD[m]] or g_all[:1]
    # the genre with a real noun ("Thrillers", "Mysteries") ends the name: "Crime Thrillers", not "Thriller Crime Movies"
    sharp.sort(key=lambda g: not vocab.genre_phrase(m, g).endswith((" Movies", " Films", " Series")))
    if len(sharp) >= 2 and not single:
        return f"{vocab.genre_adj(m, sharp[0])} {vocab.genre_phrase(m, sharp[1])}"
    return vocab.genre_phrase(m, sharp[-1])


def _content_words(title: str) -> int:
    return sum(w.casefold() not in _FILLER for w in re.findall(r"[\w'’-]+", title))


def natural_title(p: Mapping[str, Any], m: MediaType, today: date, *, mode_word: bool = True) -> str:
    """A curated-sounding, literally true name for a theme whose AI title is missing or failed validation.

    Unlike ``compose_title`` (the deterministic engine's names, unchanged), it names at most two genres, turns a
    single subject keyword into a lead word ("Cooking Mystery Series" rather than "...: Cooking"), leaves out
    production keywords and drops the mode word from a long title. Place, era, company and runtime stay: a title must
    name them. Falls back to ``compose_title`` when the result does not pass the title checks."""
    from ..composed import compose_title
    keywords = [str(k) for k in p.get("keywords_any") or ()]
    plain = not any(p.get(k) for k in ("language", "country", "year_from", "year_to", "company", "runtime_max"))
    genres = {int(g) for g in (p.get("genres_all") or ())} | {int(g) for g in (p.get("genres_any") or ())}
    if plain and len(keywords) == 1:
        for keyword, needs, name in EDITORIAL_KEYWORDS:
            if keywords[0].casefold() == keyword and genres & needs[m] and not check_title(name, p, m, today):
                return name
    prefix = {"gems": "Underrated", "acclaimed": "Highly Rated", "popular": "Popular", "recent": "New"}.get(
        p.get("mode", "balanced"), "") if mode_word else ""
    anime = p.get("language") == "ja" and 16 in (p.get("genres_all") or ())
    english = p.get("language") == "en" and not p.get("country")      # the default: never "English-Language ..."
    nation = "" if anime or english else (vocab.LANGUAGE_ADJ.get(p["language"], "") if p.get("language") else
                               vocab.COUNTRY_ADJ.get(p["country"], "") if p.get("country") else "")
    lead = _keyword_adjunct(keywords[0]) if len(keywords) == 1 else None
    if lead and nation and not _curated_lead(keywords[0]):
        lead = None             # "French Paris Crime Dramas": beside a place, only curated lead words read well
    core = _natural_core(p, m, single=lead is not None)
    low, high = p.get("year_from"), p.get("year_to")
    era = (f" of the {low}s" if low and high and low % 10 == 0 and high == low + 9 else
           f" of {low}" if low and high and low == high else f", {low}-{high}" if low and high else
           f" Since {low}" if low else f" Before {high + 1}" if high else "")
    tail = era + (f" from {p['company']}" if p.get("company") else "") + \
        (f" Under {p['runtime_max'] + 1} Minutes" if p.get("runtime_max") else "")
    body = " ".join(x for x in (nation, lead, core) if x)
    title = f"{prefix} {body}{tail}".strip() if prefix else body + tail
    if prefix and (len(title.split()) > 8 or prefix == "Popular" and len(title.split()) > 6):
        title = body + tail        # a long name loses its mode word first (still true: the filter is unchanged)
    if check_title(title, p, m, today):
        return compose_title(p, m)
    return title


def best_repair(proposed: str, p: Mapping[str, Any], m: MediaType, today: date) -> tuple[str, str, list[str]]:
    """(title, outcome, removed) for an AI title that failed validation. outcome: "repaired" (the AI's own words,
    minus the unsupported part) or "replaced" (a natural name). A repair that flattens the title below the natural
    name ("Slow-Burn Mystery Series" -> "Mystery Series" when the theme also has a keyword) gives way to it."""
    repaired, removed = repair_title(proposed, p, m, today)
    natural = natural_title(p, m, today)
    # the AI's words win unless the repair left a one-word subject ("Mystery Series"): never flattened twice
    if repaired and (_content_words(repaired) >= 2 or
                     _content_words(repaired) >= _content_words(natural_title(p, m, today, mode_word=False))):
        return repaired, "repaired", removed
    return natural, "replaced", removed


# ------------------------------------------------------------------ P12.2 described themes

def _stem(token: str) -> str:
    return token[:5]


def described_title_problems(title: str, p: Mapping[str, Any], media_type: MediaType, today: date) -> list[str]:
    """Problems with a title for a ``described`` theme (P12.2): the same claim rules as composed titles, and every
    content word must be grounded in the theme's own description or its hard facets (genres, language, years, mode).
    The description is what the library searches, so a title word it does not contain is a promise nothing checks."""
    problems: list[str] = []
    t = " ".join(str(title or "").split())
    if not 4 <= len(t) <= MAX_LEN or len(t.split()) > 10 or not _ALLOWED.fullmatch(t) or _URLISH.search(t):
        return ["title shape (4-60 characters, at most 10 words, plain text)"]
    if _PLATFORM.search(t) or _AVAILABILITY.search(t):
        problems.append("availability or platform claim")
    if _CLAIMS.search(t) or _STATUS_RE.search(t) or _BRAND_RE.search(t) or _STYLE_RE.search(t):
        problems.append("unsupported quality, status or brand claim")
    if _PERSONAL.search(t):
        problems.append("personalization claim")
    if _MODE_WORDS["gems"][0].search(t) and not p.get("gems"):
        problems.append("hidden-gem words need the gems bounds")
    if _MODE_WORDS["acclaimed"][0].search(t) and not (p.get("gems") or p.get("rating_min")):
        problems.append("rating words need a rating floor")
    if _MODE_WORDS["popular"][0].search(t):
        problems.append("popularity words are not filtered by a described theme")
    low = int(str(p.get("date_min"))[:4]) if p.get("date_min") else None
    high = int(str(p.get("date_max"))[:4]) if p.get("date_max") else None
    if _RECENT.search(t) and not (low and low >= today.year - 3):
        problems.append("recency words need a recent release window")
    if _CLASSIC.search(t) and not (high and high <= today.year - 20):
        problems.append("classic words need titles 20+ years old")
    years = [int(y) for y, _s in _YEAR.findall(t)] + [1900 + int(d) * 10 if int(d) >= 3 else 2000 + int(d) * 10
                                                       for d in _SHORT_DECADE.findall(t)]
    years += [y for w, y in _DECADE_WORDS.items() if re.search(rf"\b{w}\b", t, re.I)]
    for y in years:
        if low is None and high is None or (low and y + 9 < low) or (high and y > high):
            problems.append(f"{y} is outside the theme's release window")
    lang = p.get("lang")
    named = {m.group(1).casefold() for m in _NATION_RE.finditer(t)}
    for word in named:
        langs, _countries = _NATIONS.get(word, (frozenset(), frozenset()))
        if not lang or lang not in langs:
            problems.append(f"{word!r} is not the theme's language filter")
    if lang and not p.get("anime") and not any(lang in _NATIONS.get(w, ((), ()))[0] for w in named):
        problems.append("the language filter must be named")
    if p.get("anime") and not _ANIME.search(t) and not named:
        problems.append("an anime theme must say so")
    if media_type is MediaType.MOVIE and _MOVIE_NOUNS.search(t) or media_type is MediaType.SERIES and _SERIES_NOUNS.search(t):
        problems.append("wrong media noun")
    # grounding: content words come from the description or a facet
    grounded = {_stem(x) for x in _tokens(str(p.get("q") or ""))}
    names = vocab.genre_names(media_type)
    for g in (*p.get("genres_all", ()), *p.get("genres_any", ())):
        grounded |= {_stem(x) for x in _tokens(names.get(int(g), ""))}
    soft = {_stem(x) for x in _SOFT_TOKENS} | {_stem(x) for x in ("anime", "stories", "tales", "picks")}
    for token in _tokens(t):
        if re.fullmatch(r"\d+s?", token) or _stem(token) in grounded or _stem(token) in soft or token in named:
            continue
        if any(rx.search(token) for rx, _modes in _MODE_WORDS.values()) or _RECENT.search(token) \
                or _CLASSIC.search(token) or token in _DECADE_WORDS or _NATION_RE.fullmatch(token):
            continue
        problems.append(f"{token!r} is not in the description or the facets")
    return problems
