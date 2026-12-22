"""Synthetic comparison for materially disconnected automatic TV fallbacks.

The family classification reflects affinity. It does not establish age suitability.
"""
from . import cross_format, direct_shelves, family_options
from .coherence import KIDS
from .dynamic_shelves import Premise, _anchors, _genres
from .model import MediaType


def _disconnected(pool, slot, opts, old, *, shortage=False):
    if (pool.kind is not MediaType.SERIES or not pool.family or not pool.use_tracker or pool.audiences
            or slot.mode != "auto" or slot.size < 5 or (not shortage and len(old.items) < 5) or opts.get("fixed_interests")
            or slot.filters and slot.filters.genres or old.provenance.get("instruction")
            or old.provenance.get("editorial_snapshot") or old.recipe_id == "more_like"
            or not all(direct_shelves._verified(i, pool) for i in old.items)):
        return False
    # A crossover or a missing catalogue record cannot trigger a substitution.
    if sum(not KIDS.intersection(pool.items[i.key].item.genre_ids) for i in old.items) * 3 < 2 * len(old.items):
        return False
    signals = pool.signals
    watched = signals.watched | (signals.completed or frozenset())
    positive = {k for k, value in signals.ratings.items() if value >= .7}
    positive.update(s.key for s in signals.seeds if s.reason == "favorite")
    for key in watched | positive:
        work = pool.catalog.items.get(key)
        genres = work.item.genre_ids if work else signals.genres_of(key)
        if (genres and not KIDS.intersection(genres)) or (work and cross_format._explicit(work)):
            return False
    if pool.anchors:
        return bool(family_options._support(pool))
    return cross_format._interest(pool, _anchors(signals, MediaType.MOVIE)) == cross_format.FAMILY


def _cuts(pool):
    """Separate comedy, adventure and fantasy. Drama is never sufficient support."""
    menu = {}
    why = "Several animated titles you watched share a Kids or Family classification with these series."

    def add(title, tags, weight):
        if not pool.anchors:
            tags = (*tags, "ranking:family")
        if tags not in menu:
            menu[tags] = Premise(title, tags, why, weight)
        menu[tags].members[key] = f"{item.year} · {', '.join(_genres(item))}"

    for key, work in pool.items.items():
        item = work.item
        genres = set(item.genre_ids)
        if (not family_options._aligned(work) or item.vote_count < 25 or item.vote_average < 6.5
                or {"horror", "thriller", "dark-comedy"}.intersection(work.tones)
                or cross_format._SERIES[cross_format.HORROR].intersection(work.facts)):
            continue
        # Require comedy or adventure plus a distinct corroborating
        # classification on a drama crossover. Family drama alone is ambiguous.
        if 18 in genres and not (10765 in genres or KIDS <= genres):
            continue
        if 35 in genres:
            if 10762 in genres:
                add("Kids' Comedies", ("genre:10762", "genre:35"), .42)
            if 10765 in genres:
                add("Sci-Fi and Fantasy Comedies", ("genre:10765", "genre:35"), .24)
            if 10751 in genres:
                add("Family Comedies", ("genre:10751", "genre:35"), .15)
            if "Sitcoms" in work.subjects:
                add("Kids and Family Sitcoms", ("family:combined", "sitcom"), .32)
        if {10759, 10765} <= genres:
            add("Sci-Fi and Fantasy Adventures", ("genre:10759", "genre:10765"), .35)
        if 10765 in genres and {35, 10759}.intersection(genres):
            add("Sci-Fi and Fantasy for Families", ("genre:10765", "family:combined"), .09)
    return list(menu.values())


def _native(pool, cuts):
    # Use only members of the existing screened native cuts. No animation
    # exception, no transfer, and no claim of comedy throughout the shelf.
    members = {key: proof for cut in cuts for key, proof in cut.members.items()
               if 16 not in pool.items[key].item.genre_ids}
    return Premise("Kids & Family Series", ("family:combined", "ranking:family"),
                   "These series share a Kids or Family classification with several films you watched.",
                   .05, members)


def shortfall(pool, slot, opts, today, page, old):
    """One native ranking when a due automatic slot has at most one unrelated result."""
    if (len(old.items) > 1 or opts.get("rotate_names") is False or pool.anchors
            or not old.items and (old.recipe_id != "composed" or old.params or old.title or old.provenance)
            or not _disconnected(pool, slot, opts, old, shortage=True)):
        return
    proposal = _native(pool, _cuts(pool))
    if len(proposal.members) < slot.size:
        return
    choices = []
    pool._choose(slot, opts, today, page, old, {}, [proposal], collect=choices)
    return family_options.best(pool, choices, page, slot.size)


def _returning(pool, slot, opts, today, page, old, cuts):
    """Only after a disconnected fallback beats every ordinary native cut on novelty."""
    if pool.anchors or not page.displayed or opts.get("rotate_names") is False:
        return
    native = _native(pool, cuts)
    world = Premise("Kids & Family TV Around the World", (*native.tags, "world"), native.why, .12)
    for key, proof in native.members.items():
        item = pool.items[key].item
        if len(item.countries) == 1:
            world.members[key] = f"Origin · {item.countries[0]} · {proof}"
    # The family comparison allows earlier displays outside the hard recent
    # window. Keep the normal eligibility, reservations, stems and franchise checks.
    choices = []
    pool._choose(slot, opts, today, page, old, {}, [*cuts, world, native],
                 collect=choices, family_menu=True)
    alternatives = []
    for score, premise, items in choices:
        views = [page.displayed[i.stremio_id] for i in items]
        if views[0] or max(views) > 1 or views.count(0) * 3 < slot.size:
            continue
        alternatives.append((score - .18 * sum(views), premise, items))
    return family_options.best(pool, alternatives, page, slot.size)


def choose(ballot, cards):
    """Use unclaimed native TV candidates after ordinary and direct shelves settle."""
    pool, slot, opts, today, page, old = (ballot.pool, ballot.slot, ballot.opts, ballot.today,
                                         ballot.page, ballot.old)
    if len(old.items) != 1 and not _disconnected(pool, slot, opts, old):
        return
    for key, card in cards.items():
        if key != old.row_key:
            items = card.get("items", ())
            page.add(card.get("name", ""), (i["id"] for i in items if i.get("id")), (i.get("name") for i in items))
    if len(old.items) == 1:
        return shortfall(pool, slot, opts, today, page, old)
    # Only a real transfer may use the animation exception. Native rankings
    # below obey ordinary eligibility even while that transfer is reserved.
    if not pool.anchors and cross_format.RESERVATION not in page.active_subjects | page.recent_subjects:
        bridge = cross_format._proposal(pool, old, cross_format.FAMILY, Premise)
        if bridge and (result := pool._choose(slot, opts, today, page, old, {}, [bridge])):
            return result
    proposals = _cuts(pool)
    if not proposals:
        return
    choices = []
    pool._choose(slot, opts, today, page, old, {}, proposals, collect=choices)
    if choices:
        return family_options.best(pool, choices, page, slot.size)
    return _returning(pool, slot, opts, today, page, old, proposals)
