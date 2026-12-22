"""Compare complete, feasible sets of already verified rows for Standard Discovery."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
import heapq
import logging
import math
import re

from .dynamic_shelves import Page, Pool, _page_idea, normalized, subjects_of
from .filters import Filters
from .model import RowResult
from .shelf_evidence import defend
from .shelf_names import idea, original_heading
from .story_themes import EDITORIAL_RELATIONS as RELATED
from .vocab import genre_names


# The dashboard controls which previews and rotations may use this editor.
ENABLED = True
IDEAS = True
REPLACE_DISCONNECTED_DIRECT = True
REPLACE_MIXED_FAMILY_DIRECT = True
RECOVER_UNAVAILABLE = True


@dataclass
class Ballot:
    old: RowResult
    pool: Pool
    slot: object
    opts: dict
    page: Page
    choices: list
    today: date


@dataclass(frozen=True)
class Shelf:
    medium: str
    ids: frozenset
    heading: str
    reserved: frozenset
    topics: frozenset
    angles: frozenset
    coverage: frozenset
    editorial: bool = False


@dataclass
class Option:
    shelf: Shelf
    result: RowResult
    value: float
    control: bool
    dominant: frozenset = frozenset()


# Series have no standalone provider genre for thrillers or horror. Use
# bounded classification terms, never a guess from a nearby genre (e.g.
# a detective story is not necessarily a thriller).
_HEADING_GENRES = {
    53: re.compile(r"\b(?:thrillers?|suspense)\b", re.I),
    27: re.compile(r"\bhorror\b", re.I),
    35: re.compile(r"\b(?:comedies|comedy|sitcoms?)\b", re.I),
    9648: re.compile(r"\b(?:mysteries|mystery)\b", re.I),
    80: re.compile(r"\bcrime\b", re.I),
    37: re.compile(r"\bwesterns\b", re.I),
    878: re.compile(r"\b(?:science fiction|sci-fi)\b(?! & fantasy)", re.I),
}
_CONTEXT = {16, 18, 10751, 10762}


def _shelf(medium, title, tags, entries):
    """Use the members to recognize a recurring theme even under different headings."""
    title = original_heading(title)
    ids, genres, stories, languages = set(), Counter(), Counter(), Counter()
    exposure = Counter()
    for external, name, work in entries:
        if external:
            ids.add(("id", external))
        if name:
            ids.add(("name", normalized(name)))
        if work:
            ids.add(("id", work.identity.imdb_id))
            ids.add((medium, work.item.key.tmdb_id))
            genres.update(work.item.genre_ids)
            stories.update(work.subjects.keys())
            languages[work.item.original_language] += 1
            shared = set(work.item.genre_ids)
            if "thriller" in work.tones:
                shared.add(53)
            if "horror" in work.tones:
                shared.add(27)
            exposure.update(shared)
    # A medium, an audience and the broad Drama tag do not by themselves
    # describe what a shelf is about. A repeated topic inside them does.
    topics = {g for g, count in genres.items() if g not in _CONTEXT
              and count >= 2 and count * 2 > len(entries)}
    angles = {s for s, count in stories.items() if count >= 2 and count * 2 > len(entries)}
    angles.update(t for t in tags if t.startswith("focus:"))
    # Do not hide a second version of a broad single-language collection
    # behind a different heading. Preserve distinct subjects within it.
    if not angles and genres[18] == len(entries):
        angles.update("language:" + code for code, count in languages.items()
                      if code and code != "en" and count >= 3 and count == len(entries))
    # Keep the common parent visible to the whole-page comparison even
    # when an intersection earns a second slot on its own merits.
    coverage = {g for g, count in exposure.items() if g not in _CONTEXT
                and count >= 3 and count * 2 > len(entries)}
    reserved = subjects_of(title, tags)
    if "seed" in tags or title.casefold().startswith(("because you ", "more like ")):
        reserved.add("seed")
    elif entries:
        # A heading can repeat even when the held shelf lacks cached
        # metadata. Never derive this signal from the title of a seed.
        coverage.update(g for g, pattern in _HEADING_GENRES.items() if pattern.search(title))
    return Shelf(medium, frozenset(ids), _page_idea(title), frozenset(reserved),
                 frozenset(topics), frozenset(angles), frozenset(coverage), title in RELATED)


def _cost(left, right):
    if (left.ids & right.ids or left.heading and left.heading == right.heading
            or left.reserved & right.reserved):
        return math.inf
    if left.angles & right.angles:
        return .72
    common = left.topics & right.topics
    if not common:
        return 0.
    # A pair of genuinely different intersections can share their parent
    # genre. A third or fourth bare variation pays every pairwise cost.
    both_narrow = ((left.topics - common or left.angles)
                   and (right.topics - common or right.angles))
    cost = .105 if both_narrow else .345
    if len(common) >= 2:
        cost += .19
    return cost if left.medium == right.medium else cost * .65


def _mean(values):
    return sum(values) / len(values) if values else 0.


def _subject(tags):
    # The crossover collection demonstrates several different combinations.
    # Its shared reservation is useful, but it doesn't prove a single story.
    return any(t.startswith(("subject:", "focus:")) and t != "focus:genre crossovers"
               for t in tags)


def _recent(page, title, tags=()):
    """Apply the same subject window as Pool.choose to an incumbent's heading."""
    return (idea(title) in page.recent_names or
            bool((subjects_of(title, tags) - {"subject:romance"}) & page.recent_subjects))


