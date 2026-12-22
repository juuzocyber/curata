"""Choose formats for an *unissued*, generated Standard starter.

Changing an existing catalog's format breaks its identity. The caller must
only supply a fresh template, before its first save. No provider or catalog
access here. A preferred mix says nothing about actual supply or suitability.
"""
from __future__ import annotations

from copy import deepcopy

from .model import MediaType
from .signals import PreferenceSignals


def _preference(signals: PreferenceSignals):
    # Each distinct title counts once, whether one movie or a hundred
    # episodes. A modern tracker scores a single pilot below .20. Legacy
    # snapshots without engagement still carry the watched identities.
    watched = {key for key in signals.watched
               if key not in signals.excluded and signals.ratings.get(key, 1) > .5
               and signals.title_evidence.get(key, 1) >= .20}
    total = len(watched)
    movies = sum(key.media_type == MediaType.MOVIE for key in watched)
    main, other = max(movies, total - movies), min(movies, total - movies)
    if main < 4 or (other and (total < 8 or main < 2 * other)):
        return None
    dominant = MediaType.MOVIE if movies == main else MediaType.SERIES
    recent = {item.key for item in signals.recent if item.key in watched}
    contrary = sum(key.media_type != dominant for key in recent)
    if contrary >= 3 and contrary * 3 >= len(recent) * 2:
        return None
    return dominant.value, main, other


def _automatic(group):
    s = group["settings"]
    if (group.get("standalone") or s.get("policy") != "interval"
            or s.get("intent") not in ("", "for_you", "discover")
            or s.get("behavior") != "dynamic" or s.get("engine") != "standard"
            or s.get("source") not in ("adaptive", "tracker")
            or s.get("media") != ["movie", "series"]
            or s.get("media_balance") != "personalized" or not s.get("include_anime")
            or any(s.get(k) for k in ("genres", "exclude_genres", "fixed_interests", "language",
                                      "country", "keywords", "providers", "availability", "instruction"))
            or any(s.get(k) is not None for k in ("rating", "rating_max", "year_from", "year_to",
                                                   "runtime_min", "runtime_max"))):
        return False
    return all(row["mode"] == "inherit" and row["recipe"] == "composed"
               and not any(row.get(k) for k in ("name", "theme", "overrides", "items", "subject",
                                                "pool", "schedule", "position_pinned"))
               for row in group["rows"])


def _proposals(draft: dict, signals: PreferenceSignals):
    original = deepcopy(draft)
    preference = _preference(signals)
    if preference:
        kind, main, other = preference
        groups = [group for group in draft["groups"] if _automatic(group)]
        slots = sum(len(group["rows"]) for group in groups)
        # Preserve a slot for the other evidenced format. Round the mix to
        # whole shelves, gently toward balance when both formats were watched.
        desired = slots if not other else min(slots - 1, round(slots * (main + 1) / (main + other + 2)))
        occupied = sum(row["type"] == kind for group in groups for row in group["rows"])
        # Only move toward the preferred format. Spread swaps across groups
        # by filling the least represented group first, breaking ties in page order.
        swaps = []
        for section in groups:
            # Discover contributes to the requested mix but retains its
            # original two formats. Only For You can move in the live starter.
            # Synthetic long layouts have no intent and remain fully testable.
            if section["settings"]["intent"] == "discover":
                continue
            group = section["rows"]
            count = sum(row["type"] == kind for row in group)
            for row in group:
                if row["type"] != kind:
                    swaps.append((count / len(group), row["id"]))
                    count += 1
        swaps.sort(key=lambda item: item[0])
        for amount in range(min(desired - occupied, len(swaps)), 0, -1):
            change = {key for _, key in swaps[:amount]}
            proposed = deepcopy(draft)
            for group in proposed["groups"]:
                for row in group["rows"]:
                    if row["id"] in change:
                        row["type"] = kind
            yield proposed
    yield original


def plan(draft: dict, signals: PreferenceSignals) -> dict:
    """Return the preferred new layout or an independent copy of the original."""
    return next(_proposals(draft, signals))


def alternatives(draft: dict, signals: PreferenceSignals) -> tuple[dict, ...]:
    """For offline supply comparisons, preferred first through unchanged last."""
    return tuple(_proposals(draft, signals))
