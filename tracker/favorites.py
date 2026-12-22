"""Optional, manually refreshed favorites. Only matched, positive local evidence is retained."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
import json
import time

from discovery.model import MediaKey
from discovery.signals import Seed
from .http import TrackerError
from .learning import DAY, SEEDS_PER_TYPE
from .model import Feed


def applicable(snapshot, now=None):
    source = snapshot.get("favorites")
    if not source or not 0 <= (time.time() if now is None else now) - source["at"] < 30 * DAY:
        return None
    weights = snapshot["signals"].get("title_evidence", {})
    return {"at": source["at"], "items": [r for r in source["items"] if weights.get(r["key"], 0) > 0]}


def update(store, profile, provider=None):
    """None removes local evidence. A read is an all-or-nothing operation for the currently bound account."""
    with store.lock(profile):
        before = store.binding(profile)
        if not before or not before["preferences"]:
            raise TrackerError("Refresh Trakt before checking favorites.")
        data = json.loads(before["preferences"])
        if provider is None:
            data.pop("favorites", None)
        else:
            store.account_check(profile, provider.name, provider.account())
            rows = provider.favorites()
            known = defaultdict(set)
            for feed, records in store.records(profile).items():
                if feed in (Feed.HISTORY, Feed.RATINGS):
                    for r in records:
                        if r.media.tmdb:
                            known[str(MediaKey(r.media.type, r.media.tmdb))].add(r.media)
            matched = {}
            for item in rows:
                if not item.tmdb:
                    continue
                key = str(MediaKey(item.type, item.tmdb))
                if not known[key] or any(a and b and a != b for ref in known[key]
                                         for a, b in ((item.imdb, ref.imdb), (item.tvdb, ref.tvdb))):
                    continue
                matched[key] = {"key": key, "title": item.title, "year": item.year}
            data["favorites"] = {"at": time.time(), "items": list(matched.values())}
            data["favorites"] = applicable(data)
        store.save(profile, before["provider"], before["account_digest"], {}, data,
                   before["updated_at"], expected=before)


def overlay(signals, source):
    if not source or not source["items"]:
        return signals
    existing = {seed.key: seed for seed in signals.seeds}
    evidence = dict(signals.title_evidence)
    for item in source["items"]:
        key = MediaKey.parse(item["key"])
        if key in signals.excluded or signals.ratings.get(key, 1) <= .5 or evidence.get(key, 0) <= 0:
            continue
        seed = existing.get(key) or Seed(key, item["title"], evidence[key] * .65, year=item["year"])
        evidence[key] = min(1., evidence[key] + .12)
        existing[key] = replace(seed, reason="favorite", weight=min(1., seed.weight + .12))
    counts = defaultdict(int)
    seeds = []
    for seed in sorted(existing.values(), key=lambda s: (-s.weight, str(s.key))):
        if counts[seed.key.media_type] < SEEDS_PER_TYPE:
            seeds.append(seed)
            counts[seed.key.media_type] += 1
    return replace(signals, seeds=tuple(seeds), title_evidence=evidence)
