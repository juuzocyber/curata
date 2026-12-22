"""A second look at broad fallbacks after all ordinary proposals failed to fill."""
from collections import Counter
from dataclasses import replace
import re

from . import coherence, vocab
from .model import MediaType
from .shelf_catalog import _record


_WORKPLACES = {
    "medical drama": "Medical drama",
    "legal drama": "Legal drama",
    "police procedural": "Police procedural",
}


def _workplaces(work):
    return {_WORKPLACES[f] for f in _WORKPLACES.keys() & work.facts
            if (80 if f == "police procedural" else 18) in work.item.genre_ids}


def _series(pool, anchors):
    source = pool.proposals.get(("genre:18",))
    if not source:
        return
    interests = {}
    for key in anchors:
        for profession in _workplaces(pool.items[key]):
            interests.setdefault(profession, set()).add(key)
    if len(interests) < 2 or len(set.union(*interests.values())) < 2:
        return
    matches, links = {}, {}
    for key, proof in source.members.items():
        work = pool.items[key]
        if key in anchors or {16, 99, 10765}.intersection(work.item.genre_ids):
            continue
        # A crime crossover needs a corresponding watch in the same field.
        # Keep police comedies separate from straight crime dramas.
        for profession in sorted(_workplaces(work) & interests.keys()):
            genres = work.item.genre_ids
            supporters = frozenset(k for k in interests[profession]
                                   if (80 not in genres or 80 in pool.anchors[k][0])
                                   and (profession != "Police procedural"
                                        or (35 in pool.anchors[k][0]) == (35 in genres)))
            if supporters:
                links[key] = profession, supporters
                matches[key] = f"{profession} · {proof}"
                break
    yield replace(source, title="Workplace Dramas", specificity=.22, members=matches, links=links,
                  tags=(*source.tags, "workplace"),
                  why="These dramas follow professions featured in series you watched.")


def _same_title_adaptation(pool, key):
    """A source work can be a film, play or graphic novel. Don't assume a book."""
    work = pool.items[key]
    item = work.item
    record, _ = _record(pool.catalog.snapshot, key, item.year, work.identity.imdb_id)
    facts = record.get("facts") or {}
    sources = facts.get("based_on") or ()
    if len(sources) != 1 or facts.get("franchise") or facts.get("series"):
        return False

    def normalize(title):
        return re.sub(r"\W", "", title.casefold().replace("&", "and"))

    name = normalize(sources[0])
    return bool(name) and name in {normalize(item.title), normalize(item.original_title or "")}


def _adaptations(pool, anchors):
    source = pool.proposals.get(("genre:18",))
    if pool.catalog.snapshot is None or not source:
        return
    seeds = [k for k in anchors if 18 in pool.anchors[k][0] and _same_title_adaptation(pool, k)]
    if len(seeds) < 2:
        return
    matches = {}
    for key, proof in source.members.items():
        item = pool.items[key].item
        if key in anchors or item.vote_average < 7 or item.vote_count < 100:
            continue
        if {16, 27, 28, 53, 80, 99, 10752}.intersection(item.genre_ids):
            continue
        if _same_title_adaptation(pool, key):
            matches[key] = f"Source work shares the film title · {proof}"
    yield replace(source, title="Screen Adaptations", tags=(*source.tags, "adaptation"),
                  specificity=.15, members=matches,
                  why="Several dramas you watched were adapted from works with the same title.")


def _movies(pool, anchors):
    yield from _adaptations(pool, anchors)
    for genre, label in vocab.MOVIE_GENRE_PHRASE.items():
        source = pool.proposals.get((f"genre:{genre}",))
        if not source or genre in {16, 99, 10749}:
            continue
        seeds = {k for k in anchors if genre in pool.anchors[k][0]}
        if sum((pool.items[k].identity.runtime or 0) >= 120 for k in seeds) < max(2, len(seeds) / 2):
            continue
        matches, links = {}, {}
        for key, proof in source.members.items():
            item = pool.items[key].item
            runtime = pool.items[key].identity.runtime
            if key in anchors or not runtime or runtime < 120 or item.vote_average < 6.5:
                continue
            # Runtime is a useful constraint, never by itself a reason to recommend.
            # Every title also shares a close library link and the advertised genre.
            sensitive = {16, 27, 28, 53, 80, 99, 10752}.intersection(item.genre_ids)
            neighbors = pool.neighbors.get(key, {})
            linked = [k for k in seeds & neighbors.keys() if neighbors[k] >= .64
                      and sensitive <= pool.anchors[k][0]]
            if linked:
                links[key] = min(linked, key=lambda k: (-neighbors[k], k))
                matches[key] = f"{runtime} min · {proof} · Close library match"
        yield replace(source, title=f"{label} of Two Hours or More", specificity=.21,
                      tags=(*source.tags, "runtime:120+"), members=matches, links=links,
                      why="Several films you watched share this genre and run at least two hours.")


