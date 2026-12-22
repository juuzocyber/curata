"""Two clearly named subjects for returning viewers running out of a specialty.

Both halves must survive ordering and all normal eligibility checks. Only
a pair with independent evidence for the companion can compete. Never use
one of these to complete a single-subject shelf.
"""
from dataclasses import dataclass
from itertools import zip_longest

from . import build_ideas, vocab
from .model import MediaType


@dataclass(frozen=True)
class Pair:
    title: str
    genre: int
    related: frozenset
    facts: frozenset
    companion: str


# Each secondary branch needs both an exact classification and a provider
# genre the viewer has watched. Related genres on a single watch count once.
PAIRS = (
    Pair("Documentaries and Biopics", 99, frozenset({18, 36}),
         frozenset({"biographical film", "biographical drama film"}), "Biographical Dramas"),
    Pair("Westerns and Film Noir", 37, frozenset({80}),
         frozenset({"film noir", "neo-noir"}), "Film Noir and Neo-Noir"),
    Pair("War Films and Historical Dramas", 10752, frozenset({18, 36}),
         frozenset({"historical drama", "historical drama film"}), "Period Dramas"),
    Pair("Music Films and Musicals", 10402, frozenset({35, 18, 10749}),
         frozenset({"musical film", "musical comedy"}), "Musicals"),
    Pair("Adventure Movies and Swashbucklers", 12, frozenset({28, 36}),
         frozenset({"swashbuckler film", "swashbuckler"}), "Swashbucklers"),
    Pair("Mysteries and Psychological Thrillers", 9648, frozenset({53}),
         frozenset({"psychological thriller", "psychological thriller film"}), "Psychological Thrillers"),
    Pair("Fantasy and Supernatural Horror", 14, frozenset({27}),
         frozenset({"supernatural horror film", "supernatural horror"}), "Supernatural Horror"),
)
COMPANIONS = {pair.title: pair.companion for pair in PAIRS}
PRIMARY = {pair.title: pair.genre for pair in PAIRS}


def options(pool, size, eligible, premise):
    if (pool.kind is not MediaType.MOVIE or size < 5 or not pool.use_tracker
            or not pool.concentrated or pool.family or pool.audiences):
        return
    for pair in PAIRS:
        if pair.genre not in pool.concentrated:
            continue
        support = [genres for k, (genres, _) in pool.anchors.items()
                   if build_ideas._context(pool.items[k]) == ("film", False)]
        related = [genres for genres in support if pair.related.intersection(genres)]
        if len(related) < 2:
            continue
        source = pool.proposals.get((f"genre:{pair.genre}",))
        if not source:
            continue
        left = source.members.keys() & eligible
        if len(left) * 2 > 3 * size or len(left) * 3 < size:
            continue
        branch, proofs = {}, {}
        for key in eligible - pool.anchors.keys():
            work = pool.items[key]
            item = work.item
            if item.vote_count < 25 or item.vote_average < 6.4:
                continue
            if key in left:
                matches = support
                proof = source.members[key]
                purpose = pair.genre
            else:
                facts = pair.facts.intersection(work.facts)
                genres = pair.related.intersection(item.genre_ids)
                if not facts or not genres:
                    continue
                if pair.genre == 37 and (18 not in item.genre_ids or {14, 35, 878}.intersection(item.genre_ids)
                                         or "superhero film" in work.facts):
                    continue
                matches = [g for g in related if genres.intersection(g)]
                if not matches:
                    continue
                purpose = min(genres)
                proof = f"{vocab.genre_names(pool.kind)[purpose]} · Catalog classification · {min(facts)}"
            if build_ideas._context(work) == ("film", False) and build_ideas._suitable(work, matches, purpose):
                branch[key] = key in left
                proofs[key] = proof
        n = sum(branch.values())
        if len(branch) >= size and min(n, len(branch) - n) * 3 >= size:
            yield premise(pair.title, ("paired", "focus:" + pair.title, "focus:" + pair.companion),
                          "Pairs a genre you regularly watch with a related selection from your other interests.",
                          .30, proofs, links=branch)


