"""Bounded cache-only comparison of automatic alternatives on the actual page."""
from .shelf_names import idea
from .strategist import generic


def supported(params):
    # For these two interpretations, even a nearby vector plus a broad genre
    # failed the membership audit. Keep directly evidenced subcollections.
    return bool(params.get("facet")) or params.get("concept") not in {
        "morally_complex_crime", "philosophical_anime"}


def recycled(row, history):
    if len(row.items) < 5:
        return False
    head = {item.key for item in row.items[:5]}
    return any(len(head.intersection(i.key for i in old.items[:5])) >= 4 for old in history)


def utility(row, size, kind, recent, live, session):
    shown = row.items[:size]
    head = {i.key for i in shown[:5]}
    keys = {i.key for i in shown}
    peers = {i.key for r in live for i in r.items}
    seen = {i.key for r in recent for i in r.items}
    overlap = max((len(head & {i.key for i in r.items[:5]}) for r in recent), default=0)
    tail = keys - head
    score = .30 * len(shown) / size
    score -= .085 * len(head & seen) + .14 * max(0, overlap - 1)
    score -= .13 * len(head & peers) + .12 * len(tail & (seen | peers)) / max(1, len(tail))
    if any(idea(row.title) == idea(r.title) for r in [*live, *recent]):
        score -= .18
    if generic(row.recipe_id, row.params, row.media_type):
        score -= .14
    if row.recipe_id in {"actor", "director"} and any(r.recipe_id == row.recipe_id for r in live):
        score -= .09
    if row.recipe_id in {"theme", "concept"}:
        score += .10
        if row.params.get("facet"):
            score += .08
    if row.params.get("concept") in {"morally_complex_crime", "philosophical_anime", "slow_burn_mysteries"}:
        score -= .36  # A generic crime, animation or mystery match cannot validate these claims.
    if kind == "for_you" and row.recipe_id in {"more_like", "more_like_these", "top_picks"}:
        score += .15
    if session is not None:
        franchises = [session.franchise_of(k) for k in head]
        families = [f for f in franchises if f]
        score -= .12 * (len(families) - len(set(families)))
    score -= .1 * (len(head) - len({i.title.casefold() for i in shown[:5]}))
    return score


def recent_rows(history):
    """Group generations are independent, including on staggered schedules."""
    latest = {}
    for r in history:
        latest[r.group] = max(latest.get(r.group, -1), r.generation)
    return [r for r in history if r.generation >= latest[r.group]-1]