def options(pool, old, size):
    """Only rescue unsupported, single-genre choices. Leave specific shelves alone."""
    genres = old.params.get("genres_all") or ()
    if (old.recipe_id != "composed" or len(genres) != 1 or pool.genres[genres[0]] > 0
            or old.params.get("keywords_any") or size < 5):
        return
    anchors = [k for k, (g, _) in pool.anchors.items() if k in pool.signals.watched and k in pool.items
               and not coherence.KIDS.intersection(g) and 16 not in g]
    if len(anchors) < 3:
        return
    yield from (_movies(pool, anchors) if pool.kind is MediaType.MOVIE else _series(pool, anchors))


def complete(proposal, members):
    """The ordered, filtered result must still draw on independent evidence."""
    if "watch-depth" in proposal.tags:
        counts = Counter(f"seed:{proposal.links[k][1]}" for k in members)
        if "watch-group" in proposal.tags:
            return sum(count >= 3 for count in counts.values()) >= 3
        seeds = {t for t in proposal.tags if t.startswith("seed:")}
        return bool(seeds) and seeds == counts.keys() and min(counts.values()) >= 5
    if "collection" in proposal.tags:
        from . import story_collections
        return story_collections.complete(proposal, members)
    if "paired" in proposal.tags:
        first = sum(proposal.links[k] for k in members)
        return bool(members) and 3 * min(first, len(members) - first) >= len(members)
    if "workplace" in proposal.tags:
        fields, supporters = zip(*(proposal.links[k] for k in members))
        return (max(Counter(fields).values()) * 5 <= 4 * len(fields)
                and len(frozenset.union(*supporters)) >= 2)
    return not proposal.links or len({proposal.links[k] for k in members}) >= 2


_INSTALLMENT = re.compile(
    r"\b(?:the movie|(?:movie|part|chapter|vol\.?|episode)\s*#?\s*(?:\d+|[ivx]+))\b"
    r"|\s(?:[2-9]|ii|iii|iv|v|vi|vii|viii|ix|x)(?=[:\s]|$)", re.I)


def entry_points(pool, members, values):
    """Order an animated film repair without inferring a viewing order or changing membership."""
    familiar = {pool.items[k].franchise for k in pool.anchors if k in pool.items and pool.items[k].franchise}

    def extension(key):
        work = pool.items[key]
        return work.franchise not in familiar and bool(work.franchise or _INSTALLMENT.search(work.item.title))

    # Keep the strongest lead. Promote at most three nearby alternatives from
    # the same selection. Missing series metadata never establishes a standalone.
    ordered = list(members)
    moved = 0
    for pos in range(min(5, len(ordered)) - 1, 0, -1):
        if moved == 3 or not extension(ordered[pos]):
            continue
        replacement = next((i for i in range(5, min(20, len(ordered)))
                            if not extension(ordered[i]) and values[ordered[i]] >= values[ordered[pos]] - .06), None)
        if replacement is not None:
            ordered[pos], ordered[replacement] = ordered[replacement], ordered[pos]
            moved += 1
    # Preserve the original ranking within the new opening and tail.
    promoted = set(ordered[:5])
    return sorted(members, key=lambda k: k not in promoted)


def fresher_variant(pool, chosen, best, displayed):
    """Break a near tie only between full versions of the same broad genre."""
    score, proposal, members, secondary, _ = best
    if (not displayed or pool.kind is not MediaType.MOVIE or secondary or pool.audiences or pool.family
            or len(pool.anchors) < 3 or sum(16 in g for g, _ in pool.anchors.values()) * 4 < 3 * len(pool.anchors)
            or len(proposal.tags) != 1 or not proposal.tags[0].startswith("genre:")):
        return best

    def repeats(keys):
        return sum(pool.items[k].identity.imdb_id in displayed for k in keys[:5])

    count = repeats(members)
    matches = [entry for entry in chosen if entry[0] >= score - .01 and not entry[3]
               and len(entry[1].tags) == 2 and entry[1].tags[:1] == proposal.tags
               and entry[1].tags[1].startswith("era:") and repeats(entry[2]) <= count - 2]
    return min(matches, key=lambda e: (repeats(e[2]), -e[0], e[1].title), default=best)