def companions(pool, size, premise):
    """A full companion can stand alone if the viewer supports its genre.

    Require Drama and an independent biography classification for every
    portrait, including titles also classified as History. Reserve the same
    topic as the paired and editorial versions.
    """
    if (pool.kind is not MediaType.MOVIE or not pool.concentrated or size < 5
            or not pool.use_tracker or pool.family or pool.audiences):
        return
    for pair in PAIRS:
        if pair.genre not in pool.concentrated or pair.genre not in (99, 37):
            continue
        support = [genres for k, (genres, _) in pool.anchors.items()
                   if build_ideas._context(pool.items[k]) == ("film", False)
                   and pair.related.intersection(genres)]
        genre = 18 if pair.genre == 99 else 80
        if len(support) < 2 or not any(genre in genres for genres in support):
            continue
        members = {}
        for key, work in pool.items.items():
            item = work.item
            facts = pair.facts.intersection(work.facts)
            if (not facts or key in pool.anchors or pair.genre in item.genre_ids
                    or not {18, genre}.issubset(item.genre_ids) or item.vote_count < 50
                    or item.vote_average < 6.6 or "superhero film" in work.facts
                    or {14, 35, 878}.intersection(item.genre_ids)
                    or build_ideas._context(work) != ("film", False)
                    or not build_ideas._suitable(work, support, genre)):
                continue
            members[key] = f"{vocab.genre_names(pool.kind)[genre]} · Catalog classification · {min(facts)}"
        if len(members) >= size:
            yield premise(pair.companion, (f"genre:{genre}", "focus:" + pair.companion),
                          "These films explore another genre that appears in your watch history.",
                          .23, members)


def interleave(ranked, branch):
    """Keep relative order within each half, before the normal franchise pass."""
    first, second = [], []
    for key in ranked:
        (first if branch[key] else second).append(key)
    return [k for pair in zip_longest(first, second) for k in pair if k is not None]


# For an empty automatic movie slot only. Here every title has *both*
# provider genres. A drama tag by itself never qualifies.
_INTERSECTIONS = {
    (12, 18): "Adventure Dramas",
    (36, 18): "Historical Dramas",
    (37, 18): "Western Dramas",
    (10402, 18): "Music Dramas",
    (12, 36): "Historical Adventures",
    (12, 14): "Fantasy Adventures",
    (12, 878): "Sci-Fi Adventures",
    (14, 18): "Fantasy Dramas",
    (10749, 18): "Romantic Dramas",
}


def intersections(pool, size, premise):
    """A focused viewer can run out of titles under their main genre.

    Prove both secondary interests independently within the same viewing
    context. Require at least four separate positive anchors overall.
    """
    if (pool.kind is not MediaType.MOVIE or not pool.stories or not pool.concentrated
            or not pool.use_tracker or pool.family or pool.audiences or pool.comedy or size < 5):
        return
    support = {k: genres for k, (genres, _) in pool.anchors.items()
               if build_ideas._context(pool.items[k]) == ("film", False)}
    for (first, second), title in _INTERSECTIONS.items():
        if pool.concentrated.intersection({first, second}):
            continue
        a = {k for k, genres in support.items() if first in genres}
        b = {k for k, genres in support.items() if second in genres}
        if min(len(a), len(b)) < 2 or len(a | b) < 4:
            continue
        members = {}
        names = vocab.genre_names(pool.kind)
        for key, work in pool.items.items():
            item = work.item
            if (key in pool.anchors or not {first, second}.issubset(item.genre_ids)
                    or item.vote_count < 50 or item.vote_average < 6.6
                    or build_ideas._context(work) != ("film", False)
                    or not build_ideas._suitable(work, (support[k] for k in a), first)
                    or not build_ideas._suitable(work, (support[k] for k in b), second)):
                continue
            if pool.concentrated & {99, 36, 10752} and {14, 878, 35}.intersection(item.genre_ids):
                continue
            members[key] = f"{names[first]} · {names[second]} · Both genres confirmed"
        if len(members) >= size:
            yield premise(title, (f"genre:{first}", f"genre:{second}", "secondary-intersection"),
                          "Each film combines two other genres you’ve watched several times.", .20, members)
