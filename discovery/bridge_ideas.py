"""Additional cross-format options for synthetic page comparisons only."""
from collections import Counter

from . import coherence, cross_format, vocab
from .model import MediaType
from .semantic.franchise import title_stem
from .strategist import generic


ENABLED = True
_COMEDY = {
    "comedy film", "comedy television series", "comedy television program", "sitcom", "comedy drama",
    "romantic comedy", "romantic comedy film", "romantic comedy television series", "buddy comedy film",
    "black comedy", "black comedy film", "black comedy television series", "satire", "satirical film",
}
_GROWING_UP = {"teen film", "coming-of-age film", "teen drama television", "coming-of-age television program"}


def _fallback(pool, old, watched):
    """Keep configured filters, blends, named themes and a plausible secondary interest."""
    if old.recipe_id not in {"composed", "genre_essentials", "hidden_gems"}:
        return False
    p = old.params
    if any(p.get(k) for k in ("keywords_any", "country", "company", "runtime_max", "runtime_min",
                              "genres_any", "language", "year_from", "year_to")):
        return False
    if generic(old.recipe_id, p, pool.kind):
        return True
    genres = p.get("genres_all") if old.recipe_id == "composed" else [p.get("genre")]
    if pool.kind is not MediaType.MOVIE or not genres or len(genres) != 1 or genres[0] not in (878, 9648):
        return False
    # A single movie genre can be a fallback too. Keep related discoveries
    # unless multiple installments crowd out distinct choices on the shelf.
    match = 10765 if genres[0] == 878 else 9648
    if sum(bool(w and match in w.item.genre_ids) for w in watched) < 2:
        return True
    stems = Counter(title_stem(i.title) for i in old.items)
    return any(s and n >= 3 for s, n in stems.items())


def _comedy(work):
    if (not work or 35 not in work.item.genre_ids or cross_format._explicit(work)
            or {16, 99, 27, 53, 80, 10752, 10768}.intersection(work.item.genre_ids)
            or coherence.KIDS.intersection(work.item.genre_ids)
            or cross_format._SERIES[cross_format.HORROR].intersection(work.facts)
            or any(f.startswith(("raunchy", "police procedural")) for f in work.facts)):
        return None
    facts = work.facts & _COMEDY
    if facts:
        return "Comedy · Catalog classification · " + min(facts)
    return None


def _comedies(pool, old, watched, premise):
    """Combine a dominant comedy interest with a verified classification on each destination."""
    support = [w for w in watched if w and 35 in w.item.genre_ids
               and not {16, 99}.intersection(w.item.genre_ids) and not cross_format._explicit(w)]
    if len(support) < 4 or len(support) * 3 < 2 * len(watched):
        return
    opening = [pool.items.get(i.key) for i in old.items[:5]]
    if sum(w is None or 35 in w.item.genre_ids for w in opening) * 2 >= len(opening):
        return
    movies = pool.kind is MediaType.MOVIE
    source, destination = ("series", "Film") if movies else ("films", "TV")
    languages = Counter(w.item.original_language for w in support)
    primary, count = languages.most_common(1)[0]
    primary = primary if count >= 4 and count * 3 >= 2 * len(watched) else None
    international = not primary and (len(support) - languages["en"]) * 3 >= 2 * len(watched)
    prefix = ""
    tags = (cross_format.RESERVATION, "cross:comedy", "genre:35")
    if international:
        prefix = "International "
        tags += ("international",)
    elif primary and primary != "en" and primary in vocab.LANGUAGE_ADJ:
        adjective = vocab.LANGUAGE_ADJ[primary]
        prefix = adjective + (" " if adjective.endswith("-Language") else "-Language ")
        tags += (f"language:{primary}",)

    reason = f"Several {source} you watched are comedies. These titles have independent comedy classifications."

    def option(name, extra, weight):
        return premise(f"{prefix}{name} on {destination}", (*tags, *extra), reason, weight)

    broad = option("Comedies", (), .20)
    blended = option("Comedy-Dramas", ("genre:18",), .265)
    youth = option("Coming-of-Age Comedies", ("subject:Coming of Age", "focus:coming of age"), .28)
    romantic = option("Romantic Comedies", ("subject:romance",), .28)
    for key, work in pool.items.items():
        i = work.item
        if (i.vote_average < 6.6 or i.vote_count < 50 or primary and i.original_language != primary
                or international and (i.original_language == "en" or i.original_language not in languages)):
            continue
        proof = _comedy(work)
        if not proof:
            continue
        proof += f" · Original language · {i.original_language}"
        broad.members[key] = proof
        if 18 in i.genre_ids:
            blended.members[key] = proof + " · Drama"
        if work.facts & _GROWING_UP:
            youth.members[key] = proof + " · " + min(work.facts & _GROWING_UP)
        if "Romantic Comedies" in work.subjects and (not movies or 10749 in i.genre_ids):
            romantic.members[key] = proof + " · Romantic comedy"
    yield broad
    if sum(18 in w.item.genre_ids for w in support) >= 2:
        yield blended
    if sum(bool(w.facts & _GROWING_UP) for w in support) >= 2:
        yield youth
    if sum("Romantic Comedies" in w.subjects or 10749 in w.item.genre_ids for w in support) >= 2:
        yield romantic


def _documentaries(pool, old, watched, premise):
    """Do not grant a documentary audience exception. A slot must already permit them."""
    support = [w for w in watched if w and 99 in w.item.genre_ids and not cross_format._explicit(w)]
    if len(support) < 4 or len(support) * 3 < 2 * len(watched):
        return
    opening = [pool.items.get(i.key) for i in old.items[:5]]
    if sum(w is None or 99 in w.item.genre_ids for w in opening) * 2 >= len(opening):
        return
    destination = "Film" if pool.kind is MediaType.MOVIE else "TV"
    proposal = premise(f"Documentaries on {destination}", (cross_format.RESERVATION, "cross:documentary", "genre:99"),
                       "Several titles you watched in the other format are documentaries.", .215)
    for key, work in pool.items.items():
        i = work.item
        facts = work.facts & {"documentary film", "documentary television program", "nature documentary"}
        if (99 in i.genre_ids and facts and not cross_format._explicit(work)
                and not {16, 27, 53, 80, 10751, 10762}.intersection(i.genre_ids)
                and i.vote_count >= 25 and i.vote_average >= 6.5):
            proposal.members[key] = "Documentary · Catalog classification · " + min(facts)
    yield proposal


def options(pool, old, anchors, premise):
    """Use the same history and audience screen as the existing transfer.

    Return complete proposals to the regular chooser. Its slot restrictions,
    prior-display checks, score comparison and page reservations still apply.
    """
    if not ENABLED or not pool.use_tracker:
        return []
    watched = cross_format._watches(pool, anchors)
    if not watched or not _fallback(pool, old, watched):
        return []
    choices = []
    if not generic(old.recipe_id, old.params, pool.kind):
        topic = cross_format._interest(pool, anchors)
        if topic and (proposal := cross_format._proposal(pool, old, topic, premise)):
            choices.append(proposal)
    if not pool.family:
        choices.extend(_comedies(pool, old, watched, premise))
        choices.extend(_documentaries(pool, old, watched, premise))
    return [p for p in choices if len(p.title) <= 55 and p.members]
