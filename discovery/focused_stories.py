"""Compare a repeated, precise premise for a viewer with two strong signals."""
from copy import deepcopy

from . import build_ideas, story_themes
from .direct_shelves import _verified
from .dynamic_shelves import Premise, normalized, subjects_of
from .shelf_evidence import defend


def _common(pool):
    watched = pool.signals.watched | (pool.signals.completed or frozenset())
    if len(pool.anchors) != 2 or not pool.anchors.keys() <= watched & pool.items.keys():
        return set()
    a, b = (pool.items[k] for k in pool.anchors)
    if (a.franchise and a.franchise == b.franchise
            or normalized(a.item.title) == normalized(b.item.title)
            or build_ideas._context(a) != build_ideas._context(b)):
        return set()
    return set.intersection(*({(g, t) for g, t, _ in story_themes.matches(w)} for w in (a, b)))


def _reserve(page, key, current, cards):
    # Keep temporal and future holds. Replace only the provisional peer
    # cards, including rows changed by the immediately preceding comparison.
    page = deepcopy(page)
    for peer, card in cards.items():
        if peer == key:
            continue
        row = current.get(peer)
        if row and row.provenance.get("dynamic_shelf"):
            page.add(row.title, (i.stremio_id for i in row.items), (i.title for i in row.items),
                     row.provenance["dynamic_shelf"].get("requires", ()))
        else:
            page.add(card.get("name") or "", (i["id"] for i in card["items"]),
                     (i.get("name", "") for i in card["items"]))
    return page


def _fit(pool, entries):
    values = [pool.affinity[i.key] for i in entries]
    return .5 * sum(values[:5]) / 5 + .5 * sum(values) / len(values)


def refine(cards, current, ballots, compose):
    """At most one fully verified replacement, within the same genre."""
    best = None
    for key, ballot in ballots.items():
        pool, slot = ballot.pool, ballot.slot
        row = current[key]
        tags = row.provenance.get("dynamic_shelf", {}).get("requires", ())
        if (row.generation or row.recipe_id != "composed" or len(row.items) != slot.size or slot.size < 5
                or not tags or "seed" in tags or "paired" in tags
                or any(not _verified(i, pool) for i in row.items)):
            continue
        common = _common(pool)
        if not common:
            continue
        works = [pool.items[i.key] for i in row.items]
        if pool.subject_count[row.title] and defend(row.title, works):
            continue
        interests = {(f"genre:{g}", title) for g, title in common
                     if all(g in w.item.genre_ids for w in works)}
        available = [p for p in build_ideas.story_options(pool, slot.size, Premise)
                     if any((tag, p.title) in interests for tag in p.tags)]
        limit = min((len(p.members) for p in available if p.title == row.title), default=None)
        proposals = [p for p in available if p.title != row.title
                     and (limit is None or len(p.members) * 4 <= limit * 3)]
        if not proposals:
            continue
        page = _reserve(ballot.page, key, current, cards)
        # Never offer another copy where a peer already covers a shared premise.
        if any(subjects_of(name) & page.active_subjects for _, name in common):
            continue
        choices = []
        pool._choose(slot, ballot.opts, ballot.today, page, row, {}, proposals, collect=choices)
        for score, proposal, items in choices:
            if len(items) != slot.size:
                continue
            # A stronger hook should not cost the viewer a substantially
            # worse selection of titles. Compare the actual opening and tail.
            loss = _fit(pool, row.items) - _fit(pool, items)
            if loss > .12:
                continue
            priority = ("story" not in tags, score - loss, proposal.title)
            if best is None or priority > best[0]:
                best = priority, key, compose(ballot.old, proposal, items)
    return {best[1]: best[2]} if best else {}