def _parents(result, works, tags, dominant):
    """A genre shared by the history and an entire intersection is context.

    Count the narrower topic for variety. Keep counting bare variations of
    the genre, even when they have a different decade, length or market.
    """
    if not dominant or not works or not all(works):
        return frozenset()
    common = set.intersection(*(set(w.item.genre_ids) for w in works))
    if _subject(tags) or all(result.title in w.subjects for w in works):
        return dominant & common
    blend = (sum(t.startswith("genre:") for t in tags) >= 2 or result.recipe_id == "genre_blend"
             or len(result.params.get("genres_all") or ()) >= 2)
    return dominant & common if blend and len(common) >= 2 else frozenset()


def _value(ballot, result, works, title, tags, proposal, control, dominant, parents, unanimous):
    """Score the incumbent and alternative on the same works, anchors and clock."""
    pool, page = ballot.pool, ballot.page
    values, matched = [], []
    for item, work in zip(result.items, works):
        if not work:
            # Unknown inventory is not negative evidence about the incumbent.
            values.append(.56)
            matched.append(.5)
            continue
        c = work.item
        quality = (c.vote_average - 6.3) * c.vote_count / (c.vote_count + 90)
        taste = max((pool.genres[g] for g in c.genre_ids if g != 18), default=0)
        subject = max((pool.subject_count[s] for s in work.subjects), default=0)
        values.append(.62 * pool.affinity[item.key] + .11 * quality + .13 * min(1., taste)
                      + .09 * min(1., subject / 2))
        matched.append(len(dominant.intersection(c.genre_ids)) / len(dominant) if dominant else 0.)
    # The opening matters, but low-quality tails are visible too.
    value = .40 * _mean(values[:5]) + .38 * _mean(values) + .22 * min(values)
    story = "story" in tags and _subject(tags)
    language = getattr(pool, "viewing_language", None)
    filters = getattr(ballot.slot, "filters", None)
    if language and not (filters and (filters.languages or filters.countries)):
        share = _mean([w.item.original_language == language if w else .5 for w in works])
        # Reward breadth too. Two shelves with several relevant titles
        # each are preferable to one perfect match and one with none.
        value += .72 * share + .42 * min(1., 3 * share)
    if dominant:
        fit = .45 * _mean(matched[:5]) + .55 * _mean(matched)
        # A genre present in every positive anchor in this format carries
        # more information than a co-genre on two of those same watches.
        # Reward actual members across the row, regardless of the label.
        if unanimous:
            hits = [bool(unanimous.intersection(w.item.genre_ids)) if w else .5 for w in works]
            value += .38 * (.4 * _mean(hits[:5]) + .6 * _mean(hits))
        # Two independent anchors in a secondary genre can support a
        # full story shelf. Count part of the same interest credit, once.
        if story and not unanimous and any(f"genre:{g}" in tags
                         and sum(g in genres for genres, _ in pool.anchors.values()) >= 2
                         for g in pool.genres.keys() - dominant - _CONTEXT):
            fit = max(fit, .55)
        value += .55 * fit
    if proposal:
        broad = "focus:genre crossovers" in tags or any(t.startswith(("era:", "runtime:")) for t in tags)
        value += min(.12 if broad else .28, proposal.specificity)
        if _subject(tags) or "seed" in tags:
            value += .12
        if story:
            # The story builder verified the premise for every member.
            # Prefer it to a similarly personal genre or format collection.
            # Distinguish a side of a genre from a premise the viewer has
            # actually watched. Specificity carries up to two witnesses.
            value += .18 + 3 * min(.04, max(0., proposal.specificity - .32))
    else:
        specific = (result.recipe_id in {"concept", "theme", "genre_blend"}
                    or len(result.params.get("genres_all") or ()) >= 2 or result.params.get("keywords_any"))
        value += .24 if specific else .07
        if pool.subject_count[title] >= 2:
            value += .18
    # The original Standard result has no proposal tags. Give the same
    # credit for an intersection confirmed by all its members.
    if parents or any(f"genre:{g}" in tags for g in dominant):
        value += .105
    # A named subject supported across this entire shelf is stronger than
    # an equally specific label with just one related title.
    recent = _recent(page, title, tags)
    if (control and not recent and pool.subject_count[title]
            and sum(bool(w and title in w.subjects) for w in works) * 5 >= 4 * len(works)):
        value += .32
    repeats = [i.stremio_id in page.displayed for i in result.items]
    value -= .23 * _mean(repeats[:5]) + .23 * _mean(repeats)
    if recent:
        value -= .14
    outlook = getattr(ballot.slot, "freshness", None)
    if outlook and "seed" not in tags:
        value += outlook.collection(title, works, pool, ballot.opts, story=story)
    if len(result.items) < ballot.slot.size:
        # The other choices have independently filled every position. A
        # partial fallback should not win solely because it exposes fewer tags.
        value -= .30
    # Keep close decisions with the original editor. Unsupported repetition
    # or a much stronger alternative must earn the cost of a substitution.
    return value + (.135 if control else 0.)


