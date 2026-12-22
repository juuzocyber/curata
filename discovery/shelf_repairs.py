"""Optional repairs for automatic Standard rows in the synthetic editor."""
from dataclasses import replace

from . import cross_format, direct_shelves, factual_recovery
from .composed import ComposedTheme
from .dynamic_shelves import Premise, _page_idea, _series_stem, normalized, subjects_of
from .filters import Filters
from .recipes import GenreEssentials, HiddenGems, RecipeContext


def distinct(ballot, cards):
    """Replace a duplicated, partial concept only with an independent full theme."""
    from . import paired_shelves
    old, pool, slot = ballot.old, ballot.pool, ballot.slot
    card = cards[old.row_key]
    name = old.provenance.get("display_title") or old.title
    peers = [c for key, c in cards.items() if key != old.row_key]
    if (not name or card["name"] != name or not pool.stories or not pool.use_tracker
            or pool.family or pool.audiences or slot.mode != "auto" or slot.filters
            or ballot.opts.get("fixed_interests") or not 0 < len(old.items) < slot.size
            or [i["id"] for i in card["items"]] != [i.stremio_id for i in old.items]
            or not any((c.get("name") or "").casefold() == name.casefold() for c in peers)):
        return
    # Retain every earlier exclusion and add the actual settled peer titles.
    page = replace(ballot.page,
                   titles=ballot.page.titles | {normalized(i["name"]) for c in peers
                                               for i in c["items"] if i.get("name")},
                   external=ballot.page.external | {i["id"] for c in peers for i in c["items"]},
                   headings=ballot.page.headings | {_page_idea(c.get("name") or "") for c in peers},
                   active_subjects=ballot.page.active_subjects |
                   {t for c in peers for t in subjects_of(c.get("name") or "")})
    choices = list(ballot.choices)
    extra = list(paired_shelves.companions(pool, slot.size, Premise))
    if extra:
        pool._choose(slot, ballot.opts, ballot.today, page, old, {}, extra, collect=choices)
    if cross_format.RESERVATION not in page.active_subjects | page.recent_subjects:
        transfers = list(factual_recovery.historical_films(pool, slot.size))
        if transfers:
            pool._choose(slot, ballot.opts, ballot.today, page, old, {}, transfers, collect=choices)
    for _, proposal, items in sorted(choices, key=lambda x: (-x[0], x[1].title)):
        if (len(items) != slot.size or "seed" in proposal.tags or _page_idea(proposal.title) in page.headings
                or subjects_of(proposal.title, proposal.tags) & page.active_subjects
                or any(i.stremio_id in page.external or normalized(i.title) in page.titles for i in items)):
            continue
        yield proposal, items


def dispersed(pool, slot, opts, today, page, old):
    """Refill a crowded single genre within the original recipe's bounds."""
    recipes = {"composed": ComposedTheme, "hidden_gems": HiddenGems, "genre_essentials": GenreEssentials}
    if (old.recipe_id not in recipes or slot.mode != "auto" or len(old.items) < 5
            or pool.family or pool.audiences or opts.get("fixed_interests")):
        return
    p = old.params
    genres = p.get("genres_all") or [p.get("genre")]
    if len(genres) != 1 or any(p.get(k) for k in (
            "genres_any", "company", "country", "language", "keywords_any", "keywords_none", "keyword_set",
            "year_from", "year_to", "runtime_min", "runtime_max", "collection")):
        return
    stems, franchises = set(), set()
    for item in old.items[:5]:
        stem = _series_stem(item.title)
        work = pool.items.get(item.key)
        franchise = work.franchise if work else None
        if (stem and stem in stems) or (franchise and franchise in franchises):
            break
        stems.add(stem)
        franchises.add(franchise)
    else:
        return
    proposal = pool.proposals.get((f"genre:{genres[0]}",))
    if not proposal:
        return
    ctx = RecipeContext(pool.kind, today, opts.get("region", ""), pool.signals, lambda _: None)
    plan = recipes[old.recipe_id]().build(p, ctx)
    if not plan or plan.exclude:
        return
    # Check the unmodified audience rules as well. Adding a genre to the
    # slot alone would misclassify it as a viewer-requested interest.
    eligible = set(pool.eligible(slot, today, page, opts))
    scoped = replace(slot, filters=(slot.filters or Filters()) & plan.filters)
    proposal = replace(proposal, why="A wider selection from the same genre, with one title per series.",
                       members={k: v for k, v in proposal.members.items() if k in eligible})
    choices = []
    pool._choose(scoped, opts, today, page, old, {}, [proposal], collect=choices)
    if choices:
        return choices[0][1:]


def documentary(pool, slot, opts, today, page, old, stats):
    """Retire a misleading automatic seed only for a sustained factual history."""
    if (slot.mode != "auto" or not pool.use_tracker or pool.family or pool.audiences
            or opts.get("fixed_interests") or len(old.items) < 5 or stats.get("supported")
            or stats.get("additional") or stats.get("family_context")):
        return
    anchor = direct_shelves._anchor(old, pool.signals)
    seed = pool.items.get(anchor.key) if anchor else None
    if (not seed or 99 not in seed.item.genre_ids or anchor.key not in pool.signals.watched
            or direct_shelves.normalized(seed.item.title) != direct_shelves.normalized(anchor.title)
            or anchor.year and abs(seed.item.year - anchor.year) > 1):
        return
    watched = list(factual_recovery._watched(pool))
    facts = [w for w in watched if w and 99 in w.item.genre_ids]
    if len(facts) < 4 or len(facts) * 5 < len(watched) * 4:
        return
    # Independent evidence for fiction in the opening. Unknown records are
    # never counted as contrary evidence. Protect real subject matches.
    contrary = 0
    for item in old.items[:5]:
        if not direct_shelves._verified(item, pool):
            continue
        work = pool.items[item.key]
        if (99 in work.item.genre_ids or work.subjects.keys() & seed.subjects.keys()
                or work.devices & seed.devices or work.item.key in pool.catalog.edges.get(anchor.key, ())
                or work.franchise and work.franchise == seed.franchise):
            return
        if {878, 14, 27, 35, 10765}.intersection(work.item.genre_ids):
            contrary += 1
    if contrary < 2:
        return
    proposals = [p for p in pool.proposals.values() if "genre:99" in p.tags]
    if proposals:
        choices = []
        pool._choose(slot, opts, today, page, old, {}, proposals, collect=choices)
        if choices:
            return min(choices, key=lambda c: (-c[0], c[1].title))[1:]
    if cross_format.RESERVATION not in page.active_subjects:
        subjects = list(factual_recovery._options(pool, slot.size))
        if subjects:
            return pool._choose(slot, opts, today, page, old, {}, subjects)
