"""One cross-format proposal when the requested medium has no viewing evidence.

For live-action TV recommendations, require an explicit catalog topic and Drama.
Neither Drama nor a combined category such as War & Politics establishes the specific interest.
"""
from . import coherence
from .model import MediaType
from .strategist import generic


FAMILY = "family animation"
HISTORY = "history and war"
ROMANCE = "romance"
HORROR = "horror"
CRIME = "crime"
MYSTERY = "mystery"
SCIENCE = "science fiction"
RESERVATION = "subject:cross-format"
TITLES = {
    FAMILY: ("Kids & Family Animation", "Animated Movies for Kids & Families"),
    HISTORY: ("Historical and Wartime Dramas", "Historical and Wartime Movies"),
    ROMANCE: ("Romantic TV Dramas", "Romantic Drama Movies"),
    HORROR: ("Horror on TV", "Horror on Film"),
    CRIME: ("Crime Dramas on TV", "Crime Thrillers on Film"),
    MYSTERY: ("Mystery Dramas on TV", "Mystery Dramas on Film"),
    SCIENCE: ("Science Fiction Dramas on TV", "Science Fiction Dramas on Film"),
}
HEADINGS = frozenset(title for pair in TITLES.values() for title in pair)
_FILM = {HISTORY: {36, 10752}, ROMANCE: {10749}, HORROR: {27},
         SCIENCE: {878}, MYSTERY: {9648}, CRIME: {80}}
_SHARED = {CRIME: 80, MYSTERY: 9648, SCIENCE: 10765}
_SERIES = {
    HISTORY: {"historical drama", "historical television series", "historical fiction", "war television series",
              "world war ii", "historical film", "period drama film", "sageuk"},
    ROMANCE: {"romantic television drama", "romantic drama", "romance television series", "romance film"},
    HORROR: {"horror television series", "horror fiction", "zombie apocalyptic fiction", "slasher film"},
    SCIENCE: {"science fiction television series"},
    MYSTERY: {"mystery television series"},
    CRIME: {"crime television series"},
}
_EXPLICIT = {"adult", "ecchi", "erotica", "erotic", "hentai", "pornographic", "pornography"}
_MATURE = {"horror", "raunchy", "thriller"}


def is_heading(title):
    """A held card may only carry its name, without the provenance tags."""
    return title in HEADINGS or title.endswith(("Comedies on Film", "Comedies on TV",
                                               "Comedy-Dramas on Film", "Comedy-Dramas on TV",
                                               "Documentaries on Film", "Documentaries on TV"))


def _explicit(work):
    return any(_EXPLICIT.intersection(f.replace("-", " ").split()) for f in work.facts)


def _family(work, *, source=False):
    genres = set(work.item.genre_ids)
    # A family film can also be a drama. Drama alone is never positive
    # evidence, and the stricter destination criteria still apply.
    if source:
        genres.discard(18)
    return (16 in genres and bool(genres & coherence.KIDS) and not _explicit(work)
            and _SERIES[HORROR].isdisjoint(work.facts)
            and not genres & {18, 27, 53, 80, 99, 10752, 10768}
            and not any(f.startswith("black comedy") or _MATURE.intersection(f.split()) for f in work.facts))


def _proof(work, topic):
    genres = set(work.item.genre_ids)
    if topic == FAMILY:
        if _family(work) and genres & {35, 12, 14, 10759, 10765}:
            return "Animation · " + ("Kids" if 10762 in genres else "Family")
        return None
    if (_explicit(work) or genres & (coherence.KIDS | {16, 35, 99})
            or (80 in genres and topic != CRIME) or "police procedural" in work.facts):
        return None
    if topic in _SHARED and ({"police television drama", "police procedural film"}.intersection(work.facts)
                             or "Police Procedurals" in work.subjects):
        return None
    if topic != HORROR and (_SERIES[HORROR].intersection(work.facts) or 27 in genres):
        return None
    if topic == ROMANCE and genres & {28, 53, 10759, 10768}:
        return None
    if work.item.key.media_type is MediaType.MOVIE:
        # A different lens from the frequently adjacent TV crime dramas.
        if topic == CRIME:
            return "Crime · Thriller" if {80, 53} <= genres else None
        labels = {36: "History", 10752: "War", 10749: "Romance", 27: "Horror",
                  878: "Science Fiction", 9648: "Mystery"}
        match = genres & _FILM[topic]
        if match and (topic == HORROR or 18 in genres):
            return labels[min(match)] + ("" if topic == HORROR else " · Drama")
        return None
    facts = _SERIES[topic].intersection(work.facts)
    if topic in _SHARED and _SHARED[topic] not in genres:
        return None
    if facts and 18 in genres and "alternate history television series" not in work.facts:
        return "Drama · Catalog topic · " + min(facts)
    return None


