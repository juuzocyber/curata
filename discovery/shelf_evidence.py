"""Check a shelf's story claim independently of how much a viewer might like the work.

Only retain the names of corroborated subjects. A detail in a partial plot
summary can support an existing classification without establishing one.
"""
from __future__ import annotations

import re


_MIND = "Psychological Thrillers"
_AFTERMATH = "Life After the Apocalypse"
_ORGANIZED = "Inside Organized Crime"

# These cues are used only *in combination* with an existing subject.
# Keep this separate from the stronger, standalone cues in shelf_catalog.
_SUPPORT = {
    _AFTERMATH: r"post[- ]apocalyptic|(?:survivors?|remnants?) (?:of|in) (?:a |the )?"
                r"(?:human|uninhabitable|nearly uninhabitable|devastated|apocalypse)"
                r"|(?:humanity|civili[sz]ation) (?:has |had )?(?:vanished|collapsed|fallen)"
                r"|(?:virus|plague|pandemic) (?:that )?(?:wipes?|wiped|killed) out most"
                r"|(?:consequences|aftermath) of (?:a |the )?nuclear war"
                r"|(?:new ice age|zombie apocalypse|wasteland|deserted cities)",
    "Dystopian Worlds": r"dystopian|totalitarian|authoritarian|oppressive (?:society|government|regime)",
    _MIND: r"psychological|paranoi[ad]|hallucinat\w+|delusions?|psychosis|mental (?:breakdown|illness)"
           r"|mentally ill|gaslight(?:s|ing|ed)?|mind games?|unreliable narrator|los(?:es|ing) touch with reality"
           r"|(?:false|repressed|fragmented) memories|amnesia|obsess(?:ion|ive|ed)|psychiatrist",
    _ORGANIZED: r"mobs? (?:boss|family|enforcer)|mafias?|organised crime|organized crime|drug (?:lord|cartel)"
                r"|crime (?:boss|syndicate|family)|gangsters?|mobsters?|yakuza|underworld|triad gang",
    "Time Travel and Time Loops": r"time[- ](?:travel\w*|machine|loop)|(?:travel\w*|sent) back in time",
    "Serial Killers": r"serial (?:killers?|murder\w*)|series of murders",
    "Superheroes in Action": r"superhero(?:es)?|superpowers?|supervillains?|superhuman (?:strength|abilities|powers)",
    "Animated Musicals": r"sings?|singing|songs?|musical (?:numbers?|fantasy)|musicians?",
    "Supernatural Horror": r"ghosts?|haunt(?:s|ed|ing)|supernatural|paranormal|demons?|demonic|vampires?|exorcis\w*",
    "Zombie Horror": r"zombies?|undead|living dead",
}
_CUES = {title: re.compile(r"\b(?:" + pattern + r")\b") for title, pattern in _SUPPORT.items()}


def corroboration(summary, subjects):
    """Look for supporting detail only for the work's existing claims."""
    text = summary.casefold()
    return frozenset(name for name in subjects if name in _CUES and _CUES[name].search(text))


_PSYCHOLOGY = frozenset({
    "psychological drama film", "psychological horror film", "psychological horror fiction",
    "psychopathy", "insanity", "paranoia", "psychosis", "hallucination", "mental disorder",
    "dissociative identity disorder", "amnesia", "psychological manipulation", "gaslighting",
})
_SYNDICATE = frozenset({"organized crime", "mafia", "mafia film", "yakuza film", "drug lord", "drug cartel"})


def propose(work):
    """Build additional themes from checked library facts and provider genres."""
    facts, subjects = work.facts, work.subjects
    genres = set(work.item.genre_ids)
    if 28 in genres and "superhero film" in facts:
        subjects["Superheroes in Action"] = "superhero film"
    if 10759 in genres and "superhero television series" in facts:
        subjects["Superheroes in Action"] = "superhero television series"
    if "musical film" in facts and 16 in genres:
        subjects["Animated Musicals"] = "musical film"
    if "buddy film" in facts and genres & {35, 12, 28}:
        subjects["Buddy Movies"] = "buddy film"
    if 27 in genres and not genres & {35, 10751, 10762}:
        if "zombie film" in facts:
            subjects["Zombie Horror"] = "zombie film"
        for tag in ("supernatural horror film", "ghost film", "vampire film"):
            if tag in facts:
                subjects["Supernatural Horror"] = tag
                break


def refine(work):
    """Remove ambiguous subjects before they can influence seed links or suggestions."""
    facts, cues, subjects = work.facts, work.cues, work.subjects
    genres = work.item.genre_ids
    if _MIND not in cues and facts.isdisjoint(_PSYCHOLOGY):
        subjects.pop(_MIND, None)
    if (_ORGANIZED not in cues and facts.isdisjoint(_SYNDICATE)
            and facts.intersection({"heist film", "caper film", "buddy cop film"})):
        subjects.pop(_ORGANIZED, None)
    # Records about giant robots or simulated worlds sometimes carry a
    # superhero label. Look for direct story evidence on such crossovers.
    if "Superheroes in Action" not in cues and facts.intersection({"mecha", "cyberpunk", "simulation hypothesis"}):
        subjects.pop("Superheroes in Action", None)
    if "Animated Musicals" not in cues and 10402 not in genres and 10751 not in genres:
        subjects.pop("Animated Musicals", None)
    if "Supernatural Horror" not in cues and 878 in genres:
        subjects.pop("Supernatural Horror", None)


def assess(work, title, tags=()):
    """Return a small ordering preference, neutral for broad shelves, None to abstain."""
    subject = next((tag[8:] for tag in tags if tag.startswith("subject:")), None) if tags else title
    if not subject or subject not in _SUPPORT:
        return 0.
    if not work or subject not in work.subjects:
        return None
    story = subject in work.cues
    if subject == _MIND and not story and work.facts.isdisjoint(_PSYCHOLOGY):
        return None
    if story and work.subjects[subject] != "synopsis":
        return .09
    if subject == _ORGANIZED and work.facts.intersection(_SYNDICATE):
        return .06
    return 0.


def defend(title, works):
    """Keep a relevant, nearly full story shelf with evidence across its length.

    Missing entries stay in the denominator. Require explicit membership
    throughout and independent plot evidence for several different titles.
    The caller checks viewer fit and the fraction of requested positions filled.
    """
    if title not in _SUPPORT or len(works) < 5:
        return False
    for part in (works[:5], works[5:]):
        supported = [w for w in part if assess(w, title) is not None]
        if len(supported) * 5 < 4 * len(part):
            return False
        confirmed = {w.item.key for w in supported if title in w.cues and w.subjects[title] != "synopsis"}
        if len(confirmed) * 3 < len(part):
            return False
    return True