def _options(ballot, incumbent, compose):
    old, pool = ballot.old, ballot.pool
    # Keep the existing editor's stricter safeguards for viewer-directed
    # shelves, transfers without local anchors and mixed family audiences.
    if (not pool.use_tracker or len(pool.anchors) < 3 or ballot.opts.get("fixed_interests")
            or pool.audiences or pool.family):
        return []
    original = [pool.items.get(i.key) for i in old.items]
    # A well-supported theme may still duplicate a held collection under a
    # different heading. Let the joint search compare the full alternatives
    # in that case, keeping the incumbent if no complete solution exists.
    label = old.provenance.get("display_title") or old.title
    repeated = (_recent(ballot.page, label) or _page_idea(label) in ballot.page.headings
                or subjects_of(label) & ballot.page.active_subjects)
    if (incumbent is old and pool.subject_count[old.title] and len(old.items) * 5 >= ballot.slot.size * 4
            and not repeated and defend(old.title, original)):
        return []
    options = []
    interests = Counter(g for genres, _ in pool.anchors.values() for g in genres if g != 18)
    dominant = frozenset(g for g, count in interests.items() if count >= 3 and count * 3 >= 2 * len(pool.anchors))

    unanimous = frozenset(g for g in dominant - _CONTEXT if interests[g] == len(pool.anchors))

    def add(result, proposal):
        title = result.provenance.get("display_title") or result.title
        tags = proposal.tags if proposal else ()
        works = [pool.items.get(i.key) for i in result.items]
        entries = [(i.stremio_id, i.title, work) for i, work in zip(result.items, works)]
        shelf = _shelf(result.media_type.value, title, tags, entries)
        parents = _parents(result, works, tags, dominant)
        if parents:
            shelf = replace(shelf, topics=shelf.topics - parents)
        control = result is incumbent
        value = _value(ballot, result, works, title, tags, proposal, control, dominant, parents, unanimous)
        if not control and result is old and (value < .58 or sum(map(bool, works)) * 3 < 2 * len(works)):
            # A row with little known membership can look perfectly varied
            # by accident. Never restore it to escape a repetition cost.
            return
        if pool.model and proposal:
            value += pool.model.premise(tags, works)
        options.append(Option(shelf, result, value, control, dominant))

    if len(old.items) >= len(incumbent.items):
        add(old, None)
    for _, proposal, items in ballot.choices:
        # Apply the same rule to a second search after other winners have
        # reserved titles. Never exchange the personalized fallback for a
        # different generic collection just to reduce a genre count.
        if old.provenance.get("local_retrieval") == "local-direct" and "story" not in proposal.tags:
            continue
        if len(items) != ballot.slot.size:
            continue
        if (incumbent is not old and incumbent.title == proposal.title and incumbent.items == items
                and tuple(incumbent.provenance["dynamic_shelf"]["requires"]) == proposal.tags):
            add(incumbent, proposal)
        else:
            add(compose(old, proposal, items), proposal)
    if len(options) < 2 or not any(o.control for o in options):
        return []
    if old.generation > 0 and unanimous and getattr(pool, "concentrated", ()):
        _niche_overlap(options, pool, unanimous & pool.concentrated, ballot.slot.size, ballot.page)
    return sorted(options, key=lambda o: (not o.control, -o.value, o.result.title))


