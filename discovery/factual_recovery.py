"""Recover automatic shelves from independently repeated documentary subjects."""
from collections import Counter
import re

from . import coherence, cross_format, shelf_catalog, vocab
from .dynamic_shelves import Premise, _anchors, _series_stem
from .model import MediaType


def _words(text):
    return " " + " ".join(re.findall(r"\w+", text.casefold())) + " "


def _watched(pool):
    """Keep votes independent of repeated installments and recent starts."""
    signals = pool.signals
    watched = signals.watched | (signals.completed or frozenset())
    seen, franchises = set(), set()
    for medium in MediaType:
        for key, _, seed in _anchors(signals, medium):
            if key not in watched:
                continue
            work = pool.catalog.items.get(key)
            if (not work or seed and seed.year and abs(seed.year - work.item.year) > 1
                    or signals.avoided_genres(medium).intersection(work.item.genre_ids)
                    or work.item.original_language in signals.avoid_languages or cross_format._explicit(work)):
                yield None
                continue
            names = {_series_stem(t) for t in (work.item.title, work.item.original_title) if t}
            if seen & names or work.franchise and work.franchise in franchises:
                continue
            seen.update(names)
            franchises.add(work.franchise)
            yield work


def _names_subject(work, subject):
    if subject in work.subjects and work.subjects[subject] != "synopsis":
        return True
    # A reviewed, multiword subject named verbatim by a verified documentary
    # can also support the topic. Require a second catalog category. Neither
    # an isolated keyword nor a broad combined genre can establish a claim.
    if not set(work.item.genre_ids) - {99, 18}:
        return False
    title = _words(work.item.title)
    return any(len(label.split()) >= 2 and _words(label) in title
               for label in (subject, *shelf_catalog._SUBJECTS.get(subject, ())))


_CONFLICTS = {"world war i", "world war ii", "american civil war", "vietnam war", "korean war"}


def _conflict_series(work):
    return (work.item.key.media_type is MediaType.SERIES and 10768 in work.item.genre_ids
            and (_CONFLICTS.intersection(work.facts) or _names_subject(work, "Second World War")))


def historical_films(pool, size):
    """A returning factual viewer has watched history on both film and TV.

    Look for independent evidence of a specific war in two documentary
    series. War & Politics alone does not distinguish the two subjects.
    """
    if pool.kind is not MediaType.MOVIE or 99 not in pool.concentrated or size < 5:
        return
    watched = list(_watched(pool))
    docs = [w for w in watched if w and 99 in w.item.genre_ids
            and not (coherence.KIDS | {16}).intersection(w.item.genre_ids)]
    series = [w for w in docs if _conflict_series(w)]
    histories = [w for w in docs if w.item.key.media_type is MediaType.MOVIE and 36 in w.item.genre_ids]
    if (len(docs) < 4 or 3 * len(docs) < 2 * len(watched) or not histories or len(series) < 2
            or not any(_CONFLICTS.intersection(w.facts) for w in series)
            or 2 * (len(histories) + len(series)) < len(docs)):
        return
    members = {}
    for key, work in pool.items.items():
        item = work.item
        if (key in pool.anchors or not {36, 10752}.issubset(item.genre_ids)
                or {53, 878, 14}.intersection(item.genre_ids) or item.vote_count < 50
                or item.vote_average < 6.6 or "alternate history film" in work.facts):
            continue
        if proof := cross_format._proof(work, cross_format.HISTORY):
            members[key] = f"War · {proof}"
    if len(members) >= size:
        yield Premise("War and History", ("genre:36", "genre:10752", cross_format.RESERVATION),
                      "You watched history documentaries and several series about wars. "
                      "These films dramatize wartime history.", .24, members)


