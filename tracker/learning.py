"""Local title-level evidence. Only credible viewing times can establish recency."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import zip_longest

from discovery.model import MediaType
from discovery.signals import medium_of


DAY = 86400
RECENT_DAYS = 90
SEEDS_PER_TYPE = 50


def unreliable_times(rows, now):
    """Conservatively flag bursts, including windows straddling a clock boundary.

    Collapse exact duplicate activities before testing density. A backfill on one
    show can be detected even if there are too few events to trigger a burst.
    """
    events = defaultdict(list)
    for row in rows:
        m = row.media
        work = (m.type, m.tmdb or m.imdb or m.tvdb or m.title)
        events[row.at, work, row.season, row.episode].append(row.key)
    ordered = sorted(events, key=lambda e: e[0])
    simultaneous = Counter((at, work) for at, work, _, ep in ordered if ep is not None)
    bad = {event for event in ordered if not 0 < event[0] <= now or simultaneous[event[:2]] >= 2}
    for count, window in ((6, 60), (12, 15 * 60), (36, DAY)):
        for start in range(len(ordered) - count + 1):
            if ordered[start + count - 1][0] - ordered[start][0] <= window:
                bad.update(ordered[start:start + count])
    return {key for event in bad for key in events[event]}


def _engagement(kind, rows, unreliable):
    parts = defaultdict(set)
    for row in rows:
        part = (row.season, row.episode)
        times = parts[part]
        if row.key not in unreliable:
            times.add(row.at)
    # A second scrobble of the same part in the same day isn't evidence of a return.
    repeat = 0
    for times in parts.values():
        last = None
        for at in sorted(times):
            if last is None or at - last >= DAY:
                repeat += int(last is not None)
                last = at
    bonus = 0.18 * (1 - 0.5 ** repeat)
    if kind is MediaType.MOVIE:
        return 0.50 + bonus
    episodes = [(s, e) for s, e in parts if e is not None]
    if len(episodes) <= 1:
        return 0.12 + min(0.06, bonus)
    seasons = {s for s, _ in episodes if s}
    score = 0.32 + 0.28 * (1 - 0.8 ** (len(episodes) - 2))
    score += 0.09 * (1 - 0.5 ** max(0, len(seasons) - 1))
    # Separate episodes still count in a backfill. Require corroboration for sustained viewing.
    timed = sum(bool(parts[ep]) for ep in episodes)
    return min(0.80, score + bonus) if timed >= 2 else min(0.43, score)


def _calibration(ratings):
    # Shrink the user's mean towards 7/10. A single outlier can never decide polarity.
    values = [r.rating for r in ratings.values()]
    if len(values) < 8:
        return 0.0
    delta = sum(0.7 - v for v in values) / (len(values) + 32)
    return max(-0.055, min(0.055, delta * 0.45))


def _rated(rating, implicit, calibration):
    if rating <= 0.4:
        return (rating - 0.6) / 0.5
    if rating <= 0.5:
        return 0.0
    # Strictly increasing across the positive scale. Preserve stronger engagement
    # and allow very little correction at the top of the scale.
    base = 0.36 + 1.6 * (rating - 0.6)
    base = max(base, implicit + (1 - implicit) * (rating - 0.55) / 0.45)
    return min(1.0, base + calibration * (1 - base))


@dataclass(frozen=True)
class Evidence:
    strength: float
    watched_at: float | None

    def decay(self, now, *, recent=False):
        if self.watched_at is None:
            return 0.0 if recent else 0.65
        age = max(0, now - self.watched_at) / DAY
        if recent:
            return 2 ** (-age / 30) if age <= RECENT_DAYS else 0.0
        return 0.55 + 0.45 * 2 ** (-age / 365)


def learn(entries, ratings, unreliable):
    grouped = defaultdict(list)
    for key, row in entries:
        grouped[key].append(row)
    calibration = _calibration(ratings)
    evidence = {}
    for key in sorted(grouped.keys() | ratings.keys()):
        rows = grouped[key]
        watched_at = max((r.at for r in rows if r.key not in unreliable), default=None)
        strength = _engagement(key.media_type, rows, unreliable) if rows else 0.0
        if key in ratings:
            strength = _rated(ratings[key].rating, strength, calibration)
        evidence[key] = Evidence(round(strength, 5), watched_at)
    return evidence


def recommendations(evidence, titles, ratings, history, now):
    """Reserve space per medium and retain representatives of several kinds of interest."""
    def rank(seed):
        return -seed["weight"], seed["key"]

    seeds, recent = [], []
    for kind in MediaType:
        ranked, current, diverse = [], [], {}
        for key, item in evidence.items():
            if key.media_type is not kind or item.strength < 0.2:
                continue
            rated = key in ratings and ratings[key].rating >= 0.7
            if not rated and key not in history:
                continue
            title = titles[key]
            if not title.title:
                # ID-only history can exclude a watched title immediately. A named
                # recommendation seed must wait until metadata supplies its title.
                continue
            common = dict(key=str(key), title=title.title, year=title.year)
            weight = round(item.strength * item.decay(now), 4)
            seed = dict(common, weight=weight, reason="rated" if rated else "watched",
                        genres=list(title.genres))
            ranked.append(seed)
            decay = item.decay(now, recent=True)
            if decay:
                current.append((item.watched_at, seed, dict(
                    common, weight=round(decay * item.strength, 4), genres=list(title.genres))))
            group = (medium_of(kind, title.genres, title.language, title.countries), tuple(sorted(title.genres)))
            if group not in diverse or diverse[group]["weight"] < weight:
                diverse[group] = seed
        current.sort(key=lambda x: (-x[0], x[1]["key"]))
        recent.extend(current[:SEEDS_PER_TYPE])
        ranked.sort(key=rank)
        pools = (ranked, [s for s in ranked if s["reason"] == "rated"],
                 [s for _, s, _ in current], sorted(diverse.values(), key=rank),
                 [s for s in ranked if s["reason"] == "watched"])
        chosen = {}
        for group in zip_longest(*pools):
            for seed in group:
                if seed and len(chosen) < SEEDS_PER_TYPE:
                    chosen[seed["key"]] = seed
            if len(chosen) == SEEDS_PER_TYPE:
                break
        seeds.extend(chosen.values())
    return sorted(seeds, key=rank), [r for _, _, r in sorted(recent, key=lambda x: (-x[0], x[1]["key"]))]
