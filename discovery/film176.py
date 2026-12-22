"""Offline ordering of an accepted ten-film row in the synthetic editor.

The candidate set is exactly the accepted row. A publication role or number
can raise the bar for a recommendation, never prove a viewing prerequisite.
"""
from dataclasses import replace
import re

from . import alternatives, direct_evidence as direct, direct_shelves as shelves, media_mix, replacements
from .coherence import KIDS
from .filters import Filters
from .model import IdentityStatus, IMDB_ID, MediaType, RowStatus
from .recipes import MoreLike, RecipeContext
from .semantic.franchise import anthology as _anthology, exempt


def anthology(label):
    return _anthology(label) or bool(re.search(r"^studios? (?:[\w-]+ ){1,3}feature films$", label, re.I))


_BROAD = re.compile(r"\b(?:universe|multiverse|anthology|filmography|studios?)\b", re.I)
_NUMBERED_SECTION = re.compile(
    r"\b(?:chapter|part|episode|book|volume|vol|pt|ep)\.?\s*(?:[:#-]\s*)?"
    r"(?:\d+|[ivx]+|one|two|three|four|five|six|seven|eight|nine|ten)\b", re.I)
_START = {"first", "reboot"}
_BLOCKERS = {"later", "sequel", "spin-off", "prequel", "continuation", "continued",
             "prequel film", "sequel film", "spin-off film"}
_SPECIALS = {"television special", "television episode", "tv special", "compilation film",
             "special episode", "television film", "original video animation"}


def _verified(pool, key):
    work = pool.items.get(key)
    return bool(work and work.item.key == key == work.identity.key
                and work.identity.status is IdentityStatus.VERIFIED
                and work.identity == pool.catalog.verified.get(key)
                and IMDB_ID.fullmatch(work.identity.imdb_id or "")
                and (not work.identity.title or work.identity.title == work.item.title)
                and (not work.identity.year or abs(work.identity.year - work.item.year) <= shelves.YEAR_TOLERANCE))


def _roles(work):
    return {work.entry}.union(*(s.roles for s in work.evidence))


def _series_roots(work):
    """As in page variety, shared universes cannot establish a series by ID."""
    roots = set()
    for title in (work.item.title, work.item.original_title):
        if not title:
            continue
        stem = shelves._series_stem(title.partition(":")[0])
        if len(stem) >= 6:
            roots.add(("title", stem))
        roots.update(("title", s) for s in replacements.series_stems(title))
        if work.franchise and not anthology(work.series_label) and not _BROAD.search(work.series_label):
            first = re.search(r"^(?:(?:the|an?)\s+)?(\w{5,})\b", title, re.I)
            if first:
                roots.add((work.franchise, first[1].casefold()))
    return roots


def _same_series(a, b):
    if not _series_roots(a) & _series_roots(b):
        return False
    # A direct chapter link can corroborate an otherwise unbound root. A
    # bare catalog ID needs both a title connection and a non-umbrella label.
    return bool(_later(a) or _later(b) or (
        (a.franchise or "").startswith("wd:") and a.franchise == b.franchise
        and not any(anthology(w.series_label) or _BROAD.search(w.series_label) for w in (a, b))))


def _families(work):
    groups = {("catalog", work.franchise)} if work.franchise else set()
    for title in (work.item.title, work.item.original_title):
        if title:
            groups.add(("stem", shelves._series_stem(title)))
            groups.update(("stem", s) for s in replacements.series_stems(title))
    return groups


def _continuation(work):
    """Conflicting sources veto an entrant even if its resolved role is blank."""
    if _roles(work) & _BLOCKERS or work.facts & (_BLOCKERS | _SPECIALS) or 10770 in work.item.genre_ids:
        return True
    return any(pattern.search(t) for t in (work.item.title, work.item.original_title) if t
               for pattern in (replacements._NUMBERED, alternatives._INSTALLMENT, _NUMBERED_SECTION, _CHAPTER))


_CHAPTER = re.compile(r"\b(?:part|chapter|episode|movie|vol\.?|volume)\s+#?"
                      r"(?:[2-9]|[1-9]\d|ii|iii|iv|vi{0,3}|ix|x)\b", re.I)


def _later(work):
    """A bare number, subtitle, spin-off or prequel is insufficient to initiate a change."""
    if _roles(work) & _START:
        return False
    if work.entry:
        return work.entry in {"sequel", "later"}
    return any(_CHAPTER.search(t) for t in (work.item.title, work.item.original_title) if t)


def _quality(work):
    item = work.item
    return (item.vote_average - 6.) * item.vote_count / (item.vote_count + 150)