def _historical_series(pool, factual, size):
    """Require a named conflict in addition to the combined War & Politics category."""
    if pool.kind is not MediaType.SERIES:
        return
    source = [w for w in factual if w.item.key.media_type is MediaType.SERIES]
    supporters = [w for w in source if _conflict_series(w)]
    if (len(supporters) < 4 or 3 * len(supporters) < len(source)
            or sum(bool(_CONFLICTS.intersection(w.facts)) for w in supporters) < 2):
        return
    members = {}
    for key, work in pool.items.items():
        item = work.item
        if (10768 not in item.genre_ids or item.vote_count < 25 or item.vote_average < 6.5
                or 10765 in item.genre_ids):
            continue
        if proof := cross_format._proof(work, cross_format.HISTORY):
            members[key] = f"War & Politics · {proof}"
    if len(members) >= size:
        title = cross_format.TITLES[cross_format.HISTORY][0]
        tags = (cross_format.RESERVATION, "genre:10768", "genre:18")
        reason = "You watched several documentaries about wars. These dramas explore history or wartime events."
        yield Premise(title, tags, reason, .24, members)


def _options(pool, size):
    watched = list(_watched(pool))
    factual = [w for w in watched if w and 99 in w.item.genre_ids
               and not (coherence.KIDS | {16}).intersection(w.item.genre_ids)]
    if len(factual) < 4 or 3 * len(factual) < 2 * len(watched):
        return
    yield from _historical_series(pool, factual, size)
    source = [w for w in factual if w.item.key.media_type != pool.kind]
    if len(source) < 3:
        return
    for tags, base in pool.proposals.items():
        if len(tags) != 1 or not tags[0].startswith("subject:") or len(base.members) < size:
            continue
        subject = tags[0][8:]
        supporters = [w for w in source if _names_subject(w, subject)]
        if (len(supporters) < 3 or len(supporters) * 3 < len(source)
                or not any(w.subjects.get(subject) not in (None, "synopsis") for w in supporters)):
            continue
        # Demand repeated, independent corroboration beyond Documentary.
        genres = Counter(g for w in supporters for g in w.item.genre_ids if g not in {18, 99})
        if max(genres.values(), default=0) < 2:
            continue
        # A subject classification can refer to a brief part of the story.
        # Where the heading itself names a genre, require the provider to agree.
        required = {g for g, name in vocab.genre_names(pool.kind).items() if _words(name) in _words(subject)}
        members = {}
        for key, proof in base.members.items():
            work = pool.items[key]
            item = work.item
            if (item.vote_count < 25 or item.vote_average < 6.5 or not item.genre_ids
                    or work.subjects.get(subject) in (None, "synopsis")
                    or not required.issubset(item.genre_ids)
                    or cross_format._explicit(work) or (coherence.KIDS | {16, 27, 35, 80}).intersection(item.genre_ids)
                    or not {18, 99}.intersection(item.genre_ids)):
                continue
            members[key] = proof
        if len(members) >= size:
            why = "Several documentaries you watched cover this subject. Each selection has the same catalog topic."
            yield Premise(base.title, (*tags, cross_format.RESERVATION), why, .24, members)


def choose(pool, slot, opts, today, page, old):
    if pool.family and not old.items:
        from . import audience_rescue
        return audience_rescue.shortfall(pool, slot, opts, today, page, old)
    if (old.items or slot.mode != "auto" or slot.size < 5 or not pool.use_tracker or pool.family
            or pool.audiences or opts.get("fixed_interests") or cross_format.RESERVATION in page.active_subjects):
        return None
    options = list(_options(pool, slot.size))
    # Reuse the entire transfer chooser, including hard filters, impression
    # history, subject reservations, full length, proofs and verified IDs.
    if options:
        selection = pool._choose(slot, opts, today, page, old, {}, options)
        if selection:
            return selection
    if not slot.filters and getattr(pool, "stories", False):
        from . import paired_shelves
        choices = list(paired_shelves.intersections(pool, slot.size, Premise))
        if choices:
            return pool._choose(slot, opts, today, page, old, {}, choices)
    return None
