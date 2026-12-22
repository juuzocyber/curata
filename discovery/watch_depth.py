"""A last local choice for a short, spontaneously generated watch shelf."""
from dataclasses import replace
from itertools import combinations

from . import direct_evidence, direct_shelves, media_mix, vocab
from .coherence import KIDS
from .dynamic_shelves import Premise, normalized
from .filters import Filters
from .recipes import MoreLike, RecipeContext
from .semantic.hybrid import YEAR_TOLERANCE


def _matches(pool, anchor, seed, available):
    edges = pool.catalog.edges.get(anchor.key, ())
    genres = set(seed.item.genre_ids) - {16, 18, 99}
    anime = media_mix.candidate_is_anime(seed.item)
    for key in available:
        work = pool.items[key]
        item = work.item
        if (item.original_language != seed.item.original_language or not genres.intersection(item.genre_ids)
                or media_mix.candidate_is_anime(item) != anime):
            continue
        link = direct_evidence.compare(seed, work, edge=key in edges)
        if direct_shelves._additional(link, key, anchor, seed, pool, edges):
            yield key, link


def _anchors(pool, slot, opts, today, page, reserved):
    signals = pool.signals
    ctx = RecipeContext(pool.kind, today, opts.get("region", ""), signals, lambda _: None)
    available = None
    checked = 0
    for anchor in sorted(signals.seeds, key=lambda a: (-a.weight, a.key)):
        key = anchor.key
        seed = pool.items.get(key)
        if (not seed or key not in signals.watched or key in signals.excluded or str(key) in reserved
                or signals.ratings.get(key, 1) <= .5 or signals.title_evidence.get(key, 1) <= .18
                or not anchor.title or len(anchor.title) > 42 or not seed.item.original_language
                or normalized(seed.item.title) != normalized(anchor.title)
                or anchor.year and abs(seed.item.year - anchor.year) > YEAR_TOLERANCE
                or KIDS.intersection(seed.item.genre_ids)):
            continue
        if available is None:
            # Every anchor uses this exact recipe and vote floor. Exclude
            # *all* watches, including both named works on a paired shelf.
            plan = MoreLike().build(dict(seed=str(key), seed_title=anchor.title), ctx)
            scoped = replace(slot, filters=(slot.filters or Filters()) & plan.filters.excluding(signals.watched))
            available = [k for k in pool.eligible(scoped, today, page, opts)
                         if pool.items[k].identity.imdb_id not in page.displayed
                         and pool.items[k].item.vote_average >= 6.0
                         and not KIDS.intersection(pool.items[k].item.genre_ids)]
            if len(available) < slot.size:
                return
        links = dict(_matches(pool, anchor, seed, available))
        if len(links) >= 3:
            yield anchor, seed, links
        checked += 1
        if checked == 96:
            break


def _add(premise, anchor, key, link):
    if key not in premise.links or link.score > premise.links[key][0]:
        premise.links[key] = (link.score, anchor.key, link.specific)
        premise.members[key] = f"Shared with {anchor.title} · {link.proof}"


def _options(pool, slot, opts, today, page, reserved):
    anchors = sorted(_anchors(pool, slot, opts, today, page, reserved), key=lambda a: -len(a[2]))
    # Limit pair comparisons. A watch that only supports a few matches
    # can contribute to a group without taking over a named shelf.
    named = [a for a in anchors[:12] if len(a[2]) >= 10]
    for count in (1, 2):
        for group in combinations(named, count):
            if count == 2:
                (_, a, left), (_, b, right) = group
                if (len(left.keys() | right.keys()) < slot.size or left.keys() == right.keys()
                        or a.franchise and a.franchise == b.franchise
                        or a.item.original_language != b.item.original_language
                        or not (direct_evidence.compare(a, b).strong or direct_evidence.compare(b, a).strong)):
                    continue
            if sum(len(links) for _, _, links in group) < slot.size:
                continue
            names = " and ".join(a.title for a, _, _ in group)
            if len(names) > 69:
                continue
            tags = ("seed", "watch-depth", *(f"seed:{a.key}" for a, _, _ in group))
            premise = Premise("Because You Watched " + names, tags,
                              "These picks share story details or a combination of genres with what you watched.", .22)
            for anchor, _, links in group:
                for k, link in links.items():
                    _add(premise, anchor, k, link)
            if len(premise.members) >= slot.size:
                yield premise

    # A collection inspired by several watches can carry a common genre
    # heading. The genre itself never admits a title. Each card still names
    # the particular watch and shows its independently checked connection.
    groups = {}
    names = vocab.genre_names(pool.kind)
    for anchor, seed, links in anchors:
        genres = (set(seed.item.genre_ids) & names.keys()) - {16, 18, 99, 10751, 10762}
        for k, link in links.items():
            for genre in sorted(genres.intersection(pool.items[k].item.genre_ids)):
                if genre not in groups:
                    groups[genre] = Premise(vocab.genre_phrase(pool.kind, genre) + " Picked for You",
                                            ("seed", "watch-depth", "watch-group", f"genre:{genre}"),
                                            "Each pick has a connection to a title you watched.", .19)
                _add(groups[genre], anchor, k, link)
    yield from (p for p in groups.values() if len(p.members) >= slot.size)


def best(info, page, old, reserved):
    pool, slot = info.pool, info.slot
    if (page.seed_used or pool.family or pool.audiences or not pool.use_tracker
            or not 0 < len(old.items) < slot.size or slot.size < 20
            or not all(direct_shelves._verified(i, pool) for i in old.items)):
        return
    options = list(_options(pool, slot, info.opts, info.today, page, reserved))
    if not options:
        return
    choices = []
    pool._choose(slot, info.opts, info.today, page, old, {}, extra=options, collect=choices)
    best = None
    for score, premise, items in choices:
        if (len(items) != slot.size or len({i.stremio_id for i in items}) != slot.size
                or any(pool.items[i.key].item.vote_average < 6.4 for i in items[:10])
                or not all(direct_shelves._verified(i, pool) and premise.members[i.key] for i in items)):
            continue
        links = [premise.links[i.key] for i in items]
        seeds = [t for t in premise.tags if t.startswith("seed:")]
        rank = (bool(seeds), sum(specific for _, _, specific in links[:10]), sum(s for s, _, _ in links[:10]),
                -len(seeds), score, premise.title)
        if best is None or rank > best[0]:
            best = rank, premise, items
    if best:
        return best[1:]
