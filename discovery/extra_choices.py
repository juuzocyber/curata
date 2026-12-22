"""Additional, evidence-backed choices for a struggling automatic shelf."""
from collections import Counter
from discovery import cross_format, factual_recovery
from discovery.dynamic_shelves import Premise
from discovery.model import MediaType


def topics(pool):
    watched = list(factual_recovery._watched(pool))
    if not watched or pool.kind is not MediaType.MOVIE:
        return
    docs = [w for w in watched if w and 99 in w.item.genre_ids]
    if len(docs) < 4 or 3 * len(docs) < 2 * len(watched):
        return
    related = [w for w in docs if w.item.key.media_type is MediaType.SERIES
               and 10768 in w.item.genre_ids]
    if len(related) < 3:
        return
    for name, material, genres, tag in (
            ("Lives That Made History", {"biographical film", "biographical drama film"}, {36, 18}, "biography"),
            ("Wartime History on Film", {"war film", "war drama"}, {36, 10752}, "war"),
            ("Historical Dramas", {"historical drama", "historical film", "historical drama film"}, {36, 18}, "history"),
            ("War Dramas", {"war film", "war drama"}, {18, 10752}, "war")):
        if tag == "war" and sum(bool(factual_recovery._conflict_series(w)) for w in related) < 2:
            continue
        why = ("Your documentary history includes several series about war and politics. "
               "These films also explore war or history.")
        tags = (cross_format.RESERVATION, "focus:" + tag, *(f"genre:{n}" for n in sorted(genres)))
        p = Premise(name, tags, why, .29)
        for key, w in pool.items.items():
            if (not strong(w) or not genres.issubset(w.item.genre_ids)
                    or {16, 27, 35, 878, 14, 99} & set(w.item.genre_ids)
                    or "alternate history film" in w.facts or key in pool.anchors):
                continue
            evidence = material & w.facts
            if evidence:
                label = "History" if 36 in genres else "War"
                p.members[key] = label + " · " + min(evidence)
        yield p


def depth(pool, size):
    """A sustained documentary interest can support a more specific cut."""
    if pool.kind is not MediaType.MOVIE or not pool.use_tracker:
        return
    watched = [w for w in factual_recovery._watched(pool) if w and w.item.key.media_type is pool.kind]
    films = [w for w in watched if 99 in w.item.genre_ids]
    if len(films) < 4 or len(films) * 3 < len(watched) * 2:
        return
    docs = {key: w for key, w in pool.items.items()
            if 99 in w.item.genre_ids and key not in pool.anchors and w.item.vote_average >= 6.5
            and w.item.vote_count >= 25 and not cross_format._explicit(w)}
    why = "You watch documentaries. These films revisit the form across different decades."
    choices = (
        ("Documentaries Before 2010", "era:before 2010", lambda w: 1880 <= (w.item.year or 0) < 2010, why),
        ("Documentaries Around the World", "international", lambda w: w.item.original_language not in ("en", "xx", "und", ""),
         "You watch documentaries in several languages. These films were made in languages other than English."),
        ("Documentaries Under 100 Minutes", "runtime:under 100", lambda w: 0 < (w.identity.runtime or 0) < 100,
         "You watch documentaries. Each of these runs under 100 minutes."),
        ("Documentaries of Two Hours or More", "runtime:two hours", lambda w: (w.identity.runtime or 0) >= 120,
         "You watch documentaries. These films run two hours or longer."),
    )
    for title, tag, accept, reason in choices:
        if tag == "international" and len({w.item.original_language for w in films}) < 2:
            continue
        p = Premise(title, ("genre:99", tag, "documentary-cut"), reason, .24)
        for k, w in docs.items():
            if accept(w):
                detail = (f"{w.identity.runtime} minutes" if tag.startswith("runtime:") else
                          w.item.original_language if tag == "international" else str(w.item.year))
                p.members[k] = "Documentary · " + detail
        if len(p.members) >= size:
            yield p


