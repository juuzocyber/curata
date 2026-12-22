"""Ordinal evidence for a named recommendation in Studio's offline comparison.

Inputs are the two verified inventory records. Proof text is always from a
controlled vocabulary. Neither the title nor a vector can establish a premise.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from .model import MediaType
from .vocab import genre_names


@dataclass(frozen=True)
class Evidence:
    score: int = 0
    proof: str = ""
    specific: bool = False

    @property
    def strong(self):
        return self.score >= 60


# Match explicit devices or activities, not names or loose word similarity.
# Keep secondary plot detail out of the more ambiguous drama inferences.
_LEAD = {
    "Basketball": r"basketball (?:team|players?|championship|game)",
    "Boxing": r"(?:middleweight|professional|heavyweight) boxer|boxing (?:champion|match|career)",
    "Motor racing": r"race car|auto racing|automobile racer|formula one",
    "Baseball": r"baseball (?:team|players?|season)",
    "Football": r"football (?:team|players?|season)",
    "Organized crime": r"mafia|crime (?:boss|family|syndicate)|drug (?:lord|cartel)|mob boss",
    "Motherhood": r"stay[- ]at[- ]home (?:mom|mother)|single mother|new mother|motherhood|"
                  r"her newborn (?:son|daughter)|her only child|mother of (?:two|three|four)",
    "Bereavement": r"(?:after|following) (?:the death of (?:her|his)|(?:his|her) (?:wife|husband) dies)|"
                   r"grieving (?:mother|father|widow|family)",
    "Poverty": r"poor famil(?:y|ies)|(?:escape|in|into|by|of) poverty|living in a slum",
    "Medical drama": r"(?:team of|young|brilliant) (?:doctors?|surgeons?)|teaching hospital",
    "Police work": r"police (?:officers?|department|investigators?)|crime scene investigators?|criminal profilers?",
    "Town or village mysteries": r"(?:small|fictional|remote|isolated|quiet) (?:\w+ )?(?:town|village)",
    "Youth stories": r"young (?:girls?|boys?)|teenagers?|high school students?|coming[- ]of[- ]age",
    "Psychic powers": r"psychokinetic (?:abilities|powers)|psychic powers|telekinesis",
    "Alternate realities": r"parallel (?:universes?|worlds?)|alternate reality",
    "Space travel": r"interstellar travel|space (?:travel|exploration|mission)|astronauts?|starship",
}
_PLOT = {
    "Dystopian Worlds": r"dystopian (?:future|world|society)",
    "Time Travel and Time Loops": r"time[- ](?:travel\w*|loop)|sent back in time",
    "Extraterrestrials": r"alien (?:invasion|abduction|life)|extraterrestrial\w*|ufos?|unidentified flying objects",
    "Zombies": r"zombie (?:apocalypse|virus|outbreak)|zombies",
    "Serial Killers": r"serial killers?",
    "Heists and Capers": r"(?:bank|diamond|casino) heist|plan\w* (?:a|the) robbery",
    "Death investigations": r"murder (?:mystery|investigation)|(?:investigat(?:es?|ing|ion)|solv(?:es?|ing)) "
                            r"[^.!?]{0,44}?\b(?:murders?|killings?|death|homicide)",
    "_death": r"murder(?:s|ed)?|foul play|homicides?",
    "_case": r"investigat(?:es?|ing|ion)|cold cases?|prime suspect|suspects foul play",
    "First love": r"first love",
}


def _compile(patterns):
    pattern = r"\b(?:" + "|".join(f"(?P<p{i}>{p})" for i, p in enumerate(patterns.values())) + r")\b"
    return re.compile(pattern), re.compile(pattern, re.I)


(_PLOTS, _PLOTS_UNICODE), (_LEADS, _LEADS_UNICODE) = _compile(_PLOT), _compile(_LEAD)
_PLOT_NAMES, _LEAD_NAMES = tuple(_PLOT), tuple(_LEAD)


def story_cues(compact, narrative=None):
    """Extract only named cues from the checked public library synopsis."""
    text = (narrative or compact or "")[:1200]
    # Fold ASCII once instead of doing case-insensitive matching for every alternative.
    # Unicode case mappings can change length and word boundaries, so keep re.I there.
    if text.isascii():
        text = text.lower()
        plots, leads = _PLOTS, _LEADS
    else:
        plots, leads = _PLOTS_UNICODE, _LEADS_UNICODE
    cues = {_PLOT_NAMES[m.lastindex - 1] for m in plots.finditer(text)}
    cues.update(_LEAD_NAMES[m.lastindex - 1] for m in leads.finditer(text[:360]))
    if {"_death", "_case"} <= cues:
        cues.add("Death investigations")
    return frozenset(cues - {"_death", "_case"})


# Crosswalk additional exact library terms with synopsis cues and refined subjects.
_GROUPS = {
    "Sports": ("sport film", "sports anime and manga", "sports drama"),
    "Basketball": ("basketball",),
    "Boxing": ("boxing",),
    "Baseball": ("baseball",),
    "Motherhood": ("motherhood", "single mother"),
    "Poverty": ("poverty", "child poverty", "cycle of poverty"),
    "Dysfunctional families": ("dysfunctional family",),
    "Medical drama": ("medical drama",),
    "Legal drama": ("legal drama", "trial film", "courtroom drama"),
    "Police work": ("police television drama", "police procedural"),
    "Forensics": ("forensic science",),
    "Organized crime": ("organized crime", "mafia film", "drug cartel", "yakuza film"),
    "Mockumentary": ("mockumentary",),
    "Workplace comedy": ("workplace comedy", "workplace sitcom"),
    "Psychic powers": ("psychic power", "telekinesis", "psychokinesis"),
    "Youth stories": ("teen film", "teenager", "teen drama television", "youth series", "high school student"),
    "Alternate realities": ("parallel universe fiction", "parallel universe", "alternate reality"),
    "Dreams or simulated worlds": ("dream world", "simulation hypothesis", "simulated reality", "virtual reality"),
    "Space travel": ("interstellar travel", "space travel", "space exploration", "astronaut"),
    "Extraterrestrials": ("extraterrestrial life", "alien invasion", "alien abduction", "flying saucer"),
    "Zombies": ("zombie film", "zombie apocalyptic fiction"),
    "Dystopian Worlds": ("dystopian anime and manga",),
    "Utopias and dystopias": ("utopian and dystopian fiction",),
    "Giant robots": ("mecha",),
    "Bereavement": ("bereavement", "grief"),
    "First love": ("first love",),
    "Anthology": ("anthology series",),
    "Slasher films": ("slasher film",),
    "Body horror": ("body horror",),
}
_BY_FACT = {term: name for name, terms in _GROUPS.items() for term in terms}
_SPORTS = {"Sports", "Basketball", "Boxing", "Motor racing", "Baseball", "Football"}
_SOFT = {"Crime Thrillers", "Tales of Revenge", "Buddy Movies", "Fighting to Stay Alive", "Anthology",
         "Supernatural Horror", "Film Noir and Neo-Noir", "Animated Musicals", "Romantic Comedies",
         "Youth stories", "Town or village mysteries"}
_SCIENCE = {"Alternate realities", "Dreams or simulated worlds", "Time Travel and Time Loops", "Extraterrestrials",
            "Space travel", "Artificial Intelligence", "Cyberpunk Worlds", "Dystopian Worlds",
            "Life After the Apocalypse", "Space Opera"}
# Provider combinations narrow enough to say more than a broad affinity.
_PAIRS = (
    {35, 9648}, {35, 27}, {35, 878}, {10749, 878}, {10749, 14}, {10749, 35},
    {27, 878}, {9648, 878}, {9648, 27}, {9648, 10765}, {10752, 36}, {14, 12, 10751},
    {12, 28, 878}, {35, 80, 28}, {35, 10402}, {18, 10402}, {14, 27},
)
_FORMAT = {16, 99, 10751, 10762, 10770}
_CHILD = {"children's film", "children's television series", "children's anime and manga"}
_ADULT = {"adult animated television series", "adult animation", "erotic film", "ecchi"}
_SPACE = {"Space Opera", "Space travel"}
_YOUTH = {"Youth stories", "Coming of Age"}


def _topics(work, genres):
    topics = set(work.subjects) | work.direct
    topics.update(_BY_FACT[f] for f in work.facts if f in _BY_FACT)
    if topics & _SPORTS:
        topics.add("Sports")
    if "Inside Organized Crime" in topics:
        topics.add("Organized crime")
        topics.discard("Inside Organized Crime")
    if "Police Procedurals" in topics:
        topics.remove("Police Procedurals")
        topics.add("Police work")
    if "Organized crime" in topics and "Police work" not in work.direct:
        topics.discard("Police work")
    if 9648 not in genres:
        topics.difference_update({"Death investigations", "Town or village mysteries"})
    if 80 not in genres:
        topics.difference_update({"Organized crime", "Forensics"})
        if work.facts.isdisjoint({"police procedural", "police television drama"}):
            topics.discard("Police work")
    if (work.facts & {"psychological thriller", "psychological thriller film"}
            and work.facts & {"alter ego", "psychological trauma", "delusion", "psychological repression"}):
        topics.add("Psychological Thrillers")
    if 53 not in genres:
        topics.discard("Psychological Thrillers")
    if not genres & {878, 10765, 14, 9648}:
        topics.difference_update(_SCIENCE)
    if "Dystopian Worlds" in topics:
        topics.add("Utopias and dystopias")
    if 10765 in genres and 9648 in genres and "science fiction television series" in work.facts:
        if "horror television series" in work.facts:
            topics.add("Sci-fi horror")
        if "anthology series" in work.facts:
            topics.add("Sci-fi anthology")
    return topics


_COMIC_FORMS = {
    "zombie-comedy": "Zombie comedy",
    "parody": "Parody",
    "satire": "Satire",
    "slapstick": "Slapstick",
    "dark-comedy": "Dark comedy",
}


def comic_blend(work):
    """Use checked title evidence to identify the combination to keep together."""
    genres = set(work.item.genre_ids)
    tones = getattr(work, "tones", frozenset())
    if genres & _FORMAT or not tones:
        return frozenset()
    # Avoid inferring levity from a secondary dark-comedy label on horror.
    # Conversely, never infer seriousness from the absence of comedy alone.
    if {35, 27} <= genres:
        if tones & {"horror-comedy", "zombie-comedy"}:
            return frozenset({35, 27})
    elif 35 in genres and "comedy" in tones:
        # Use the most distinctive partner, before broad action or fantasy.
        for partner in (9648, 878, 10749, 80, 53, 28, 14):
            if partner in genres:
                return frozenset({35, partner})
    elif 35 not in genres and "comedy" not in tones and 53 in genres and "thriller" in tones:
        for partner in (27, 9648, 878, 80):
            if partner in genres:
                return frozenset({53, partner})
    return frozenset()


def corroborated(blend, work):
    tones = getattr(work, "tones", frozenset())
    if blend == {35, 27}:
        return bool(tones & {"horror-comedy", "zombie-comedy"})
    return "comedy" in tones if 35 in blend else "thriller" in tones and "comedy" not in tones


def _comic_topics(work):
    tones = getattr(work, "tones", frozenset())
    topics = {_COMIC_FORMS[tag] for tag in tones & _COMIC_FORMS.keys()}
    if "zombie-comedy" in tones:
        topics.add("Zombies")
    return topics


def story_links(seed, work):
    """Exclude soft overlaps and comic adjectives from plot preservation."""
    from .concept_evidence import FACETS

    def plot(title):
        topics = _topics(title, set(title.item.genre_ids)) - _SOFT
        if "zombie-comedy" in getattr(title, "tones", ()):
            topics.add("Zombies")
        return topics

    links = plot(seed) & plot(work)
    # A genre mismatch can prevent a classified story from qualifying an
    # addition. Its confirmed presence still matters when retaining originals.
    links.update(f.heading for f in FACETS.values() if f.heading not in _SOFT
                 and not seed.facts.isdisjoint(f.facts) and not work.facts.isdisjoint(f.facts))
    links.update(seed.devices & work.devices)
    return links


def compare(seed, work, *, edge=False, comic=False):
    """Return a relationship score, independent of viewer and page eligibility.

    Below 60 only helps order the original titles. A cached recommendation
    or similar-title link can break a close tie, never qualify an addition.
    """
    a, b = seed.item, work.item
    if a.key == b.key or a.key.media_type != b.key.media_type:
        return Evidence()
    names = genre_names(a.key.media_type)
    x, y = set(a.genre_ids) & names.keys(), set(b.genre_ids) & names.keys()
    shared = x & y
    genres = ", ".join(names[g] for g in sorted(shared, key=lambda g: (g in _FORMAT, g == 18, g)))
    if not shared - _FORMAT:
        return Evidence(5 if shared else 0, genres or (
            "Original language" if a.original_language and a.original_language == b.original_language else ""))
    left, right = _topics(seed, x), _topics(work, y)
    if comic and 35 in shared:
        left.update(_comic_topics(seed))
        right.update(_comic_topics(work))
    common = left & right
    specific = common - _SOFT
    if "Dystopian Worlds" in common:
        specific.discard("Utopias and dystopias")
    pair = any(shared >= p for p in _PAIRS)
    if comic and (blend := comic_blend(seed)) and blend <= shared and corroborated(blend, work):
        # Independent classification may support a film blend. For the
        # broader television genres, still require a specific shared topic.
        if a.key.media_type is MediaType.MOVIE and 35 in blend:
            pair = True
    # A program can have an occasional episode away from its usual setting.
    # Look for a second connection when bringing a mystery into space.
    if 10765 in shared and bool(left & _SPACE) != bool(right & _SPACE):
        specific.difference_update({"Alternate realities", "Time Travel and Time Loops", "Extraterrestrials"})
        pair = False
    if {10765, 9648} <= shared:
        # A town setting needs an independent match in the narrower genre.
        strands = seed.facts & work.facts & {"science fiction television series", "fantasy television series",
                                            "horror television series", "science fiction anime and manga"}
        if strands:
            specific.update(common & {"Youth stories", "Town or village mysteries"})
        if left & _YOUTH and not right & _YOUTH and "romance television series" in work.facts:
            specific.discard("Town or village mysteries")
    strength = len(shared - _FORMAT) / len((x | y) - _FORMAT)
    grade = 15 + round(23 * strength) + 4 * min(3, len(shared - _FORMAT)) + 4 * int(edge)
    fit = not ((x ^ y) & (_FORMAT | {27, 35}))
    if (bool(seed.facts & _ADULT) != bool(work.facts & _ADULT)
            or bool(seed.facts & _CHILD) != bool(work.facts & _CHILD)
            and not shared & {10751, 10762}):
        fit = False
    if (left ^ right) & {"Sports", "Medical drama", "Organized crime", "Police work"}:
        fit = False
    if 18 in shared and (x ^ y) & {80, 53, 9648} and not shared & {80, 53, 9648, 10765, 878}:
        fit = False
    if 878 in x and 878 not in y or 10765 in x and 10765 not in y:
        fit = False
    if 10749 in x and 10749 not in y or 9648 in x and 35 in x and 9648 not in y:
        fit = False
    if not fit:
        return Evidence(min(34, grade // 2 + 8 * bool(common)), genres)
    if 10765 in shared and not specific:
        # The provider bundles futuristic mystery with supernatural fantasy.
        # Genre overlap alone only helps order the existing recommendations.
        pair = False
        if bool(left & _YOUTH) != bool(right & _YOUTH) or bool(left & _SPACE) != bool(right & _SPACE):
            grade -= 12
    if a.key.media_type is MediaType.SERIES and "Police work" in common and (x ^ y) & {10765, 10759}:
        specific.discard("Police work")
        pair = False
    if not specific and (not pair or strength < .33):
        return Evidence(min(59, grade + 8 * bool(common)), genres)

    def priority(name):
        return (comic and name == "Zombie comedy", name not in _SOFT, name in seed.direct or name in seed.cues,
                name in work.direct or name in work.cues, name != "Sports", name)

    topic = max(specific, key=priority) if specific else ""
    proof = " · ".join(filter(None, (topic, genres)))
    score = (60 + round(12 * strength) + 5 * int(pair) + 9 * bool(specific)
             + 4 * min(2, max(0, len(specific) - 1)) + 3 * int(edge)
             + 3 * (topic in seed.direct or topic in seed.cues)
             + 3 * (topic in work.direct or topic in work.cues))
    if "Youth stories" in specific:
        score += 6
    elif topic == "Town or village mysteries":
        score -= 8
    return Evidence(min(100, score), proof, bool(specific))
