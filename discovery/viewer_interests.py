"""Keep unrelated viewing contexts separate when family viewing predominates."""
from collections import defaultdict
from dataclasses import dataclass

from .coherence import KIDS
from .model import MediaType
from .signals import medium_of


_MATURE_COMEDY = {"raunchy comedy television program", "adult animated television series",
                  "black comedy television series", "black comedy", "raunchy comedy film"}
_YOUTH = {"teen drama television", "teen television series", "youth series"}
_MONSTERS = {"vampire television program", "werewolf television program", "zombie apocalyptic fiction"}
_FAMILY_TAG = "audience:family"


def _context(work):
    item = work.item
    if KIDS.intersection(item.genre_ids) or "children's television series" in work.facts:
        return "family"
    return medium_of(item.key.media_type, item.genre_ids, item.original_language, item.countries)


@dataclass
class Audiences:
    interests: dict
    members: dict
    library_only: set

    def offer(self, pool):
        """Combine explicit Kids and Family evidence when neither genre can fill alone."""
        if pool.kind is not MediaType.SERIES:
            return
        for key in sorted(self.members["family"]):
            work = pool.items[key]
            proof = ("Kids" if 10762 in work.item.genre_ids else "Family" if 10751 in work.item.genre_ids
                     else "Children's television series")
            pool._offer("Kids & Family Series", (_FAMILY_TAG,),
                        "Several series in your history are classified as Kids or Family.",
                        0., key, proof)

    def options(self, tags, allowed):
        """Require a whole premise witnessed within one context. Never pool the tails."""
        # Compare complete shelves in order of evidence. A narrower premise
        # outranks the combined audience, then consider lone crossovers.
        if _FAMILY_TAG in tags:
            yield allowed & self.members["family"], 1
            return
        required = {t for t in tags if t != "seed" and not t.startswith("era:")}
        genres = {t for t in tags if t.startswith("genre:")}
        for context, works in self.interests.items():
            if not any(required <= facts for facts in works):
                continue
            secondary = len(works) == 1 and "seed" not in tags
            if secondary:
                # One exception cannot support a genre, a decade, or animation
                # for another audience. Consider only a precise combination
                # also observed in an independent title, after repeated tastes.
                if (context in {"animation", "anime"} or len(genres) < 2
                        or not any(genres <= facts for facts in self.interests["family"])):
                    continue
            matches = allowed & self.members[context]
            if context == "family":
                matches -= self.library_only
            yield matches, 2 if secondary else 0

    def mismatch(self, works):
        """Missing inventory carries no negative evidence about the control."""
        def unsupported(w):
            return bool(w and w.item.key not in self.members.get(_context(w), ()))

        return (sum(map(unsupported, works[:5])) * 2 > len(works[:5])
                or sum(map(unsupported, works)) * 2 > len(works))


def mixed_audiences(anchors, items):
    """Activate only on mixed histories with repeated, predominant family evidence.

    Family/Kids genre tags describe editorial context, never age suitability.
    The caller still applies every eligibility, identity and page restriction.
    """
    known = [g for g, _ in anchors.values() if g]
    family = sum(bool(KIDS.intersection(g)) for g in known)
    if family < 2 or family == len(known) or 2 * family < len(known):
        return None
    interests = defaultdict(list)
    for key, (genres, subjects) in anchors.items():
        work = items.get(key)
        if not work or not genres:
            continue
        facts = {f"genre:{g}" for g in genres} | {"subject:" + t for t in subjects}
        facts.update((f"seed:{key}", "language:" + work.item.original_language))
        if _YOUTH.intersection(work.facts):
            facts.add("audience:youth")
        facts.update("setting:" + place for place in work.settings)
        if work.item.original_language != "en" and 16 not in genres:
            facts.add("international")
        interests[_context(work)].append(facts)
    if len(interests["family"]) < 2:
        return None
    members = defaultdict(set)
    library_only = set()
    for key, work in items.items():
        context = _context(work)
        if context not in interests:
            continue
        if context == "family":
            if _MATURE_COMEDY.intersection(work.facts) or {27, 53, 80}.intersection(work.item.genre_ids):
                continue
            # Only the combined shelf presents the library's independent
            # classification as evidence. Keep ordinary genre shelves distinct.
            if not KIDS.intersection(work.item.genre_ids):
                library_only.add(key)
        elif len(interests[context]) == 1:
            # A lone live-action mystery doesn't imply interest in crime
            # comedies or horror. Protect the end of a long shelf too.
            seen = interests[context][0]
            genres = set(work.item.genre_ids)
            # A youth crossover can corroborate a shared mystery. Its horror
            # classification alone cannot extend that interest to a full row.
            if "audience:youth" in seen and (_MONSTERS.intersection(work.facts)
                                             or any("horror" in fact.split() for fact in work.facts)):
                continue
            if (_MATURE_COMEDY.intersection(work.facts)
                    or any(f"genre:{g}" not in seen for g in genres & {27, 35, 80, 99, 10749})):
                continue
            if ("Superheroes in Action" in work.subjects and "subject:Superheroes in Action" not in seen
                    and not work.facts.intersection({"teen drama television", "youth series"})):
                continue
            if sum(f"genre:{g}" in seen for g in genres - {16, 18}) < 2:
                continue
        members[context].add(key)
    return Audiences(dict(interests), members, library_only)
