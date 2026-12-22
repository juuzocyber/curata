"""Final Standard comparison after all live rows, holds and verified fallback choices are known."""
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date

from discovery import direct_shelves, extra_choices, page_variety
from discovery.dynamic_shelves import Pool, _page_idea
from discovery.filters import Filters
from discovery.model import RowStatus
from discovery.shelf_names import idea
from . import dynamic_shelves as ds


@dataclass
class Automatic:
    group: dict
    pool: Pool
    slot: object
    opts: dict
    history: list
    refs: dict
    today: date
    future: list
    watch: bool = False

    def page(self, key, cards, live, old):
        return ds._page(self.group, key, cards, live, self.history, self.refs, old.generation,
                        self.opts["repetition"], (), self.future)


def _options(info, page, old, short, crowded):
    """Ask the ordinary picker for complete, independently eligible proposals."""
    pool, slot = info.pool, info.slot
    args = info.opts, info.today, page, old, {}
    choices = []
    pool._choose(slot, *args, collect=choices, ideas=True)
    if crowded and not pool.comedy and not pool.viewing_language:
        # A second pass may only narrow eligibility. A crossover can
        # otherwise appear to offer variety while repeating the same genre.
        narrower = (slot.filters or Filters()) & Filters(genres_none=frozenset(crowded))
        pool._choose(replace(slot, filters=narrower), *args, collect=choices, ideas=True)
    if short and (not slot.filters or slot.filters == Filters(exclude=slot.filters.exclude)):
        for p in extra_choices.reserves(pool, slot.size, page):
            if len(p.members) >= slot.size:
                pool._choose(slot, *args, extra=[p], collect=choices)
        if slot.size >= 20:
            extra = list(extra_choices.large_collections(pool, slot.size))
            if extra:
                pool._choose(slot, *args, extra=extra, collect=choices)
    for score, p, items in choices:
        if ("seed" in p.tags or len(items) != slot.size or len({i.stremio_id for i in items}) != slot.size
                or not all(direct_shelves._verified(i, pool) and p.members.get(i.key) for i in items)):
            continue
        yield score, p, items


def _eligible(old, pool):
    return (not pool.audiences and not pool.family and old.status in {RowStatus.FRESH, RowStatus.FALLBACK}
            and (old.recipe_id in {"concept", "theme", "composed", "genre_blend"}
                 or old.recipe_id == "top_picks" and old.provenance.get("local_retrieval") == "local-direct")
            and "seed" not in old.provenance.get("dynamic_shelf", {}).get("requires", ())
            and not old.provenance.get("instruction") and not old.provenance.get("editorial_snapshot")
            and all(direct_shelves._verified(i, pool) for i in old.items))


def _best(info, key, page, old, balance, clashes, crowded, families):
    pool = info.pool
    previous = [pool.items[i.key] for i in old.items]
    short = len(previous) < info.slot.size
    generic = old.recipe_id == "top_picks" or old.title in {"Dramas", "Drama Series", "Top Picks for You"}
    story = "story" in old.provenance.get("dynamic_shelf", {}).get("requires", ())
    repeats = idea(old.provenance.get("display_title") or old.title) in page.recent_names
    returning = sum(i.stremio_id in page.displayed for i in old.items)
    def shared(works):
        return sum(bool(w.franchise and families[w.franchise] > 0) for w in works)
    repeated_series = shared(previous)
    repair = short or generic or clashes or repeats
    outlook = getattr(info.slot, "freshness", None)
    worn = (outlook and not short and
            (outlook.familiar(old.provenance.get("display_title") or old.title) >= .45
             or sum(outlook.cost(i.stremio_id) for i in old.items) >= .16 * len(previous)))
    if not (repair or crowded or repeated_series or returning or worn):
        return
    if families and (short or repeated_series):
        # Avoid discarding a complete premise just because one of the first
        # ranked titles belongs to a franchise already on a different shelf.
        exclude = {w.identity.imdb_id for w in pool.items.values()
                   if w.franchise and w.franchise in families}
        page = replace(page, external=page.external | exclude)
    best = None
    for score, proposal, items in _options(info, page, old, short or worn, crowded):
        is_story = "story" in proposal.tags
        if ((story or old.recipe_id == "top_picks") and not is_story
                or _page_idea(proposal.title) == _page_idea(old.title)):
            continue
        works = [pool.items[i.key] for i in items]
        if not page_variety.comparable(pool, previous, works):
            continue
        seen = sum(i.stremio_id in page.displayed for i in items)
        overlap = shared(works)
        if seen > returning or overlap > repeated_series:
            continue
        topics = page_variety.topics(works)
        better = crowded and balance.improves(key, topics)
        fresh = seen < returning or overlap < repeated_series
        if worn and is_story:
            delta = (outlook.collection(proposal.title, works, pool, info.opts)
                     - outlook.collection(old.provenance.get("display_title") or old.title,
                                          previous, pool, info.opts))
            fresh |= delta > .16
        gain = balance.gain(key, topics)
        if not (repair or better or fresh) or (not short and gain < 0):
            continue
        if not short and not is_story and not better and not any(
                t.startswith(("subject:", "focus:")) for t in proposal.tags):
            continue
        if pool.model:
            score += pool.model.premise(proposal.tags, works)
        reused = short and info.slot.size >= 20 and extra_choices.reused_cut(proposal, page)
        rank = (is_story, bool(better), not reused, -seen, -overlap, gain, score, proposal.title)
        if best is None or rank > best[0]:
            best = rank, proposal, items, topics
    if best:
        _, p, items, topics = best
        return ds._composed(old, p, items), topics


