"""Explicit reactions in Standard Discovery. Never manufacture a watch or a rating."""
from collections import defaultdict
from dataclasses import replace

from .model import MediaKey


class TitlePreferences:
    """Bounded similarity adjustment among titles that already passed eligibility."""

    def __init__(self, entries):
        self.hidden = set()
        self.off_shelf = defaultdict(set)
        self.votes = defaultdict(list)
        self._scores = {}
        self.subjects = defaultdict(set)
        self.entries = entries
        for entry in entries:
            key = MediaKey.parse(entry["key"])
            action = entry["action"]
            if action == "misplaced":
                self.off_shelf[entry["shelf"]].add(key)
            elif action in {"hide", "watched", "less"}:
                self.hidden.add(key)
            if action in {"more", "less"} and entry["genres"]:
                for subject in entry.get("subjects", ()):
                    self.subjects[key.media_type, subject].add((key, 1 if action == "more" else -1))
                self.votes[key.media_type].append((key, 1 if action == "more" else -1,
                    frozenset(entry["genres"]), entry["language"], entry["year"]))

    def exclusions(self, slot):
        return frozenset(k for k in self.hidden.union(self.off_shelf.get(slot.key, ()))
                         if k.media_type == slot.media_type)

    def delta(self, item):
        # One shared broad genre is weak evidence. Language and period can
        # reinforce a genre match but cannot create one. Repeated feedback
        # on the same cluster must not swamp other tastes.
        if item.key in self._scores:
            return self._scores[item.key]
        genres = frozenset(item.genre_ids)
        positive = negative = 0.
        for key, direction, tags, language, year in self.votes.get(item.key.media_type, ()):
            shared = genres & tags
            if item.key == key or not shared:
                continue
            weight = len(shared) / len(genres | tags)
            if not shared - {18, 16, 10751, 10762}:
                weight *= .18
            elif len(shared) == 1 and len(tags | genres) > 1:
                weight *= .45
            fit = weight * (.74 + .14 * bool(language and language == item.original_language)
                            + .12 * bool(year and item.year and abs(year - item.year) <= 10))
            if direction > 0:
                positive = max(positive, fit)
            else:
                negative = max(negative, fit)
        self._scores[item.key] = .16 * (positive - negative)
        return self._scores[item.key]

    def work_delta(self, work):
        """Support a specific shared subject when a verified library is present."""
        item = work.item
        base = self.delta(item)
        signs = {sign for term in work.facts for key, sign in self.subjects.get((item.key.media_type, term), ())
                 if key != item.key}
        return min(.18, max(-.18, base + .105 * sum(signs)))

    def order(self, ranked):
        adjusted = []
        for result in ranked:
            change = self.delta(result.candidate)
            adjusted.append(replace(result, base=result.base + change, score=result.score + change)
                            if change else result)
        return sorted(adjusted, key=lambda result: -result.score)
