"""A bounded pass over current tracker references and the existing public detail cache."""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
from itertools import zip_longest

from discovery.model import MediaType
from discovery.net import RequestBudget

from .enrichment import CachedTMDB
from .learning import DAY
from .model import Feed


def _reference(media):
    # Private keys are only local resume markers. A changed cross-ID starts a new check.
    value = f"{media.type.value}/{media.tmdb}/{media.imdb}/{media.tvdb}"
    if not (media.tmdb or media.imdb or media.tvdb):
        value += f"/{media.title}/{media.year}"
    return sha256(value.encode()).hexdigest()


def _order(lanes, start):
    first, second = MediaType
    if start == second.value:
        first, second = second, first
    for pair in zip_longest(sorted(lanes[first]), sorted(lanes[second])):
        for item in pair:
            if item:
                yield item[-1]


def project(resolver, feeds, previous, now):
    """Cache hits cost no requests. Retain only waiting references still present in these feeds.

    A logical pass number prevents new arrivals from indefinitely displacing older work, including
    consecutive one-request passes within a single second. Failed requests move to the back.
    """
    prior = previous.get("enrichment", {})
    cycle = prior.get("cycle", 0) + 1
    waiting = prior.get("queue", {})
    next_kind = prior.get("next", MediaType.MOVIE.value)
    client = resolver.client
    online = client is not None and not client.offline
    if online and client.budget.remaining is None:
        # An unbounded standalone client gets a private per-operation budget.
        from copy import copy
        client = copy(client)
        client.budget = RequestBudget(120)
        resolver = CachedTMDB(client, cancel=resolver.cancel)
    refs, priority = {}, {}
    watched = set()
    aliases = {}
    for feed, records in feeds.items():
        for row in records:
            if row.media not in aliases:
                aliases[row.media] = _reference(row.media)
            ref = aliases[row.media]
            refs.setdefault(ref, row.media)
            if feed == Feed.HISTORY:
                watched.add(ref)
            rank = 0 if feed == Feed.RATINGS else 1 if feed == Feed.HISTORY else 2
            priority[ref] = min(priority.get(ref, (3, 0)), (rank, -row.at))

    titles, queue, conflicts = {}, {}, set()
    lanes = defaultdict(list)
    advanced = 0
    for ref, media in refs.items():
        result = resolver.lookup(media, cache_only=True)
        titles[ref] = result.title
        first, due, state = waiting.get(ref, (cycle, 0, "pending"))
        if result.status == "ready":
            advanced += int(ref in waiting or not prior)
            continue
        if result.status in {"conflict", "missing", "insufficient"}:
            if result.status == "conflict":
                conflicts.add(ref)
            # A cached contradiction is conclusive while fresh. Aged evidence still
            # blocks the identity and can be rechecked on the next bounded pass.
            if not result.stale:
                continue
        if state == "missing":
            titles[ref] = None   # an uncached HTTP 404 must not revert to tracker-only
        queue[ref] = [first, due, state]
        if due <= now:
            lanes[media.type].append((first, result.status == "stale", *priority[ref], ref))

    stopped, attempted = None, 0
    for ref in _order(lanes, next_kind):
        if not online or client.budget.remaining == 0:
            stopped = "offline" if not online else "BudgetExhausted"
            break
        media = refs[ref]
        result = resolver.lookup(media)
        attempted += 1
        next_kind = (MediaType.SERIES if media.type is MediaType.MOVIE else MediaType.MOVIE).value
        if result.stop:
            stopped = result.stop
            break
        if result.status == "transient":
            queue[ref] = [cycle + 1, now + 3600, "transient"]
            continue
        conflicts.discard(ref)
        titles[ref] = result.title
        if result.status == "missing":
            queue[ref] = [cycle + 1, now + 7 * DAY, "missing"]
        elif result.status == "conflict":
            conflicts.add(ref)
            del queue[ref]
        elif result.status == "ready":
            advanced += 1
            del queue[ref]

    progress = now if advanced else previous.get("coverage", {}).get("last_progress_at")
    by_type = {}
    for kind in MediaType:
        pending = [entry for ref, entry in queue.items() if refs[ref].type is kind]
        deferred = sum(entry[1] > now for entry in pending)
        by_type[kind.value] = {
            "pending": len(pending), "deferred": deferred, "ready_to_enrich": len(pending) - deferred,
            "conflicts": sum(refs[r].type is kind for r in conflicts & watched),
        }
    coverage = {"last_progress_at": progress, "last_pass_at": now, "attempted": attempted,
                "advanced": advanced, "stopped": stopped}
    state = {"cycle": cycle, "queue": queue, "next": next_kind}
    return {media: titles[ref] for media, ref in aliases.items()}, state, coverage, by_type