def finish(automatic, selection, cards, accept):
    pool = next(iter(automatic.values())).pool
    catalog = pool.catalog
    required = selection.inventory.required_snapshot
    if required is not None and required is not catalog.snapshot:
        return
    live = {r.row_key: r for _, results, _, _ in selection.pending.values() for r in results}
    empty = {k: r for missing, _ in selection.recovery.values() for k, r in missing.items()}
    lookup = {(k.media_type.value, alias): w for k, w in catalog.items.items()
              for alias in (w.identity.imdb_id, f"tmdb:{k.tmdb_id}")}
    visible = {k: [lookup.get((card["type"], i["id"])) for i in card["items"]] for k, card in cards.items()}
    # Held automatic rows consume room too. Charts and directed collections
    # reserve their items but never inflate the budget for a favorite.
    held = {card["id"] for peer in selection.held for card in peer.get("rows", ())
            if card.get("standard_auto") and card.get("items")}
    shelves = {k: page_variety.topics(works) for k, works in visible.items() if works and (k in automatic or k in held)}
    balance = page_variety.Balance(page_variety.signals_of(pool), shelves)
    for key in automatic:
        cards[key]["standard_auto"] = True
    for key in sorted(automatic, key=lambda k: (len(visible[k]) - automatic[k].slot.size,
                                                -len(balance.crowded(k)))):
        info = automatic[key]
        old = live.get(key) or empty.get(key)
        if old is None or info.pool.catalog is not catalog:
            continue
        if info.watch and old.recipe_id in {"more_like", "more_like_these"}:
            from discovery import watch_depth
            if (info.pool.audiences or info.pool.family or len(old.items) >= info.slot.size
                    or not all(direct_shelves._verified(i, info.pool) for i in old.items)):
                continue
            reserved = {seed for row in [*info.history, *live.values()]
                        for seed in (row.params.get("seed"), *(row.params.get("seeds") or ())) if seed}
            reserved.update(t[5:] for row in info.history
                            for t in row.provenance.get("dynamic_shelf", {}).get("requires", ())
                            if t.startswith("seed:"))
            choice = watch_depth.best(info, info.page(key, cards, live, old), old, reserved)
            if choice:
                revised = ds._composed(old, *choice)
                if accept({old.group: {key: revised}}):
                    live[key] = revised
                    visible[key] = [info.pool.items[i.key] for i in revised.items]
                    balance.shelves[key] = page_variety.topics(visible[key])
            continue
        if not _eligible(old, info.pool):
            continue
        page = info.page(key, cards, live, old)
        clashes = _page_idea(old.title) in page.headings
        families = Counter(w.franchise for k, works in visible.items() if k != key for w in works
                           if w and w.franchise)
        change = _best(info, key, page, old, balance, clashes, balance.crowded(key), families)
        if change:
            revised, topics = change
            if accept({old.group: {key: revised}}):
                live[key] = revised
                visible[key] = [info.pool.items[i.key] for i in revised.items]
                balance.shelves[key] = topics