def _compatible(seed, work):
    left, right = set(seed.item.genre_ids), set(work.item.genre_ids)
    return (seed.item.original_language == work.item.original_language
            and media_mix.candidate_is_anime(seed.item) == media_mix.candidate_is_anime(work.item)
            and not (left ^ right) & {16, 27, 35, 99, 10749, 10751}
            and ("comedy" not in work.tones or 35 in left or "comedy" in seed.tones)
            and ("horror" not in work.tones or 27 in left or "horror" in seed.tones)
            and bool(seed.facts & direct._ADULT) == bool(work.facts & direct._ADULT)
            and bool(seed.facts & direct._CHILD) == bool(work.facts & direct._CHILD))


def select(pool, slot, opts, today, page, old, report, *, original):
    # P17.6 is calibrated only for complete ten-film openings.
    if (pool.kind is not MediaType.MOVIE or slot.size != 10 or len(old.items) != slot.size
            or old.recipe_id != "more_like" or old.params.get("reason") != "watched"):
        return old
    stats = report["direct"]["retrieval176"] = {"status": "protected", "mode": "order"}
    if (not pool.use_tracker or pool.family or pool.audiences or old.status is RowStatus.LAST_GOOD
            or opts.get("duplicates") == "allow" or slot.duplicates == "allow"
            or slot.mode != "auto" or slot.fixed_theme or slot.instruction or slot.source_params
            or slot.theme_pool or slot.constraints or opts.get("fixed_interests") or pool.signals.avoid_keywords
            or exempt(old.recipe_id, old.params) or not shelves.automatic(original, pool.signals)):
        return old
    stats["status"] = "unverified"
    anchor = shelves._anchor(old, pool.signals)
    seed = pool.items.get(anchor.key)
    current = {i.key: i for i in old.items}
    if (not seed or not _verified(pool, anchor.key) or len(current) != slot.size or KIDS.intersection(seed.item.genre_ids)
            or not all(_verified(pool, i.key) and shelves._verified(i, pool) for i in old.items)
            or shelves.normalized(seed.item.title) != shelves.normalized(anchor.title)
            or anchor.year and abs(seed.item.year - anchor.year) > shelves.YEAR_TOLERANCE):
        return old
    plan = MoreLike().build(old.params, RecipeContext(pool.kind, today, opts.get("region", ""), pool.signals,
                                                     lambda _: None))
    if not plan or plan.title != old.title or anchor.key not in plan.exclude:
        return old
    scoped = replace(slot, filters=(slot.filters or Filters()) & plan.filters.excluding(plan.exclude))
    eligible = set(pool.eligible(scoped, today, page, opts)) - pool.signals.watched
    stats.update(status="ineligible", eligible=len(eligible))
    if not eligible.issuperset(current):
        return old
    works = pool.items
    edges = pool.catalog.edges.get(anchor.key, ())
    before = list(current)
    comic = bool(report["direct"].get("reserved_blend"))
    links = {k: direct.compare(seed, works[k], edge=k in edges, comic=comic) for k in before}
    if not all(link.proof for link in links.values()):
        stats["status"] = "missing_proof"
        return old
    families = {k: _families(works[k]) for k in before}
    home = _families(seed)

    moves = []
    stats.update(status="kept", outside=0, moves=moves)
    chosen = _select(pool, slot, page, seed, home, before, families, links, moves)
    if chosen == before:
        return old
    if len(chosen) != len(before) or set(chosen) != current.keys():
        stats.update(reason="membership_changed", rejected_moves=moves, moves=[])
        return old
    if chosen == [i.key for i in original.items]:
        # Reversing a native reorder would send the renderer a no-op as a
        # rerank. Retain the validated native result and its action instead.
        stats.update(reason="would_restore_original", rejected_moves=moves, moves=[])
        return old
    stats.update(status="changed", native_action=report["direct"]["action"],
                 native_added=report["direct"]["added"])
    return shelves._assemble(old, slot, anchor, pool, current, chosen, links, report, original=original)