def _niche_overlap(options, pool, interests, size, page):
    """Give rare crossovers a chance without relabeling a broader collection.

    Only compare fully formed choices. Do nothing when a dedicated or paired
    shelf is already in contention. One incidental member cannot win credit.
    """
    if not interests or size < 5:
        return
    hits = []
    for option in options:
        members = option.result.items
        matches = [item for item in members if item.key in pool.items and
                   interests.intersection(pool.items[item.key].item.genre_ids)]
        if len(matches) * 3 >= size:
            return
        fresh = sum(item.stremio_id not in page.displayed for item in matches)
        if len(members) == size and fresh >= 2:
            hits.append(option)
    for option in hits:
        option.value += .48


def _saturation(shelf, counts, dominant):
    """Charge each repeated topic once, regardless of its slot in the search."""
    # Give a plain, highly relevant collection a chance when the page
    # already reads like a succession of story hooks. Never impose a quota.
    cost = .24 if shelf.editorial and counts.get("editorial", 0) >= 4 else 0.
    for g in shelf.topics | shelf.coverage:
        prior = counts.get(g, 0)
        if g in shelf.coverage:
            # A favorite can support two different stories. A third crime
            # thriller should compete against both crime and thriller counts,
            # even if both genres also appear on the same earlier shelf.
            cost += .92 if prior >= 3 else .68 if prior == 2 else 0.
        elif prior >= (3 if g in dominant else 2):
            cost += .53 if prior == (3 if g in dominant else 2) else .83
    return cost


def _search(menus, fixed):
    """Bounded joint search, retaining an explicit complete control for comparison."""
    if not menus:
        return {}
    # Traverse in configured page order. A single unused option must not
    # reorder the layers of the bounded search or their saturation costs.
    menus = list(menus)
    dominant = frozenset().union(*(menu[0].dominant for menu in menus))
    held = Counter(g for shelf in fixed for g in shelf.topics | shelf.coverage)
    held["editorial"] = sum(shelf.editorial for shelf in fixed)

    def counts(path):
        used = held.copy()
        for layer, index in zip(layers, path):
            shelf = layer[index].shelf
            used.update(shelf.topics | shelf.coverage)
            used["editorial"] += shelf.editorial
        return used

    # Pairwise exclusions and diminishing returns are invariant across paths.
    layers, controls = [], []
    beam = [(0., ())]
    baseline = 0.
    for menu in menus:
        next_paths = []
        prefixes = [(v, path, counts(path)) for v, path in beam]
        for index, option in enumerate(menu):
            gain = option.value - sum(_cost(option.shelf, shelf) for shelf in fixed)
            costs = [[_cost(option.shelf, prior.shelf) for prior in layer] for layer in layers]
            if option.control:
                baseline += (gain - sum(row[pos] for row, pos in zip(costs, controls))
                             - _saturation(option.shelf, counts(controls), dominant))
            if not math.isfinite(gain):
                continue
            for value, path, used in prefixes:
                score = value + gain - sum(row[pos] for row, pos in zip(costs, path))
                if math.isfinite(score):
                    next_paths.append((score - _saturation(option.shelf, used, dominant), path + (index,)))
        if not next_paths:
            return {}
        layers.append(menu)
        controls.append(next(i for i, option in enumerate(menu) if option.control))
        beam = heapq.nsmallest(160, next_paths, key=lambda p: (-p[0], p[1]))
    value, best = beam[0]
    if value <= baseline + .035:
        return {}
    winners = [menu[i].result for menu, i in zip(menus, best)]
    return {r.row_key: r for r in winners}