def biography(pool):
    """Require independent documentary and drama interests."""
    if pool.kind is not MediaType.MOVIE or not pool.use_tracker:
        return
    watches = pool.signals.watched | (pool.signals.completed or frozenset())
    watched = [g for k, (g, _) in pool.anchors.items() if k in watches]
    if (len(watched) < 4 or 3 * sum(99 in g for g in watched) < 2 * len(watched)
            or sum(18 in g for g in watched) < 2):
        return
    p = Premise("Real Lives, Retold", ("genre:18", "focus:biography", "biography"),
                "You watch documentaries and dramas. These dramas follow the lives of real people.", .28)
    for key, w in pool.items.items():
        evidence = w.facts & {"biographical film", "biographical drama film"}
        if (not evidence or not strong(w) or 18 not in w.item.genre_ids
                or {16, 27, 53, 80, 878, 14, 99} & set(w.item.genre_ids) or key in pool.anchors):
            continue
        p.members[key] = "Drama · " + min(evidence)
    yield p


def language_cuts(pool):
    """Explore another era of a sustained original-language interest."""
    from discovery.dynamic_shelves import _language
    code = pool.viewing_language
    if not code or pool.kind is not MediaType.MOVIE:
        return
    label = _language(code)
    if not label:
        return
    for genre, word in ((18, "Dramas"), (35, "Comedies"), (53, "Thrillers"), (80, "Crime Films")):
        if sum(genre in g for g, _ in pool.anchors.values()) < 3:
            continue
        choices = {k: w for k, w in pool.items.items()
                   if w.item.original_language == code and strong(w) and genre in w.item.genre_ids
                   and not set(w.item.genre_ids) & {16, 27, 99} and k not in pool.anchors}
        for early in (True, False):
            title = f"{label} {word}" + (" Before 2010" if early else " Since 2010")
            when = "era:before 2010" if early else "era:since 2010"
            p = Premise(title, (f"language:{code}", f"genre:{genre}", when, "language-cut"),
                        f"You often watch {label} films. These {word.lower()} share that original language.", .26)
            for k, w in choices.items():
                year = w.item.year
                if year and year >= 1880 and (year < 2010) == early:
                    p.members[k] = f"{label} · {word} · {year}"
            yield p


def strong(work):
    return (work.item.vote_average >= 6.6 and work.item.vote_count >= 40
            and not cross_format._explicit(work)
            and not set(work.item.genre_ids) & {10751, 10762})


def bridges(pool):
    """Test independent shared interests even when this medium has no anchors."""
    if pool.kind is not MediaType.SERIES or pool.anchors or pool.genres:
        return
    watched = list(factual_recovery._watched(pool))
    if len(watched) < 4 or any(w and w.item.key.media_type is pool.kind for w in watched):
        return
    source = [w for w in watched if w and not set(w.item.genre_ids) & {10751, 10762, 99}]
    if len(source) < 4:
        return
    for genre, name, tv, genre_name in (
            (35, "Comedy Series", 35, "comedy"), (18, "Drama Series", 18, "drama"),
            (16, "Animated Series", 16, "animation"), (10749, "Romantic TV Comedies", 35, "romance")):
        films = [w for w in source if genre in w.item.genre_ids]
        if len(films) < 4 or len(films) * 4 < len(watched):
            continue
        counts = Counter(w.item.original_language for w in films)
        for other, title in [(None, name), (18, "Comedy-Dramas on TV")]:
            if other and (genre != 35 or sum(18 in w.item.genre_ids for w in source) < 4):
                continue
            if not other and genre == 18 and len(films) * 3 < 2 * len(watched):
                continue
            if genre == 18:
                title = "Dramas About Growing Up"
            tags = [cross_format.RESERVATION, f"genre:{tv}"]
            if other:
                tags.append("genre:18")
            if genre == 18:
                tags.append("focus:coming of age")
            if genre == 10749:
                tags.append("subject:romance")
            if genre == 16:
                if counts["ja"] < 4 or counts["ja"] * 2 < len(films):
                    continue
                title = "Japanese Animated Series"
                tags.append("language:ja")
            proposal = Premise(title, tuple(tags),
                               f"Several films you watched feature {genre_name}. These series share that interest.", .33 if other else .26)
            for k, work in pool.items.items():
                g = set(work.item.genre_ids)
                lang = work.item.original_language
                if (not strong(work) or tv not in g or (other and other not in g)
                        or {99, 27, 80, 10768} & g or (16 in g) != (genre == 16)
                        or (genre == 16 and lang != "ja") or (genre not in (16, 10749) and not counts[lang])):
                    continue
                proof = "Animation · Japanese" if genre == 16 else "Comedy"
                if genre == 35:
                    from discovery.bridge_ideas import _comedy
                    proof = _comedy(work)
                    if not proof or g & {9648, 10759, 10765}:
                        continue
                if genre == 18:
                    evidence = work.facts & {"teen drama television", "coming-of-age television program"}
                    if not evidence:
                        continue
                    proof = "Drama · " + min(evidence)
                if genre == 10749:
                    evidence = work.facts & (cross_format._SERIES[cross_format.ROMANCE] | {"romantic comedy", "romantic comedy television series"})
                    if not evidence:
                        continue
                    proof += " · " + min(evidence)
                proposal.members[k] = proof + (" · Drama" if other else "")
            yield proposal



