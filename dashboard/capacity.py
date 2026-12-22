"""Resolve repeated native titles once every generated and held shelf is visible."""
from collections import defaultdict
from dataclasses import replace

from discovery.model import IMDB_ID, RowStatus


# Only native recommendations can have accepted soft cross-group conflicts.
# Keep seed promises, charts, named collections and reviewed replacements intact.
_NATIVE = {"concept", "theme", "composed", "genre_blend", "genre_essentials", "anime",
           "world_cinema", "hidden_gems", "rediscovered"}


def _editable(card, row, slot, generation):
    return (slot.mode == "auto" and not slot.fixed_theme and slot.duplicates == "avoid"
            and row.recipe_id in _NATIVE and row.status is not RowStatus.LAST_GOOD
            and not row.params.get("order") and not row.params.get("sort")
            and not any(k in row.provenance for k in ("dynamic_shelf", "local_retrieval",
                                                       "instruction", "editorial_snapshot"))
            and row.generation == generation and slot.key == row.row_key
            and slot.media_type == row.media_type and card["type"] == row.media_type.value
            and card.get("status") == row.status.value and card.get("target") == slot.size
            and card["name"] == (row.provenance.get("display_title") or row.title)
            and 1 < len(row.items) <= slot.size and len(card["items"]) == len(row.items)
            and len({i.stremio_id for i in row.items}) == len(row.items)
            and all(i.key.media_type == row.media_type and IMDB_ID.fullmatch(i.imdb_id or "")
                    and i.imdb_id == i.stremio_id == c["id"]
                    for i, c in zip(row.items, card["items"])))


def settle(cards, pending, allocations, fill_summary):
    """Use only strict ordered subsets. No new titles or additional provider work.

    A group being held has no allocation. Its displayed IDs, like pinned IDs,
    are reservations. A verified candidate's TMDB key also reserves its IMDb
    equivalent when a selection uses the other spelling.
    """
    if not allocations:
        return
    rows, available, aliases = {}, {}, {}
    for group_id, (_, generated, _, _) in pending.items():
        for index, row in enumerate(generated):
            key = row.row_key
            if key not in allocations or key not in cards or row.group != group_id:
                continue
            slot, generation = allocations[key]
            if not _editable(cards[key], row, slot, generation):
                continue
            rows[key] = generated, index, row
            available[key] = len(row.items) - max(1, slot.min_items or 1)
            for item in row.items:
                aliases[row.media_type.value, f"tmdb:{item.key.tmdb_id}"] = item.stremio_id

    claims = defaultdict(list)
    for key, card in cards.items():
        for rank, item in enumerate(card["items"]):
            kind, identity = card["type"], item["id"]
            claims[kind, aliases.get((kind, identity), identity)].append((key, rank))

    # Handle non-negotiable reservations and preferred minima first. Resolve
    # complete collections before competing partial ones, so a scarce partial
    # shelf can retain its other matches. Prefer the stronger native rank next.
    # Equal ties retain layout order. Two irreducible claims stay unchanged.
    conflicts = [entries for entries in claims.values() if len(entries) > 1]
    complete = {k for k in rows if len(cards[k]["items"]) == cards[k]["target"]}

    def priority(key):
        return key in rows, available.get(key, 0) > 0, key not in complete

    conflicts.sort(key=lambda entries: min(priority(k) for k, _ in entries))
    remove = defaultdict(set)
    for entries in conflicts:
        owner, _ = min(entries, key=lambda pair: (priority(pair[0]), pair[1]))
        for key, rank in entries:
            if key != owner and available.get(key, 0) > 0:
                remove[key].add(rank)
                available[key] -= 1
                complete.discard(key)

    for key, omitted in remove.items():
        generated, index, row = rows[key]
        card = cards[key]
        kept = [i for i in range(len(row.items)) if i not in omitted]
        items = tuple(replace(row.items[i], rank=n) for n, i in enumerate(kept, 1))
        fill = dict(row.provenance.get("fill") or {})
        fill.update(found=len(items), limited_by="shared",
                    peer_duplicates=fill.get("peer_duplicates", 0) + len(omitted))
        updated = replace(row, items=items, provenance={**row.provenance, "fill": fill})
        card.update(items=[card["items"][i] for i in kept], fill=fill_summary(updated, card["target"]))
        generated[index] = updated