def _refill(menus, solution, fixed, ballots, current, compose):
    """If an attractive second premise competes for the same lead titles,
    request a fresh full proposal with the winning rows also reserved.

    Keep the original eligibility, chronology, holds and comparison. Only add
    exclusions. Never concatenate fragments or move a title to a different slot.
    """
    selected = {k: next(o for o in menu if o.result is solution.get(k, current[k]))
                for k, menu in menus.items()}
    blocked = []
    crowded = []
    for key, menu in menus.items():
        others = [o.shelf for k, o in selected.items() if key != k] + fixed
        chosen = selected[key]
        used = Counter(g for shelf in others for g in shelf.topics | shelf.coverage)
        used["editorial"] = sum(shelf.editorial for shelf in others)
        value = (chosen.value - sum(_cost(chosen.shelf, other) for other in others)
                 - _saturation(chosen.shelf, used, chosen.dominant))
        occupied = frozenset().union(*(s.ids for s in others))
        # A promising broad collection can be almost entirely made up of
        # crossovers with the dominant topic. Ask for a complete alternative
        # without that topic, under the same constraints as the first pass.
        pool = ballots[key].pool
        for genre in sorted((chosen.shelf.topics | chosen.shelf.coverage) & genre_names(pool.kind).keys()):
            threshold = 3 if genre in chosen.dominant and genre not in chosen.shelf.coverage else 2
            if (used[genre] >= threshold
                    and not (genre == 35 and pool.comedy)
                    and any(f"genre:{genre}" not in option.result.provenance["dynamic_shelf"]["requires"]
                            for option in menu if option.result is not ballots[key].old)):
                crowded.append((value, key, occupied, genre))
        best = -math.inf
        for option in menu:
            if not option.shelf.ids & occupied or option.result is ballots[key].old:
                continue
            # Check whether this would be an improvement if it had its own titles.
            distinct = replace(option.shelf, ids=frozenset())
            best = max(best, option.value - sum(_cost(distinct, other) for other in others)
                       - _saturation(distinct, used, option.dominant))
        if best > value + .04:
            blocked.append((best - value, key, occupied, None))
    changed = False
    attempts = (sorted(crowded, key=lambda entry: entry[0])[:2]
                + sorted(blocked, key=lambda entry: -entry[0])[:3])
    for _, key, occupied, genre in attempts:
        ballot = ballots[key]
        page = replace(ballot.page,
                       external=ballot.page.external | {v for t, v in occupied if t == "id"},
                       titles=ballot.page.titles | {v for t, v in occupied if t == "name"})
        if not genre and page.external == ballot.page.external:
            continue
        slot = ballot.slot
        if genre:
            stricter = (slot.filters or Filters()) & Filters(genres_none=frozenset({genre}))
            slot = replace(slot, filters=stricter)
        extra = []
        ballot.pool.choose(slot, ballot.opts, ballot.today, page, ballot.old, {},
                           collect=extra, ideas=IDEAS)
        seen = {(p.tags, tuple(i.key for i in items)) for _, p, items in ballot.choices}
        new = [entry for entry in extra if (entry[1].tags, tuple(i.key for i in entry[2])) not in seen]
        if new:
            ballot.choices.extend(new)
            menus[key] = _options(ballot, current[key], compose)
            changed = True
    return changed


class Editor:
    """One request. No shared profile, previous page, future schedule or provider state."""

    def __init__(self):
        self.ballots = {}
        self.chosen = {}
        self.openings = {}
        self.partial_concepts = {}
        self.focused = {}
        self.automatic = {}

    def select(self, cards, current, compose):
        solution = self._compare(cards, current, compose)
        if self.openings:
            try:
                from .page20 import opening
                solution.update(opening(cards, current | solution, self.openings, compose))
            except Exception as error:
                logging.getLogger(__name__).warning("Opening comparison unavailable (%s)", type(error).__name__)
        if self.focused:
            try:
                from .focused_stories import refine
                solution.update(refine(cards, current | solution, self.focused, compose))
            except Exception as error:
                logging.getLogger(__name__).warning("Focused story unavailable (%s)", type(error).__name__)
        return solution

    def _compare(self, cards, current, compose):
        try:
            menus = {k: options for k, ballot in self.ballots.items()
                     if (options := _options(ballot, current[k], compose))}
            if not menus:
                return {}
            catalog = next(iter(self.ballots.values())).pool.catalog
            lookup = {(k.media_type.value, id_): w for k, w in catalog.items.items()
                      for id_ in (w.identity.imdb_id, f"tmdb:{k.tmdb_id}")}
            fixed = []
            for key, card in cards.items():
                if key in menus:
                    continue
                medium = card["type"]
                entries = [(i["id"], i.get("name"), lookup.get((medium, i["id"]))) for i in card["items"]]
                tags = current[key].provenance.get("dynamic_shelf", {}).get("requires", ()) if key in current else ()
                fixed.append(_shelf(medium, card.get("name", ""), tags, entries))
            solution = _search(menus.values(), fixed)
            if _refill(menus, solution, fixed, self.ballots, current, compose):
                return _search(menus.values(), fixed)
            return solution
        except Exception as error:
            logging.getLogger(__name__).warning("Page comparison unavailable (%s)", type(error).__name__)
            return {}
