"""Comparison-only ordering and retrieval for an automatically chosen, single named seed."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace

from . import media_mix
from .coherence import KIDS
from .concept_evidence import FACETS
from .dynamic_shelves import _series_stem, normalized
from .filters import Filters
from .model import RowItem
from .narrative import DEVICES
from .recipes import MoreLike, RecipeContext
from .semantic.hybrid import YEAR_TOLERANCE


_mode = ContextVar("direct_comparison", default="wider")

# These are vetoes only. A classification can preserve a connection in the
# original opening without qualifying a new recommendation or a displayed proof.
_STORY_GROUPS = (
    *(frozenset(f.facts) for f in FACETS.values()),
    *(frozenset((term,)) for term in sorted(DEVICES)),
    frozenset({"movie monster", "monster film", "kaiju", "kaiju film"}),
)


@contextmanager
def comparison(mode):
    """Scoped offline ablation. No persisted flag and no setting on the production engine."""
    if mode not in {"keep", "rerank", "wider"}:
        raise ValueError("Unknown direct comparison")
    token = _mode.set(mode)
    try:
        yield
    finally:
        _mode.reset(token)


def _anchor(old, signals):
    for seed in signals.seeds:
        key = seed.key
        if (str(key) != old.params.get("seed") or key.media_type is not old.media_type
                or not seed.title or seed.title != old.params.get("seed_title")
                or key in signals.excluded or signals.ratings.get(key, 1) <= .5
                or signals.title_evidence.get(key, 1) <= .18):
            continue
        reason = signals.seed_reason(seed)
        if reason != old.params.get("reason"):
            continue
        if (key in signals.watched and reason in {"watched", "rated"}
                or reason == "favorite" or reason == "related" and signals.ratings.get(key, 0) >= .7):
            return seed


def automatic(old, signals):
    return (_mode.get() != "keep" and not old.provenance.get("instruction")
            and not old.provenance.get("editorial_snapshot") and bool(_anchor(old, signals)))


def complete_watch(row, slot, signals, reserved, recipe, today, build, limit):
    """Prefer another real watch only if it has a complete, disjoint offline result."""
    from .engine import _intact, _outcome
    if limit <= 0 or not _intact(row) or not automatic(row, signals):
        return
    seeds = {x.params.get("seed") for x in reserved if x.recipe_id == "more_like"}
    seeds.add(row.params.get("seed"))
    taken = {item.key for x in reserved for item in x.items}
    watched = {str(k) for k in signals.watched}
    for params in recipe.variants(slot.media_type, signals, today):
        seed = params.get("seed")
        if (seed in seeds or seed not in watched
                or params.get("reason") not in {"watched", "favorite", "rated"}):
            continue
        seeds.add(seed)
        other, reason = build(params)
        if (reason == "ok" and other and other.params.get("seed") == seed and automatic(other, signals)
                and _outcome(other, slot) == "complete"
                and len({i.imdb_id for i in other.items[:slot.size]}) == slot.size
                and all(i.imdb_id and i.stremio_id == i.imdb_id and i.key not in taken
                        for i in other.items[:slot.size])):
            return other, params
        limit -= 1
        if not limit:
            break


def theme_before_repeat(row, slot, signals, reserved, ranked, build):
    """No new queries or identity shortcuts. Keep last good unless a full distinct theme succeeds."""
    from .engine import _generic_theme, _outcome
    from .net import BudgetExhausted
    if not automatic(row, signals):
        return None
    taken = {item.stremio_id for past in reserved for item in past.items}
    names = {past.title.casefold() for past in reserved}
    attempts = 0
    for pos, (recipe, params) in enumerate(ranked):
        if recipe.id not in {"concept", "theme", "genre_blend", "composed"}:
            continue
        if attempts >= 6:
            break
        attempts += 1
        try:
            other, reason = build(recipe, params)
        except BudgetExhausted:
            break
        if (reason != "ok" or _outcome(other, slot) != "complete" or _generic_theme(other.title)
                or other.title.casefold() in names):
            continue
        members = other.items[:slot.size]
        if (len({i.imdb_id for i in members}) == slot.size
                and all(i.imdb_id and i.stremio_id == i.imdb_id and i.imdb_id not in taken for i in members)):
            return other, pos, recipe, params
    return None


def _distinct(keys, pool):
    """Admit at most one new representative of any franchise or series already present."""
    seen, franchises = set(), set()
    for key, incumbent in keys:
        work = pool.items[key]
        stems = {_series_stem(work.item.title)}
        if work.item.original_title:
            stems.add(_series_stem(work.item.original_title))
        if not incumbent and (seen & stems or work.franchise and work.franchise in franchises):
            continue
        seen.update(stems)
        franchises.add(work.franchise)
        yield key


def _better(before, after, evidence, pool, page, *, repeat=None):
    """Require a material improvement at the front without increasing opening repeats."""
    def repeats(keys):
        return sum(pool.items[k].identity.imdb_id in page.displayed for k in keys[:5])

    if repeats(after) > repeats(before) + int(repeat is not None and repeat in after[:3]):
        return False
    gains = [evidence[b].score - evidence[a].score for a, b in zip(before[:5], after[:5])]
    return (any(evidence[k].score >= 40 for k in after[:3])
            and sum(gains) >= 0 and sum(delta * (5-i) for i, delta in enumerate(gains)) >= 20)


def _opening_objection(seed, before, after, evidence, items):
    """Protect specific seed links that broad genre scores can overlook."""
    original, proposed = before[:5], after[:5]
    promoted = set(proposed) - set(original)
    if promoted:
        if not any(evidence[k].strong for k in promoted):
            return "None of the titles entering the first five had a strong connection to the seed."
    else:
        promoted = {k for i, k in enumerate(proposed) if original.index(k) > i}
        if not any(evidence[k].strong for k in promoted):
            return "No strong match would move up within the opening."
    for terms in _STORY_GROUPS:
        if terms.isdisjoint(seed.facts):
            continue
        old = {k for k in original if not terms.isdisjoint(items[k].facts)}
        if not old or old.issubset(proposed):
            continue
        new = {k for k in proposed if not terms.isdisjoint(items[k].facts)}
        # When only one title carries this connection, swapping it for one
        # different example of a related classification is a sideways move.
        if len(new) < len(old) or len(new) == len(old) == 1:
            return "The original opening preserves a more specific connection to the seed."
    return ""


def _supported_expansion(before, expanded, evidence):
    """A better first impression cannot justify a tail padded with unrelated recommendations."""
    def count(keys):
        return sum(evidence[k].strong for k in keys)

    head, tail = expanded[:5], expanded[5:]
    # A format or language on its own cannot support a named connection, even if
    # Standard supplied that title. Keep at least half of the tail well supported.
    if (any(evidence[k].score <= 5 for k in expanded) or count(head) < min(3, len(head))
            or 2 * count(tail) < len(tail) or count(expanded) < count(before)):
        return False
    # Do not push the existing close matches forward and dilute the rest.
    if before[5:]:
        old_tail = sum(evidence[k].score for k in before[5:])
        new_tail = sum(evidence[k].score for k in tail)
        if new_tail * len(before[5:]) < old_tail * len(tail):
            return False
    return True


def _additional(link, key, anchor, seed, pool, edges):
    if not link.strong or not link.proof:
        return False
    # TV's umbrella Sci-Fi & Fantasy includes both space missions and
    # supernatural mysteries. Animated genre pairs also span very different
    # audiences. Require a shared premise or independent support for this seed.
    if {16, 10765}.intersection(seed.item.genre_ids) and not getattr(link, "specific", False):
        return key in edges or pool.neighbors.get(key, {}).get(anchor.key, 0) >= .64
    return True


def _protected_opening(before, valid, evidence, seed, pool, edges):
    """Keep eligible, well-supported leads when widening an automatic seed shelf."""
    leads = []
    for key in before[:3]:
        if key not in valid:
            continue
        work = pool.items[key]
        linked = key in edges or pool.neighbors.get(key, {}).get(seed.item.key, 0) >= .64
        if (evidence[key].strong or linked and evidence[key].score >= 30
                and work.item.vote_average >= 6.5 and work.item.vote_count >= 100):
            leads.append(key)
    if len(before) >= 3 and len(leads) == 2:
        # Keep a coherent opening together when two links are independently
        # proven and the third is an eligible, well-reviewed genre match.
        other = next(k for k in before[:3] if k not in leads)
        item = pool.items[other].item
        if (other in valid and item.vote_average >= 6.5 and item.vote_count >= 100
                and evidence[other].score >= 20 and set(seed.item.genre_ids).intersection(item.genre_ids) - {16, 18}):
            return before[:3]
    return leads


def disconnected(pool, old, stats):
    """A sustained switch to action or thrillers, confirmed by two sources.

    A missing proof, a broad genre alone or an isolated crossover cannot
    disqualify the original seed row. Require the complete verified comparison.
    """
    from .direct_evidence import compare, _topics

    if (stats.get("mode") != "wider" or stats.get("supported") != 0 or stats.get("additional") != 0
            or stats.get("retained_eligible") != len(old.items) or len(old.items) < 5):
        return False
    anchor = _anchor(old, pool.signals)
    seed = pool.items.get(anchor.key) if anchor else None
    if not seed or pool.family or pool.audiences:
        return False

    def action_or_thriller(work):
        return any({"action", "thriller"}.intersection(t.split()) for t in work.facts)

    genres = set(seed.item.genre_ids)
    if (18 not in genres or not seed.facts.intersection({"drama film", "drama television series"})
            or genres & (KIDS | {16, 27, 28, 53, 10759}) or action_or_thriller(seed)):
        return False
    topics = _topics(seed, genres)
    for item in old.items:
        work = pool.items.get(item.key)
        if not work or not action_or_thriller(work) or not {28, 53, 10759}.intersection(work.item.genre_ids):
            return False
        # A real story, an independent provider link or a strong adjacent
        # match protects the entire original collection, including the tail.
        if (item.key in pool.catalog.edges.get(anchor.key, ())
                or pool.neighbors.get(item.key, {}).get(anchor.key, 0.) >= .75
                or compare(seed, work).score >= 40
                or topics.intersection(_topics(work, set(work.item.genre_ids)))
                or seed.devices & work.devices or seed.franchise and seed.franchise == work.franchise
                or any(seed.facts & terms and work.facts & terms for terms in _STORY_GROUPS)):
            return False
    return True


def _verified(item, pool):
    work = pool.items.get(item.key)
    return bool(work and item.stremio_id == item.imdb_id == work.identity.imdb_id
                and item.title == work.item.title and item.year == (work.identity.year or work.item.year))


def family_alternative(pool, slot, opts, today, page, old, *, ideas):
    """Offer a complete ordinary row only for a confirmed audience mismatch.

    Family and Animation are catalog classifications, not age ratings. Require
    positive evidence about the problematic work as well as the viewing context.
    """
    from . import cross_format, family_options

    anchor = _anchor(old, pool.signals)
    seed = pool.items.get(anchor.key) if anchor else None
    if (not pool.family or pool.audiences or not seed or len(pool.anchors) < 3
            or normalized(seed.item.title) != normalized(anchor.title)
            or anchor.year and abs(seed.item.year - anchor.year) > YEAR_TOLERANCE
            or not cross_format._family(seed, source=True)
            or not all(16 in genres and KIDS.intersection(genres) for genres, _ in pool.anchors.values())
            or not all(_verified(item, pool) for item in old.items)):
        return None
    outsiders = [pool.items[i.key] for i in old.items if not KIDS.intersection(pool.items[i.key].item.genre_ids)]
    # A single crossover cannot overturn a strong direct recommendation.
    # With a verified majority mismatch a regular audience-aligned shelf
    # may replace the automatic seed. Its heading must no longer name it.
    mismatch = (ideas and 2 * len(outsiders) > len(old.items)
                and family_options.needs_alternative(pool, slot, opts, old))
    if not mismatch and not any(cross_format._explicit(work) for work in outsiders):
        return None
    choices = []
    pool.choose(slot, opts, today, page, old, {}, collect=choices, ideas=ideas)
    candidates = []
    for score, proposal, items in choices:
        genres = {int(t[6:]) for t in proposal.tags if t.startswith("genre:")}
        topic = genres - KIDS - {16, 18}
        if (not topic or not genres.intersection(KIDS | {16}) or not topic.issubset(seed.item.genre_ids)
                or sum(topic <= g for g, _ in pool.anchors.values()) < 2
                or len(items) != slot.size
                or not all(cross_format._family(pool.items[i.key], source=True) for i in items)):
            continue
        candidates.append((bool(genres & KIDS), score, proposal, items))
    if candidates:
        return min(candidates, key=lambda c: (not c[0], -c[1], c[2].title))[2:]
    if mismatch:
        animated = [entry for entry in choices if all(cross_format._family(pool.items[i.key], source=True)
                                                     for i in entry[2])]
        return family_options.best(pool, animated, page, slot.size)
    return None


def _blend_opening(seed, blend, before, eligible, current, evidence, pool, page, slot, edges, opts):
    """Preserve real story links while correcting an opening that lost the seed's tone."""
    from .direct_evidence import compare, corroborated, story_links

    def fits(k):
        work = pool.items[k]
        genres = set(work.item.genre_ids)
        return (blend <= genres and (35 in blend or 35 not in genres
                and "comedy" not in getattr(work, "tones", ())))

    def quality(k):
        item = pool.items[k].item
        return (item.vote_average - 6.) * item.vote_count / (item.vote_count + 150)

    opening = before[:5]
    lead = before[:3]
    links = {k: story_links(seed, pool.items[k]) for k in before}
    eligible = eligible - pool.signals.watched
    # An opening already offering the right experience is a hard constraint.
    # Its tail can change only for concrete story gains. Do not re-rank it.
    matched = len(lead) == 3 and all(fits(k) for k in lead)
    if matched:
        if not set(lead).issubset(eligible) or len(before) != slot.size or not any(links[k] for k in lead):
            return
    else:
        def opposite(k):
            work = pool.items[k]
            comedy = 35 in work.item.genre_ids or "comedy" in getattr(work, "tones", ())
            return comedy != (35 in blend)

        if sum(map(opposite, lead)) < 2:
            return

    def precise(k):
        # Generic topic overlap alone cannot justify a repeat. Prefer a
        # confirmed story in the same genre combination or a synopsis match.
        work = pool.items[k]
        return bool(links[k] and corroborated(blend, work) and (
            set(work.item.genre_ids) == set(seed.item.genre_ids) or links[k] & (work.direct | work.cues)))

    candidates = []
    prior = []
    for k in eligible:
        work = pool.items[k]
        if not fits(k):
            continue
        if k not in current and (work.item.original_language != seed.item.original_language
                                 or work.item.vote_average < 6 or work.item.vote_count < 100):
            continue
        link = compare(seed, work, edge=k in edges, comic=True)
        if not link.strong or not link.proof:
            continue
        evidence[k] = link
        links[k] = story_links(seed, work)
        if k not in current and work.identity.imdb_id in page.displayed:
            imdb = work.identity.imdb_id
            if (not matched and opts.get("repetition") and opts.get("duplicates") != "strict"
                    and page.displayed[imdb] == 1 and imdb not in page.recent
                    and precise(k) and quality(k) >= .85):
                prior.append(k)
            continue
        candidates.append(k)

    def order(k):
        work = pool.items[k]
        return (not precise(k), not links[k], not evidence[k].specific, k not in current,
                not corroborated(blend, work), -quality(k), -evidence[k].score,
                -pool.affinity[k], k)

    # Keep strong original leads and one witness for each of the eligible
    # opening's story connections. A genre mismatch can remain only when the
    # same title contributes an otherwise unrepresented story.
    ranked = sorted(candidates, key=order)
    if matched:
        # Preserve existing stories, all three leads and their order. A single
        # tag or a different permutation is not a material improvement.
        if not set(before).issubset(eligible):
            return
        challengers = [k for k in ranked if k not in current and links[k] and corroborated(blend, pool.items[k])]
        distinct = list(_distinct([(k, True) for k in before] + [(k, False) for k in challengers], pool))
        additions = media_mix.arrange(distinct[len(before):], lambda k: media_mix.of_candidate(pool.items[k].item),
                                      slot.media_balance, slot.size)
        # A strong final shelf already delivers its premise. Retain at least
        # two thirds, so one seed cannot exhaust every adjacent story.
        additions = additions[:slot.size // 3]
        replacement = list(before)
        for index in range(3, len(before)):
            k = before[index]
            if not additions or links[k] or evidence[k].specific:
                continue
            if quality(additions[0]) + .65 >= quality(k):
                replacement[index] = additions.pop(0)
        if (len(set(replacement) - current.keys()) >= 2
                and _supported_expansion(before, replacement, evidence)
                and all(evidence[k].proof for k in replacement)):
            return replacement
        return

    # Only bring back a single previously displayed work to the opening
    # after the requested cooldown, never to turn a short shelf into a full one.
    repeat = None
    if (prior and not any(precise(k) for k in ranked)
            and len(list(_distinct(((k, False) for k in ranked), pool))) >= slot.size):
        repeat = min(prior, key=order)
        ranked.insert(0, repeat)
    protected = [k for k in opening if k in eligible and evidence[k].strong]
    covered = set().union(*(links[k] for k in protected))
    for k in opening:
        if k not in eligible:
            continue
        for topic in sorted(links[k] - covered):
            if topic not in covered:
                representative = next((p for p in ranked if topic in links[p]), k)
                protected.append(representative)
                covered.update(links[representative])
    if len(protected) > 5 or len(protected) > slot.size:
        return
    retained = set(protected)
    ranked = [*sorted(retained, key=order), *(k for k in ranked if k not in retained)]
    unique = list(_distinct(((k, k in current) for k in ranked), pool))
    chosen = unique[:slot.size]
    if (len(chosen) != slot.size or not retained.issubset(chosen)
            or not set(chosen) - current.keys() or not all(evidence[k].proof for k in chosen)):
        return
    protected = sorted(retained, key=lambda k: (not fits(k), order(k)))
    # A retained adjacent story can follow the first two stronger matches.
    front = sorted(chosen, key=lambda k: (not fits(k), order(k)))[:min(2, 5-len(protected))]
    full = list(dict.fromkeys(front + protected + chosen))
    proposed = media_mix.arrange(full, lambda k: media_mix.of_candidate(pool.items[k].item),
                                 slot.media_balance, slot.size)
    if (not retained.issubset(proposed[:5]) or not fits(proposed[0])
            or repeat and (repeat not in proposed[:3] or len(proposed) < 5
                           or sum(pool.items[k].identity.imdb_id in page.displayed for k in proposed) > 1)
            or sum(fits(k) for k in proposed) * 3 < 2 * len(proposed)
            or sum(fits(k) for k in proposed[:5]) < sum(map(fits, opening)) + 2
            or not _supported_expansion(before, proposed, evidence)
            or not _better(before, proposed, evidence, pool, page, repeat=repeat)):
        return
    # A genre combination alone is insufficient to displace an entire plot.
    # The new opening needs a narrower connection or an independent link
    # to the actual seed from recommendations or the verified local library.
    def linked(k):
        return (evidence[k].specific or k in edges
                or pool.neighbors.get(k, {}).get(seed.item.key, 0.) >= .64)

    if (not any(fits(k) and linked(k) and corroborated(blend, pool.items[k]) for k in proposed[:3])
            or any(links[k] for k in opening) and not any(links[k] and fits(k) for k in proposed[:3])):
        return
    # Genre and tone cannot replace a specific device carried by multiple
    # original leads. Keep that story present in the new opening too.
    for device in seed.devices:
        if sum(device in links[k] for k in lead) >= 2 and not any(device in links[k] for k in proposed[:3]):
            return
    return proposed


def choose(pool, slot, opts, today, page, old, report, *, consider_page=False, reserve_blend=False):
    ranked = _standard(pool, slot, opts, today, page, old, report, consider_page=consider_page,
                       reserve_blend=reserve_blend)
    if reserve_blend and consider_page and _mode.get() == "wider":
        from . import film176
        ranked = film176.select(pool, slot, opts, today, page, ranked, report, original=old)
    return ranked


def _standard(pool, slot, opts, today, page, old, report, *, consider_page, reserve_blend):
    ranked = _choose(pool, slot, opts, today, page, old, report, consider_page=consider_page)
    if not reserve_blend or not consider_page or _mode.get() != "wider":
        return ranked
    # The baseline here is the ordinary final direct decision, including its
    # own ranking, widening, collision and opening protections.
    proposal = {}
    revised = _choose(pool, slot, opts, today, page, ranked, proposal, consider_page=True, reserve_blend=True)
    if revised is ranked:
        return ranked
    if not {i.key for i in revised.items} - {i.key for i in old.items}:
        return ranked
    report.update(proposal)
    return revised


def _choose(pool, slot, opts, today, page, old, report, *, consider_page=False, reserve_blend=False):
    """Retain the exact recipe and seed. Only wider retrieval may change membership."""
    from .direct_evidence import compare, comic_blend

    anchor = _anchor(old, pool.signals)
    seed = pool.items.get(anchor.key) if anchor else None
    current = {i.key: i for i in old.items}
    mode = _mode.get()
    stats = dict(mode=mode, seed=old.params.get("seed"), current=len(old.items), supported=0,
                 additional=0, added=0, action="kept")
    report.update(direct=stats, decision="protected", reason="Kept the original direct recommendation.")
    # A crossover cannot establish a second viewing context. A wider shelf
    # also ties up titles that a family row may need on its next rotation.
    # Keep the original order to avoid promoting a different audience.
    if pool.family or pool.audiences or seed and KIDS.intersection(seed.item.genre_ids):
        stats["family_context"] = True
        report["reason"] = "Kept the original selection for this family viewing history."
        return old
    if (mode == "keep" or not seed or normalized(seed.item.title) != normalized(anchor.title)
            or anchor.year and abs(seed.item.year - anchor.year) > YEAR_TOLERANCE
            or len(current) != len(old.items) or not current or len(current) > slot.size):
        return old
    if reserve_blend and (mode != "wider" or not consider_page or opts.get("fixed_interests")
                          or not (blend := comic_blend(seed))):
        return old
    plan = MoreLike().build(old.params, RecipeContext(pool.kind, today, opts.get("region", ""), pool.signals,
                                                     lambda _: None))
    if not plan or plan.title != old.title or anchor.key not in plan.exclude:
        return old
    # Intersect the actual MoreLike recipe (votes, animation and excluded seed included)
    # with the same slot, profile, page, reservation and rotation checks as other P16 shelves.
    scoped = replace(slot, filters=(slot.filters or Filters()) & plan.filters.excluding(plan.exclude))
    eligible = set(pool.eligible(scoped, today, page, opts))
    available = eligible if mode == "wider" else eligible & current.keys()
    report.update(retrieved=len(pool.items) if mode == "wider" else len(current), eligible=len(available))
    if not all(_verified(item, pool) for item in current.values()):
        report["reason"] = "Some original titles could not be verified for this comparison."
        return old
    edges = pool.catalog.edges.get(anchor.key, ())
    evidence = {k: compare(seed, pool.items[k], edge=k in edges) for k in current}
    stats["supported"] = sum(e.strong for e in evidence.values())
    before = list(current)
    if reserve_blend:
        chosen = _blend_opening(seed, blend, before, eligible, current, evidence, pool, page, slot, edges, opts)
        if not chosen:
            return old
        stats.update(reserved_blend=sorted(blend), additional=len(evidence) - len(current),
                     returning=sum(pool.items[k].identity.imdb_id in page.displayed for k in chosen))
        return _assemble(old, slot, anchor, pool, current, chosen, evidence, report)
    collision = consider_page and any(
        (pool.kind.value, alias) in page.visible
        for k, i in current.items() for alias in (i.stremio_id, f"tmdb:{k.tmdb_id}"))
    if not collision and len(before) == slot.size and all(evidence[k].strong for k in before[:5]):
        report["reason"] = "The original opening already has strong links to the seed."
        return old

    def order(keys):
        ranked = sorted(keys, key=lambda k: -evidence[k].score)
        return media_mix.arrange(ranked, lambda k: media_mix.of_candidate(pool.items[k].item),
                                 slot.media_balance, slot.size)

    # A conflict with another shelf blocks a permutation. The wider arm can still
    # remove every conflict if the remaining eligible titles fill the entire row.
    valid = [k for k in before if k in eligible]
    stats["retained_eligible"] = len(valid)
    keep = _protected_opening(before, valid, evidence, seed, pool, edges) if consider_page else []
    if consider_page:
        stats.update(visible_collision=collision, protected_leads=len(keep))
    chosen = order(before) if len(valid) == len(before) else None
    objection = ""
    if mode == "wider":
        extras = []
        for k in available - current.keys():
            work = pool.items[k]
            if (work.item.original_language != seed.item.original_language
                    or media_mix.candidate_is_anime(work.item) != media_mix.candidate_is_anime(seed.item)
                    or k in pool.signals.watched or work.identity.imdb_id in page.displayed):
                continue
            link = compare(seed, work, edge=k in edges)
            if _additional(link, k, anchor, seed, pool, edges):
                evidence[k] = link
                extras.append(k)
        extras.sort(key=lambda k: (-evidence[k].score, -pool.affinity[k], -pool.items[k].item.vote_average, k))
        unique = list(_distinct([(k, True) for k in valid] + [(k, False) for k in extras], pool))
        stats["additional"] = len(unique) - len(valid)
        if len(unique) >= slot.size:
            ranked = order(unique)
            # Prefer a full, supported extension with the existing lead intact.
            # A collision makes the original order infeasible. In that case
            # require every usual proof and no increase in opening repeats.
            for count in range(len(keep), -1, -1):
                prefix = keep[:count]
                expanded = (prefix + [k for k in ranked if k not in prefix])[:slot.size]
                stats["expansion_supported"] = _supported_expansion(before, expanded, evidence)
                if not stats["expansion_supported"] or not set(expanded) - current.keys():
                    continue
                if collision:
                    def repeats(keys):
                        return sum(pool.items[k].identity.imdb_id in page.displayed for k in keys[:5])

                    if repeats(expanded) > repeats(before):
                        continue
                    chosen = expanded
                    break
                if not _better(before, expanded, evidence, pool, page):
                    continue
                objection = _opening_objection(seed, before, expanded, evidence, pool.items)
                stats["expansion_preserves_opening"] = not objection
                if not objection:
                    chosen = expanded
                    break
    if (not chosen or not all(evidence[k].proof for k in chosen)
            or not collision and not _better(before, chosen, evidence, pool, page)):
        report["reason"] = objection or "No stronger opening passed the shelf checks."
        return old
    added = len(set(chosen) - current.keys())
    if not added and (reason := _opening_objection(seed, before, chosen, evidence, pool.items)):
        report["reason"] = reason
        return old
    return _assemble(old, slot, anchor, pool, current, chosen, evidence, report)


def _assemble(old, slot, anchor, pool, current, chosen, evidence, report, *, original=None):
    stats = report["direct"]
    # The renderer checks membership against the card before *any* widening.
    # Keep each prior proof bound to its work through a subsequent selection.
    basis = current.keys() if original is None else {i.key for i in original.items}
    prior = old.provenance.get("dynamic_shelf", {}) if original is not None else {}
    prior_proofs = dict(zip(current, prior["proofs"], strict=True)) if prior.get("direct") else {}
    added = len(set(chosen) - basis)
    action = "widened" if added else "reranked"
    why = ("Found more matches for this seed in the verified local catalog." if added else
           "Moved closer matches to the front and kept every original title.")
    items, proofs = [], []
    for rank, k in enumerate(chosen, 1):
        work, link = pool.items[k], evidence[k]
        if k in current:
            item = replace(current[k], rank=rank)
        else:
            imdb = work.identity.imdb_id
            item = RowItem(k, imdb, imdb, work.item.title, work.identity.year or work.item.year, rank,
                           link.score / 100, {"direct": link.score / 100}, ("metadata",), work.item.poster_path)
        items.append(item)
        proofs.append(prior_proofs.get(k, f"Shared with {anchor.title} · {link.proof}"))
    stats.update(added=added, action=action, selected_supported=sum(evidence[k].strong for k in chosen))
    report.update(decision="created" if added else "reranked", reason=why)
    proof = {"premise": old.title, "requires": [], "proofs": proofs, "direct": action}
    provenance = {"dynamic_shelf": proof, "fill": {"target": slot.size, "found": len(items)},
                  "theme": {"mode": "auto", "source": "dynamic_shelf", "reason": why}}
    return replace(old, items=tuple(items), provenance=provenance)
