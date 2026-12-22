"""Compare the completed opening with fully verified ordinary collections."""
from dataclasses import replace

from .direct_shelves import _verified
from .dynamic_shelves import Page, _genres, _page_idea, subjects_of
from .shelf_names import idea


def _supported(pool, row, interests):
    """Protect a relevant opening, including a specific story or a close lead."""
    works = [pool.items[i.key] for i in row.items]
    for work in works[:3]:
        key = work.item.key
        if (pool.subject_count.keys() & work.subjects.keys()
                or any(key in pool.catalog.edges.get(anchor, ()) for anchor in pool.anchors)
                or max(pool.neighbors.get(key, {}).values(), default=0.) >= .68):
            return True
    hits = [bool(interests.intersection(w.item.genre_ids)) for w in works]
    return sum(hits[:5]) >= 3 or sum(hits) * 2 >= len(hits)


def _full(ballot, row):
    return (row.recipe_id in {"composed", "concept", "genre_blend"}
            and len(row.items) == ballot.slot.size >= 5
            and not row.provenance.get("editorial_snapshot")
            and not row.provenance.get("instruction")
            and "seed" not in row.provenance.get("dynamic_shelf", {}).get("requires", ())
            and all(_verified(i, ballot.pool) and i.key not in ballot.pool.signals.watched for i in row.items))


def _fits(destination, row):
    # All slot checks run again. The exact same titles remain on the page,
    # so retain temporal holds here and let the atomic commit enforce peer,
    # alias and future reservations against the other completed cards.
    pool, page = destination.pool, destination.page
    tags = row.provenance.get("dynamic_shelf", {}).get("requires", ())
    title = row.provenance.get("display_title") or row.title
    if (idea(title) in page.recent_names or subjects_of(title, tags) & page.recent_subjects
            or any(item.stremio_id in page.displayed for item in row.items)):
        return False
    allowed = pool.eligible(destination.slot, destination.today, Page(recent=page.recent), destination.opts)
    return {item.key for item in row.items} <= set(allowed)


def _place(destination, source, pool):
    """Keep the actual premise and order, with the receiving slot's identity."""
    title = source.provenance.get("display_title") or source.title
    proof = source.provenance.get("dynamic_shelf")
    if proof:
        why = source.provenance["theme"]["reason"]
    else:
        works = [pool.items[i.key].item for i in source.items]
        proof = {"premise": title, "requires": [],
                 "proofs": [f"{w.year} · {', '.join(_genres(w))}" for w in works]}
        why = "A collection to explore beyond the genres in your recent viewing."
    provenance = {"dynamic_shelf": proof, "fill": {"limited_by": "matches"},
                  "theme": {"mode": "auto", "source": "dynamic_shelf", "reason": why}}
    return replace(destination, title=title, recipe_id=source.recipe_id, recipe_version=source.recipe_version,
                   params=source.params, items=source.items, status=source.status, provenance=provenance)


def opening(cards, current, ballots, compose):
    """Only one decision, after all ordinary collections have been completed."""
    first = next((k for k in cards if k in current), None)
    if first not in ballots or ballots[first].opts.get("intent") != "for_you":
        return {}
    lead, old = ballots[first], current[first]
    pool = lead.pool
    interests = set.intersection(*(set(genres) for genres, _ in pool.anchors.values())) - {18, 16, 10751}
    if not interests or not _full(lead, old):
        return {}
    concentrated = len(pool.anchors) >= 3
    if concentrated:
        # For a unanimous interest, put the existing full specialty shelf
        # first if the automatic opening mostly misses it. Never mint a
        # new row for this case or reorder a returning viewer's homepage.
        interests &= pool.concentrated
        hits = [bool(interests.intersection(pool.items[i.key].item.genre_ids)) for i in old.items]
        if (not interests or old.generation or sum(hits[:5]) >= 2 or sum(hits) * 3 >= len(hits)
                or pool.subject_count[old.title] >= 2):
            return {}
    elif _supported(pool, old, interests):
        return {}

    def aligned(row):
        return all(interests.intersection(pool.items[i.key].item.genre_ids) for i in row.items)

    for key, other in ballots.items():
        row = current[key]
        if (key == first or other.slot.size != lead.slot.size or other.slot.mix != lead.slot.mix
                or other.opts["source"] != lead.opts["source"] or row.profile != old.profile
                or row.generation != old.generation or row.generated_at != old.generated_at
                or row.group != old.group and (concentrated or old.generation or other.opts.get("intent") != "discover")
                or not _full(other, row) or not aligned(row)
                or not _fits(lead, row) or not _fits(other, old)):
            continue
        return {first: _place(old, row, pool), key: _place(row, old, pool)}

    # On a single-group rotation, a held collection cannot participate.
    if concentrated:
        return {}
    # A full proposal built for this exact slot can still improve the opening.
    occupied = {_page_idea(c.get("name", "")) for k, c in cards.items() if k != first}
    for _, proposal, items in sorted(lead.choices, key=lambda v: (-v[0], v[1].title)):
        if _page_idea(proposal.title) in occupied or "seed" in proposal.tags:
            continue
        row = compose(lead.old, proposal, items)
        if _full(lead, row) and aligned(row) and _fits(lead, row):
            return {first: row}
    return {}