def _watches(pool, anchors):
    """Only independent, verified watches count. No positive weighting of saves or repetitions."""
    signals = pool.signals
    watched = signals.watched | (signals.completed or frozenset())
    activity = watched | signals.started_series | signals.in_progress | signals.ratings.keys()
    if (pool.anchors or pool.genres or any(k.media_type is pool.kind for k in activity)
            or any(kind is pool.kind for kind, _ in signals.genre_affinity)):
        return None
    from .dynamic_shelves import _series_stem
    works, seen, stems = [], set(), set()
    for key, _, seed in anchors:
        if key not in watched:
            continue
        work = pool.catalog.items.get(key)
        if not work or seed and seed.year and abs(seed.year - work.item.year) > 1:
            if not pool.family and coherence.KIDS.intersection(signals.genres_of(key)):
                return None
            works.append(None)
            continue
        if not pool.family and coherence.KIDS.intersection(work.item.genre_ids):
            return None
        if pool.family and _explicit(work):
            return None
        names = {_series_stem(t) for t in (work.item.title, work.item.original_title) if t}
        if names & stems or work.franchise and work.franchise in seen:
            continue
        stems.update(names)
        seen.add(work.franchise)
        if (signals.avoided_genres(key.media_type).intersection(work.item.genre_ids)
                or work.item.original_language in signals.avoid_languages):
            works.append(None)
            continue
        works.append(work)
    if len(works) < 4:
        return None
    return works


def _interest(pool, anchors):
    works = _watches(pool, anchors)
    if not works:
        return None
    if pool.family:
        family = [w for w in works if w and _family(w, source=True)]
        if len(family) >= 4 and 4 * len(family) >= 3 * len(works):
            return FAMILY
        return None
    # A missing identity or an animated work cannot support a live-action
    # transfer. Count both against consensus, even for a large history.
    eligible = [w for w in works if w and not _explicit(w)
                and not {16, 99}.intersection(w.item.genre_ids)]
    for topic in _FILM:
        if topic in (CRIME, MYSTERY) and pool.kind is MediaType.MOVIE:
            # Unlike the combined Sci-Fi & Fantasy category, these TV
            # genres directly name the premise. Require Drama as well.
            count = sum({_SHARED[topic], 18} <= set(w.item.genre_ids) for w in eligible)
        else:
            count = sum(bool(_FILM[topic].intersection(w.item.genre_ids))
                        if w.item.key.media_type is MediaType.MOVIE
                        else bool(_proof(w, topic)) for w in eligible)
        if count >= 4 and count * 3 >= 2 * len(works):
            return topic
    return None


def option(pool, old, anchors, premise):
    # The Standard editor represents an unavailable, otherwise automatic
    # slot with a blank composed result. It has no existing theme to defend.
    empty = old.recipe_id == "composed" and not old.items and not old.params and not old.title
    if not empty and (old.recipe_id not in {"composed", "genre_essentials", "hidden_gems"}
                      or not generic(old.recipe_id, old.params, pool.kind)):
        return None
    topic = _interest(pool, anchors)
    if not topic:
        return None
    return _proposal(pool, old, topic, premise)


def _proposal(pool, old, topic, premise):
    # Keep an already related opening, including an existing family shelf.
    old_works = [pool.items.get(i.key) for i in old.items[:5]]

    def related(work):
        if not work:
            return True
        if topic == FAMILY:
            return bool(coherence.KIDS.intersection(work.item.genre_ids))
        return bool(_proof(work, topic))

    # An empty automatic slot has no related opening to preserve.
    if old_works and sum(map(related, old_works)) * 2 >= len(old_works):
        return None
    series = pool.kind is MediaType.SERIES
    source = "films" if series else "series"
    title = TITLES[topic][0 if series else 1]
    tags = (RESERVATION, "cross:" + topic)
    if topic == CRIME:
        tags += ("genre:80",)
    if topic == FAMILY:
        tags += ("genre:16", "audience:family")
    if topic == FAMILY:
        reason = f"Several {source} you watched are animated and tagged Kids or Family."
    else:
        label = "history or war" if topic == HISTORY else topic
        reason = f"The catalog links several {source} you watched to {label}."
    proposal = premise(title, tags, reason, .18)
    for key, work in pool.items.items():
        if work.item.vote_count < 25 or work.item.vote_average < 6.5:
            continue
        if proof := _proof(work, topic):
            proposal.members[key] = proof
    return proposal