def _select(pool, slot, page, seed, home, before, families, links, moves):
    works = pool.items
    plots = {k: direct.story_links(seed, works[k]) for k in links}
    genres = set(seed.item.genre_ids)
    shared = {k: genres.intersection(works[k].item.genre_ids) - {16, 18} for k in links}
    devices = {k: seed.devices & works[k].devices for k in links}
    distance = {k: abs(seed.item.year - works[k].item.year) for k in links}
    blend = direct.comic_blend(seed)
    familiar = home.copy()
    for k in pool.anchors.keys() & pool.signals.watched:
        if k in works:
            familiar.update(_families(works[k]))

    def tone(k):
        if blend:
            return blend.issubset(works[k].item.genre_ids) and direct.corroborated(blend, works[k])
        return bool(seed.tones & works[k].tones)

    def supported(k):
        work = works[k]
        if (not _compatible(seed, work) or families[k] & home or _continuation(work)
                or work.identity.imdb_id in page.displayed or _quality(work) < .4
                or blend and not tone(k)):
            return False
        # Existing titles can move up without a named device. Require the
        # exact genre mix for a lead. A second animated film may share one
        # narrative genre alongside the format, with Drama as its only
        # additional genre. Never introduce a new work on this basis.
        if not links[k].strong:
            same = genres == set(work.item.genre_ids) and len(shared[k]) >= 2 and links[k].score > 34
            adjacent = (16 in genres and shared[k] and _quality(work) >= 1.
                        and not set(work.item.genre_ids) - genres - {18} and links[k].score >= 25)
            return bool(k in before and (same or adjacent))
        return bool(plots[k] and shared[k] or len(shared[k]) >= 2 and tone(k))

    def order(k):
        work = works[k]
        # Count a named story device once, even when several library labels
        # describe it. Prefer a close period when the other evidence ties.
        return (not plots[k], not tone(k), not devices[k], -len(shared[k]),
                max(0, distance[k] - 10) / 2 - links[k].score - 6 * _quality(work),
                k not in before, -pool.affinity[k], k)

    candidates = sorted(filter(supported, before), key=order)
    chosen = before.copy()
    moved = set()

    def preserves(proposal):
        for n in (3, 5, len(before)):
            a, b = chosen[:n], proposal[:n]
            if (sum(links[k].strong for k in a) > sum(links[k].strong for k in b)
                    or set().union(*(plots[k] for k in a)) - set().union(*(plots[k] for k in b))):
                return False
        return True

    for i in range(len(chosen)):
        left = chosen[i]
        if len(moves) >= 3:
            break
        if left in moved or _roles(works[left]) & _START:
            continue
        group = families[left]
        repeated = any(_same_series(works[left], works[k]) and (
            _later(works[left]) or works[left].item.year >= works[k].item.year and not _later(works[k]))
            for k in chosen[:i])
        unfamiliar = _later(works[left]) and not group & familiar
        if not (repeated or unfamiliar):
            continue
        choices = candidates
        if unfamiliar and not repeated:
            choices = sorted(candidates, key=lambda k: not (
                works[k].entry in _START and _same_series(works[left], works[k])))
        for k in choices:
            j = chosen.index(k)
            # Swap only when it improves the lead or crosses a visible cut.
            if not any(i < cut <= j for cut in (1, 3, 5)):
                continue
            if (slot.media_balance != "personalized" and media_mix.of_candidate(works[k].item)
                    != media_mix.of_candidate(works[left].item)):
                continue
            if any(families[k] & families[p] for p in chosen if p not in {left, k}):
                continue
            entry = bool(unfamiliar and works[k].entry in _START and _same_series(works[left], works[k]))
            if not links[k].strong and i < 2 and genres != set(works[k].item.genre_ids):
                continue
            # A sequel can be a good introduction in its own right. For a
            # well-supported one, prefer the actual first film or keep it.
            if unfamiliar and not repeated and links[left].strong and plots[left] and not entry:
                continue
            if plots[left] and not plots[left] & plots[k]:
                continue
            if not (entry or repeated) and devices[left] and not devices[left] & devices[k]:
                continue
            if not (entry or repeated) and len(shared[k]) < len(shared[left]):
                continue
            # Avoid jumping to a different generation for a generic match.
            # A verified earlier entry or a precise improvement in both story
            # and genre can still justify the move.
            if (not entry and distance[k] > max(12, distance[left] + 8)
                    and not (plots[k] and shared[k] > shared[left] and tone(k) and not tone(left))):
                continue
            if links[left].strong and links[k].score < links[left].score - 8:
                continue
            if (_quality(works[k]) < _quality(works[left]) - .55
                    or tone(left) and not tone(k)):
                continue
            proposal = chosen.copy()
            proposal[i], proposal[j] = k, left
            if not preserves(proposal):
                continue
            moves.append(dict(at=i+1, removed=str(left), selected=str(k),
                              reason="duplicate" if repeated else "continuation",
                              existing=True, from_rank=j+1, proof=links[k].proof, shared_genres=sorted(shared[k]),
                              common_plot=sorted(plots[left] & plots[k]), year_gap=distance[k],
                              tone=tone(k), entry=works[k].entry))
            moved.add(left)
            chosen = proposal
            break
    return chosen