def reserves(pool, size, page):
    """Keep cross-format choices separate from same-medium evidence."""
    yield from depth(pool, size)
    yield from biography(pool)
    yield from language_cuts(pool)
    if cross_format.RESERVATION not in page.active_subjects | page.recent_subjects:
        yield from bridges(pool)
        yield from factual_recovery._options(pool, size)
        yield from topics(pool)


_CUTS = (
    ("Under Two Hours", "runtime:under 120", lambda w: 0 < (w.identity.runtime or 0) < 120,
     "Each one runs under two hours."),
    ("From the 20th Century", "era:20th century", lambda w: 1901 <= (w.item.year or 0) <= 2000,
     "These films came out between 1901 and 2000."),
    ("From 2001 to 2015", "era:2001 to 2015", lambda w: 2001 <= (w.item.year or 0) <= 2015,
     "These films came out between 2001 and 2015."),
    ("Rated 7 or Higher", "rating:7", lambda w: w.item.vote_average >= 7 and w.item.vote_count >= 250,
     "Each one has a TMDB score of at least 7 from 250 or more votes."),
)


def reused_cut(proposal, page):
    """Held rows only have headings. Compare those as well as live evidence."""
    return any(tag in proposal.tags and (page.themes[tag] or
               any(name.endswith(" " + label.casefold()) for name in page.headings))
               for label, tag, _, _ in _CUTS)


def large_collections(pool, size):
    """Use a verifiable second detail when narrow stories run out on long shelves."""
    if size < 20 or pool.kind is not MediaType.MOVIE or not pool.use_tracker:
        return
    from .vocab import genre_phrase
    watches = pool.signals.watched | (pool.signals.completed or frozenset())
    genres = Counter(g for key, (tags, _) in pool.anchors.items() if key in watches for g in tags)
    for genre in sorted(genres):
        if genre not in {12, 14, 18, 27, 28, 35, 37, 53, 80, 99, 878, 9648, 10749} or genres[genre] < 2:
            continue
        choices = {key: w for key, w in pool.items.items() if genre in w.item.genre_ids
                   and key not in pool.anchors and strong(w)}
        if len(choices) < size:
            continue
        label = genre_phrase(pool.kind, genre)
        for suffix, tag, accepts, detail_text in _CUTS:
            p = Premise(f"{label} {suffix}", (f"genre:{genre}", tag),
                        "You’ve watched several films in this genre. " + detail_text, .22)
            for key, w in choices.items():
                if accepts(w):
                    detail = (f"{w.identity.runtime} minutes" if tag.startswith("runtime:") else
                              f"TMDB {w.item.vote_average:.1f}" if tag.startswith("rating:") else str(w.item.year))
                    p.members[key] = f"{label} · {detail}"
            if len(p.members) >= size:
                yield p
