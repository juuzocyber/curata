"""A last comparison against a specific but disconnected automatic shelf."""
from collections import Counter
from dataclasses import replace
import re

from . import coherence, vocab
from .model import MediaType
from .signals import medium_of


# Literal intersections only. These labels do not infer a story or a mood.
_PAIRS = {
    MediaType.MOVIE: {
        (28, 878): "Sci-Fi Action Movies", (28, 14): "Fantasy Action Movies",
        (28, 12): "Action Adventures", (28, 80): "Action Crime Movies", (28, 53): "Action Thrillers",
        (35, 14): "Fantasy Comedies", (35, 878): "Sci-Fi Comedies", (35, 9648): "Mystery Comedies",
        (35, 18): "Comedy-Dramas", (35, 12): "Adventure Comedies", (27, 53): "Horror Thrillers",
        (878, 18): "Sci-Fi Dramas", (14, 18): "Fantasy Dramas", (9648, 80): "Crime Mysteries",
        (9648, 18): "Mystery Dramas", (53, 18): "Dramatic Thrillers",
    },
    MediaType.SERIES: {
        (35, 10765): "Sci-Fi & Fantasy Comedies", (35, 9648): "Mystery Comedies",
        (35, 10759): "Action & Adventure Comedies", (35, 80): "Crime Comedies",
        (10759, 80): "Action & Adventure Crime Series", (18, 9648): "Mystery Dramas",
        (10759, 18): "Action & Adventure Dramas",
    },
}


# These rules apply only to newly proposed film shelves. Neither a missing
# franchise ID nor the lack of a number establishes a standalone film.
_NUMBERED = re.compile(
    r"\s(?:(?:part |chapter |episode |vol\.? |movie #?)(?:[2-9]|[1-9]\d|ii|iii|iv|vi{0,3}|ix|x)\b"
    r"|(?:[2-9]|ii|iii|iv)(?=[:\-]|$))", re.I)
_FILM = re.compile(r"\s+(?:the movie|film)\b", re.I)


def series_stems(title):
    """A numbered chapter with a subtitle can defeat the ordinary stem check."""
    base = _FILM.split(title, maxsplit=1)[0].casefold()
    name = re.sub(r"\W", "", base)
    return {name} if base != title.casefold() and len(name) >= 6 else set()


def _extension(work, series):
    item = work.item
    if _NUMBERED.search(item.title):
        return True
    prefix, separator, _ = item.title.partition(":")
    runtime = work.identity.runtime
    return bool(separator and (prefix.casefold() in series if runtime is None else runtime < 75))


def _context(work):
    item = work.item
    return medium_of(item.key.media_type, item.genre_ids, item.original_language, item.countries), item.original_language


def _disconnected(pool, old, dominant, languages):
    """Unknown records, close links and independently supported subjects favor keeping Standard."""
    def connected(key):
        work = pool.items.get(key)
        if not work or not work.item.genre_ids:
            return True
        return (dominant.intersection(work.item.genre_ids) or _context(work) in languages
                or work.item.original_language in pool.signals.explicit_languages
                or pool.signals.explicit_countries.intersection(work.item.countries)
                or any(pool.subject_count[t] >= 2 for t in work.subjects)
                or max(pool.neighbors.get(key, {}).values(), default=0.) >= .68)

    links = [bool(connected(i.key)) for i in old.items]
    return sum(links[:5]) <= 1 and 3 * sum(links[5:]) <= len(links[5:])


def options(pool, old, pairs, adjective):
    """Require a repeated genre combination in one language and format, including a dominant interest."""
    if (pool.family or pool.audiences or len(pool.anchors) < 3 or len(old.items) < 5
            or old.recipe_id not in {"concept", "theme", "genre_blend", "composed"}
            or old.recipe_id == "composed" and not old.params.get("keywords_any")
            or pool.subject_count[old.title] or any(not g for g, _ in pool.anchors.values())):
        return
    anchors = {k: _context(pool.items[k]) for k, (genres, _) in pool.anchors.items()
               if k in pool.items and not coherence.KIDS.intersection(genres) and 99 not in genres}
    n = len(pool.anchors)
    counts = Counter(g for k in anchors for g in pool.anchors[k][0] if g != 18)
    dominant = {g for g, count in counts.items() if count >= 3 and count * 3 >= n * 2}
    languages = {c for c, count in Counter(anchors.values()).items()
                 if c[1] != "en" and count >= 3 and count * 3 >= n * 2}
    if not (dominant or languages) or not _disconnected(pool, old, dominant, languages):
        return

    movies = pool.kind is MediaType.MOVIE
    series = {w.item.title.casefold() for k, w in pool.catalog.items.items()
              if k.media_type is MediaType.SERIES} if movies else set()
    for context, count in sorted(Counter(anchors.values()).items()):
        if count < 2 or languages and context not in languages:
            continue
        medium, language = context
        prefix = adjective(language)
        if not prefix:
            continue
        animated = medium in {"anime", "animation"}
        if (16 in dominant) != animated:
            continue
        choices = pairs | _PAIRS[pool.kind]
        if animated:
            noun = "Films" if pool.kind is MediaType.MOVIE else "Series"
            style = "Anime" if medium == "anime" else "Animated"
            choices = {(16, g): f"{vocab.genre_adj(pool.kind, g)} {style} {noun}"
                       for g in counts if g != 16 and g in vocab.genre_names(pool.kind)}
        for pair, label in choices.items():
            genres = set(pair)
            if not genres.intersection(dominant) and context not in languages:
                continue
            supporters = [pool.anchors[k][0] for k in anchors
                          if anchors[k] == context and genres <= pool.anchors[k][0]]
            if len(supporters) < 2:
                continue
            source = pool.proposals.get((f"genre:{pair[0]}",))
            if not source:
                continue
            title = label if language == "en" or medium == "anime" else f"{prefix} {label}"
            if len(title) > 55:
                continue
            members = {}
            for key, proof in source.members.items():
                work = pool.items[key]
                item = work.item
                if (key in pool.anchors or not genres.issubset(item.genre_ids) or _context(work) != context
                        or item.vote_average < 6.4 or item.vote_count < 50
                        or movies and _extension(work, series)):
                    continue
                sensitive = {27, 53, 80, 99, 10752, 10768}.intersection(item.genre_ids)
                if any(sensitive <= g for g in supporters):
                    members[key] = f"{prefix} · {proof}"
            tags = tuple(f"genre:{g}" for g in pair) + (f"language:{language}",)
            yield replace(source, title=title, tags=tags, members=members, repair=True,
                          specificity=.21 + .1 * len(supporters) / n,
                          why="Several works in your profile combine both genres in this language and format.")
