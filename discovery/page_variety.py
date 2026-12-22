"""Weigh a full, supported alternative against the actual visible page."""
from collections import Counter
from statistics import mean

from .dynamic_shelves import _anchors
from .model import MediaType
from .page_selection import _CONTEXT


def signals_of(pool):
    # Use the same title-level positive evidence as Standard. An entire
    # series has one vote regardless of the number of recorded episodes.
    weights, evidence = Counter(), Counter()
    total = 0.
    for medium in MediaType:
        for key, weight, _ in _anchors(pool.signals, medium):
            work = pool.catalog.items.get(key)
            if not work:
                continue
            genres = set(work.item.genre_ids)
            if not genres:
                continue
            if "thriller" in work.tones:
                genres.add(53)
            if "horror" in work.tones:
                genres.add(27)
            total += weight
            for g in genres - _CONTEXT:
                if g not in pool.signals.avoided_genres(medium):
                    weights[g] += weight
                    evidence[g] += 1
    return {g: round(weight / total * evidence[g] / (evidence[g] + 1.5), 5)
            for g, weight in weights.items() if evidence[g] >= 2}



def topics(works):
    """Measure majority topics in the membership, independent of the editor's wording."""
    counts = Counter()
    for work in works:
        if work is not None:
            genres = set(work.item.genre_ids)
            if "thriller" in work.tones:
                genres.add(53)
            if "horror" in work.tones:
                genres.add(27)
            counts.update(genres - _CONTEXT)
    return frozenset(g for g, n in counts.items() if n >= 3 and n * 2 > len(works))


class Balance:
    """A soft cost, never a genre quota. Keep all profile data request-local."""

    def __init__(self, interests, shelves):
        self.interests = interests
        self.shelves = shelves

    def room(self, genre):
        s = self.interests.get(genre, 0.)
        return max(1., len(self.shelves) * (.19 + .24 * s + .10 * s ** 4))

    def price(self, genre, count):
        return min(1.35, max(0., .80 * (count - self.room(genre))))

    def crowded(self, key):
        if len(self.shelves) < 5:
            return set()
        counts = Counter(g for genres in self.shelves.values() for g in genres)
        return {g for g in self.shelves.get(key, ()) if counts[g] >= 3 and self.price(g, counts[g]) >= .40}

    def gain(self, key, new):
        old = self.shelves.get(key, frozenset())
        others = [genres for k, genres in self.shelves.items() if k != key]
        counts = Counter(g for genres in others for g in genres)
        if any(self.price(g, counts[g] + 1) >= .40 for g in new - old):
            return -1.
        if any(self.interests.get(g, 0) >= .45 and counts[g] + .5 < self.room(g) for g in old - new):
            return -1.
        freed = sum(self.price(g, counts[g]+1) for g in old - new)
        added = sum(self.price(g, counts[g]+1) for g in new - old)
        return freed - added

    def improves(self, key, new):
        if not any(self.interests.get(g, 0) >= .10 for g in new):
            return False
        old = self.shelves[key]
        overlap = sum(bool(t & old) - bool(t & new) for k, t in self.shelves.items() if k != key)
        return overlap > 0 and self.gain(key, new) >= .40


def comparable(pool, before, after):
    """Check overall quality and the first five, with an extra guard for a language preference."""
    if not before:
        return True
    if pool.viewing_language:
        def preferred(works):
            return mean(w.item.original_language == pool.viewing_language for w in works)
        if preferred(after) < preferred(before):
            return False
    for a, b in ((before, after), (before[:5], after[:5])):
        if (mean(w.item.vote_average for w in b) < mean(w.item.vote_average for w in a) - .30
                or mean(pool.affinity[w.item.key] for w in b) < mean(pool.affinity[w.item.key] for w in a) - .10):
            return False
    return True
