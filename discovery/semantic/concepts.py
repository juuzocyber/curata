"""Semantic concept shelves: themes defined by story, mood or premise rather than a genre or keyword.

They exist only while a discovery library is installed (without one, the engine never offers them). Each
concept keeps hard, verifiable constraints (genres, language, vote and rating floors) and takes its titles from
semantic retrieval over Wikipedia story text; the shelf name is the claim, so a concept whose evidence did not
hold up in evaluation is disabled rather than shown (``enabled=False`` with the measured reason).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..model import MediaType

MOVIE, SERIES = MediaType.MOVIE, MediaType.SERIES


@dataclass(frozen=True)
class Concept:
    key: str
    title: str
    query: str
    media_types: frozenset = frozenset({MOVIE, SERIES})
    genres_movie: tuple[int, ...] = ()          # all required
    genres_tv: tuple[int, ...] = ()
    any_movie: tuple[int, ...] = ()             # at least one required
    any_tv: tuple[int, ...] = ()
    language: str | None = None
    non_english: bool = False
    taste_genres: frozenset[int] = field(default_factory=frozenset)   # who the idea suits (strategist)
    genres_none: tuple[int, ...] = ()           # genres that contradict the concept's tone (P11.7)
    enabled: bool = True
    note: str = ""
    editorial: bool = False                      # P11.9 catalogue (discovery.curation "editorial" switch)


CONCEPTS: dict[str, Concept] = {c.key: c for c in (
    Concept("philosophical_anime", "Philosophical Anime",
            "anime that explores philosophical questions about existence, identity, consciousness and what it "
            "means to be human", genres_movie=(16,), genres_tv=(16,), language="ja", taste_genres=frozenset({16})),
    Concept("morally_complex_crime", "Morally Complex Crime Thrillers",
            "a crime thriller about morally ambiguous people, corruption and impossible ethical choices",
            genres_movie=(80,), genres_tv=(80,), taste_genres=frozenset({80, 53})),
    Concept("small_town_mysteries", "Unsettling Small-Town Mysteries",
            "an unsettling mystery in a small, isolated town whose residents hide dark secrets",
            any_movie=(9648, 53, 27), any_tv=(9648, 80, 10765), taste_genres=frozenset({9648, 80, 53, 27})),
    Concept("obsession", "Stories of Obsession",
            "a story about an all-consuming obsession that slowly destroys the person who holds it",
            any_movie=(18, 53), any_tv=(18, 80), taste_genres=frozenset({18, 53}), enabled=False,
            note="P11.6 live: 0.60 relevant in the top 10 but 0.22 at 11-20 (deterministic 0.50 / 0.80); "
                 "too many false titles for the claim"),
    Concept("atmospheric_international", "Atmospheric International Cinema",
            "a slow, atmospheric and contemplative film with striking imagery, long silences and a haunting mood",
            media_types=frozenset({MOVIE}), non_english=True, any_movie=(18,), taste_genres=frozenset({18})),
    Concept("reality_illusion", "Reality Is Not What It Seems",
            "a story in which reality turns out to be an illusion, a simulation, a dream or a false memory",
            any_movie=(878, 53, 9648), any_tv=(10765, 9648), taste_genres=frozenset({878, 10765, 9648, 53})),
    Concept("mind_bending_scifi", "Mind-Bending Science Fiction",
            "mind-bending science fiction about time, memory, consciousness or alternate realities",
            genres_movie=(878,), genres_tv=(10765,), taste_genres=frozenset({878, 10765})),
    Concept("conspiracies", "Political and Corporate Conspiracies",
            "a conspiracy thriller in which someone uncovers political or corporate corruption and a cover-up",
            any_movie=(53, 18, 80), any_tv=(18, 80, 9648), taste_genres=frozenset({53, 18, 80})),
    Concept("psychological_battles", "Psychological Battles",
            "a tense psychological battle of wits in which two clever opponents try to outthink and manipulate "
            "each other", any_movie=(53, 80, 9648, 18), any_tv=(80, 9648, 18, 10765),
            taste_genres=frozenset({53, 80, 9648}), enabled=False,
            note="P11.6 live: 0.50 relevant in the top 10 and 0.12 at 11-20, below the deterministic 0.60; "
                 "the story text rarely describes a battle of wits"),
    Concept("slow_burn_mysteries", "Slow-Burn Mysteries",
            "a slow-burn mystery in which a disturbing secret is gradually and patiently uncovered",
            genres_movie=(9648,), genres_tv=(9648,), taste_genres=frozenset({9648, 53, 80}),
            # P11.6 live: the false titles were comedic mysteries (Manhattan Murder Mystery, Knives Out, a comedic
            # Detective Conan film). Comedy and family titles contradict "slow-burn"; serious anime stays eligible.
            genres_none=(35, 10751, 10762)),
    # ---- P11.9 editorial catalogue: specific story concepts with natural names. Each keeps hard genre constraints
    # and excludes the tones that contradict it (comedy, family, children's), so the name stays a true claim.
    Concept("mind_games", "Psychological Mind Games",
            "characters locked in a psychological game of manipulation and deception, each trying to outwit and "
            "deceive the other", any_movie=(53, 80, 9648, 18), any_tv=(80, 9648, 18, 10765),
            taste_genres=frozenset({53, 80, 9648}), genres_none=(35, 10751, 10762), editorial=True),
    Concept("survival", "Stories of Survival Against the Odds",
            "a gripping survival story in which people fight to stay alive against nature, disaster or "
            "overwhelming odds", any_movie=(12, 53, 18, 28), any_tv=(18, 10759, 10765),
            taste_genres=frozenset({12, 53, 18, 28, 10759}), genres_none=(35, 10751, 10762), editorial=True),
    Concept("twists_betrayals", "Crime Thrillers With Twists and Betrayals",
            "a crime thriller full of double-crosses, betrayals and plot twists in which nobody can be trusted",
            genres_movie=(80,), genres_tv=(80,), any_movie=(53, 9648, 18), any_tv=(18, 9648, 10759),
            taste_genres=frozenset({80, 53}), genres_none=(35, 10751, 10762), editorial=True),
    Concept("dystopia", "Dystopian Futures",
            "a dystopian future society ruled by an oppressive regime that controls people's lives, and those who "
            "rebel against it", any_movie=(878, 18), any_tv=(10765, 18), taste_genres=frozenset({878, 10765}),
            genres_none=(35, 10751, 10762), editorial=True),
    Concept("timelines", "Time Loops and Tangled Timelines",
            "a story about a time loop or time travel in which tangled timelines, paradoxes and altered pasts "
            "intertwine", any_movie=(878, 9648, 53), any_tv=(10765, 9648),
            taste_genres=frozenset({878, 10765, 9648}), genres_none=(35, 10751, 10762), editorial=True),
    Concept("anime_mind", "Anime That Gets Inside Your Head",
            "a dark psychological anime about the human mind, trauma, manipulation, madness and unreliable "
            "perception", genres_movie=(16,), genres_tv=(16,), language="ja", taste_genres=frozenset({16}),
            genres_none=(35, 10751, 10762), editorial=True),
    Concept("supernatural_battles", "Supernatural Action Anime",
            "an anime in which fighters with supernatural powers battle demons, curses, spirits or monsters",
            genres_movie=(16,), genres_tv=(16,), any_movie=(28, 14), any_tv=(10759, 10765), language="ja",
            taste_genres=frozenset({16}), genres_none=(10751, 10762), editorial=True),
    Concept("revenge", "Tales of Revenge",
            "a revenge story in which a wronged person meticulously plans and carries out vengeance against those "
            "who hurt them", any_movie=(53, 80, 18, 28), any_tv=(80, 18, 10759),
            taste_genres=frozenset({53, 80, 28}), genres_none=(35, 10751, 10762), editorial=True),
    Concept("post_apocalypse", "Life After the Apocalypse",
            "survivors struggle to live in a post-apocalyptic world after the collapse of civilization",
            any_movie=(878, 18, 28, 27), any_tv=(10765, 18), taste_genres=frozenset({878, 10765, 27}),
            genres_none=(35, 10751, 10762), editorial=True),
    Concept("philosophical_scifi", "Philosophical Science Fiction",
            "science fiction that explores philosophical questions about consciousness, identity, artificial "
            "intelligence and what it means to be human", genres_movie=(878,), genres_tv=(10765,),
            taste_genres=frozenset({878, 10765}), genres_none=(35, 10751, 10762), editorial=True),
    Concept("political_intrigue", "Political Intrigue and Power Struggles",
            "political intrigue, scheming and ruthless power struggles among rulers, noble families or governments",
            any_movie=(18, 36, 53), any_tv=(18, 10768), taste_genres=frozenset({18, 36, 10768}),
            genres_none=(35, 10751, 10762), editorial=True),
    Concept("psychological_horror", "Psychological Horror",
            "psychological horror in which the fear comes from the mind: paranoia, grief, madness and creeping "
            "dread", genres_movie=(27,), any_tv=(9648, 10765, 18), taste_genres=frozenset({27}),
            genres_none=(35, 10751, 10762), editorial=True),
    Concept("supernatural_mysteries", "Supernatural Mysteries",
            "a mystery in which strange supernatural events, spirits or curses must be investigated and explained",
            any_movie=(9648, 27, 14), any_tv=(9648, 10765), taste_genres=frozenset({9648, 27, 10765, 14}),
            genres_none=(35, 10751, 10762), editorial=True),
    Concept("detectives", "Detectives on the Case",
            "a detective or police investigator methodically investigates a complex murder case", genres_movie=(80,),
            genres_tv=(80,), any_movie=(9648, 18, 53), any_tv=(9648, 18), taste_genres=frozenset({80, 9648}),
            genres_none=(35, 10751, 10762), editorial=True),
)}


# P11.9: concepts whose shelves share many titles. Two of one family on a page read as one subject (the planner's
# subject and similarity rules see the family), so "Mind-Bending Science Fiction" and "Time Loops and Tangled
# Timelines" do not both appear beside each other.
FAMILIES = {
    "mind": ("reality_illusion", "mind_bending_scifi", "timelines", "philosophical_scifi"),
    "anime_mind": ("philosophical_anime", "anime_mind"),
    "crime": ("morally_complex_crime", "twists_betrayals", "detectives", "conspiracies", "mind_games", "revenge",
              "psychological_battles"),
    "dread": ("psychological_horror", "small_town_mysteries", "slow_burn_mysteries", "obsession",
              "supernatural_mysteries"),
    "collapse": ("dystopia", "post_apocalypse", "survival"),
}
FAMILY_OF = {key: family for family, keys in FAMILIES.items() for key in keys}
# keyword themes (discovery.recipes.THEMES) a concept replaces when a library is active: the concept keeps hard
# tone exclusions the keyword theme lacks ("Time Travel Stories" mixed Dark with Doraemon and Regular Show)
COVERS = {"time_travel": "timelines", "dystopia": "dystopia", "survival": "survival",
          "post_apocalyptic": "post_apocalypse", "revenge": "revenge"}


# P11.10: Wikidata genre/subject terms that corroborate a concept for titles whose story match is good but not
# close (0.06-0.10 below the concept's best match): a title there needs one of these facts to stay on the shelf.
EVIDENCE = {
    "timelines": ("time travel", "time loop", "time-travel", "parallel universe", "alternate history", "time paradox"),
    "mind_bending_scifi": ("science fiction", "cyberpunk", "time travel", "virtual reality", "parallel universe",
                           "psychological thriller"),
    "reality_illusion": ("virtual reality", "dream", "simulated reality", "psychological thriller", "memory",
                         "illusion", "mystery", "neo-noir", "surreal"),
    "philosophical_scifi": ("science fiction", "cyberpunk", "artificial intelligence", "philosoph", "dystopi"),
    "philosophical_anime": ("science fiction", "cyberpunk", "philosoph", "psychological", "mystery", "drama"),
    "anime_mind": ("psychological", "thriller", "horror", "mystery", "dark fantasy", "seinen", "cyberpunk"),
    "supernatural_battles": ("supernatural", "dark fantasy", "action", "shōnen", "shonen", "demon", "fantasy"),
    "survival": ("survival", "disaster", "adventure", "post-apocalyptic"),
    "dystopia": ("dystopia", "dystopian", "cyberpunk", "totalitarian"),
    "post_apocalypse": ("post-apocalyptic", "apocalyptic", "zombie", "dystopia"),
    "psychological_horror": ("psychological horror", "psychological thriller", "horror"),
    "detectives": ("detective", "police procedural", "crime", "mystery", "whodunit", "neo-noir"),
    "twists_betrayals": ("crime", "neo-noir", "heist", "gangster", "thriller", "caper"),
    "morally_complex_crime": ("crime", "neo-noir", "gangster", "thriller", "drama"),
    "mind_games": ("psychological thriller", "thriller", "gambling", "game", "con artist"),
    "revenge": ("revenge", "vengeance", "thriller", "crime"),
    "conspiracies": ("conspiracy", "political thriller", "espionage", "thriller", "political"),
    "political_intrigue": ("political", "historical", "intrigue", "war", "period drama"),
    "small_town_mysteries": ("mystery", "thriller", "horror", "crime"),
    "supernatural_mysteries": ("supernatural", "mystery", "horror", "ghost", "occult", "fantasy"),
    "slow_burn_mysteries": ("mystery", "thriller", "neo-noir", "crime"),
    "atmospheric_international": ("drama", "art film", "arthouse"),
}


# P11.10 compositional themes: a supported concept combined with ONE attribute. Names are written per concept and
# attribute (never generated word by word); a concept without a template for an attribute is not combined with it.
# {lang} = language adjective, {noun} = "Movies" / "Series".
COMPOSE = {
    "twists_betrayals": {"lang": "{lang} Crime Thrillers With Twists and Betrayals",
                         "gems": "Underrated Crime Thrillers With Twists and Betrayals",
                         "modern": "Modern Crime Thrillers With Twists and Betrayals"},
    "conspiracies": {"lang": "{lang} Crime and Conspiracy Thrillers", "modern": "Modern Conspiracy Thrillers"},
    "morally_complex_crime": {"modern": "Modern Morally Complex Crime Thrillers"},
    "psychological_horror": {"lang": "{lang} Psychological Horror", "anime": "Psychological Horror Anime",
                             "gems": "Hidden Gems in Psychological Horror"},
    "mind_games": {"lang": "{lang} Psychological Mind Games", "anime": "Anime Mind Games"},
    "mind_bending_scifi": {"anime": "Psychological Sci-Fi Anime", "lang": "{lang} Mind-Bending Science Fiction"},
    "post_apocalypse": {"gems": "Underrated Post-Apocalyptic {noun}", "anime": "Post-Apocalyptic Anime",
                        "lang": "{lang} Post-Apocalyptic Stories"},
    "dystopia": {"anime": "Dystopian Anime", "gems": "Underrated Dystopian {noun}"},
    "survival": {"lang": "{lang} Survival Stories", "gems": "Underrated Survival Stories"},
    "detectives": {"anime": "Detective Anime", "lang": "{lang} Detective Stories"},
    "revenge": {"lang": "{lang} Revenge Thrillers", "anime": "Anime Revenge Stories"},
    "timelines": {"anime": "Time Loop and Time Travel Anime"},
    "small_town_mysteries": {"lang": "{lang} Small-Town Mysteries"},
    "supernatural_mysteries": {"anime": "Supernatural Mysteries in Anime", "lang": "{lang} Supernatural Mysteries"},
    "slow_burn_mysteries": {"lang": "{lang} Slow-Burn Mysteries"},
    "political_intrigue": {"lang": "{lang} Political Intrigue and Power Struggles"},
}
LANG_ADJ = {"ko": "Korean", "ja": "Japanese", "fr": "French", "es": "Spanish-Language", "de": "German",
            "it": "Italian", "zh": "Chinese", "hi": "Hindi", "da": "Danish", "sv": "Swedish", "no": "Norwegian",
            "pt": "Portuguese-Language", "th": "Thai", "tr": "Turkish", "fa": "Iranian", "pl": "Polish"}
LANG_FACT = {"ko": ("korean",), "ja": ("japanese",), "fr": ("french",), "es": ("spanish",), "de": ("german",),
             "it": ("italian",), "zh": ("chinese", "cantonese"), "hi": ("hindi",), "da": ("danish",),
             "sv": ("swedish",), "no": ("norwegian",), "pt": ("portuguese",), "th": ("thai",), "tr": ("turkish",),
             "fa": ("persian",), "pl": ("polish",)}
GEMS = {"movie": (50, 2500, 7.0), "series": (25, 800, 7.3)}   # the composed recipe's hidden-gem bounds


def composed_title(key: str, params, media_type: MediaType) -> str | None:
    """The truthful name of a concept with one attribute, or None when that combination has no written name."""
    templates = COMPOSE.get(key) or {}
    noun = "Movies" if media_type is MOVIE else "Series"
    if params.get("lang"):
        t = templates.get("lang")
        return t.format(lang=LANG_ADJ[params["lang"]], noun=noun) if t and params["lang"] in LANG_ADJ else None
    for attr in ("anime", "gems", "modern"):
        if params.get(attr):
            t = templates.get(attr)
            return t.format(noun=noun) if t else None
    return None


_INDEX: dict = {}


def attribute_index(snap) -> dict:
    """(shard, row) -> (language codes, anime, year) for every library title, built once per library version
    (P11.10: compositional filters read this instead of one database row per search hit; P12: release year)."""
    memo = (id(snap), snap.package, snap.version)
    if memo in _INDEX:
        return _INDEX[memo]
    import json
    reverse = [(code, needle) for code, needles in LANG_FACT.items() for needle in needles]
    index = {}
    for si, sh in enumerate(snap.shards):
        with sh.lock:
            rows = sh.db.execute("SELECT row, kind, facts, year FROM titles").fetchall()
        for row, kind, facts, year in rows:
            langs = " ".join((json.loads(facts or "{}").get("language") or ())).casefold()
            codes = frozenset(code for code, needle in reverse if needle in langs)
            index[(si, row)] = (codes, "anime" in str(kind or ""), int(year) if year else None)
    _INDEX.clear()
    _INDEX[memo] = index
    return index


def loc_ok(snap, loc, params) -> bool:
    """fact_ok for a library location, through the attribute index."""
    codes, anime, year = attribute_index(snap).get(loc, (frozenset(), False, None))
    if params.get("years") and year is not None:
        # P12: a release-year bound (from, to), with the library's year tolerance; an unknown year is kept (TMDB
        # decides at hydration)
        low, high = params["years"]
        if (low and year < low - YEAR_SLACK) or (high and year > high + YEAR_SLACK):
            return False
    if params.get("lang"):
        return params["lang"] in codes
    if params.get("anime"):
        return anime
    return True


YEAR_SLACK = 1      # library years come from Wikidata publication dates, which can differ from TMDB's by a year


def fact_ok(record: dict, params) -> bool:
    """Library facts agree with the attribute (prefilter before any TMDB request; TMDB filters still decide)."""
    facts = record.get("facts") or {}
    if params.get("lang"):
        langs = " ".join(facts.get("language") or ()).casefold()
        return any(x in langs for x in LANG_FACT.get(params["lang"], ()))
    if params.get("anime"):
        return "anime" in str(record.get("kind") or "")
    return True


def available(media_type: MediaType) -> list[Concept]:
    from ..curation import on
    editorial = on("editorial")
    return [c for c in CONCEPTS.values() if c.enabled and media_type in c.media_types and (editorial or not c.editorial)]
