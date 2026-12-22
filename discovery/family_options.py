"""Additional complete proposals for strongly evidenced family-animation histories.

These classifications describe an audience preference, never age suitability.
Only the synthetic editor asks for these alternatives.
"""
from collections import Counter

from . import cross_format, vocab
from .coherence import KIDS
from .model import MediaType
from .semantic.hybrid import YEAR_TOLERANCE


def _support(pool):
    """Independent verified watches across formats, with a local witness.

    A lone series may establish its format but cannot establish an audience
    alone. Unknown works count against corroboration. A contrary known
    audience prevents this additional preference altogether.
    """
    from .dynamic_shelves import _anchors, _series_stem

    watched = pool.signals.watched | (pool.signals.completed or frozenset())
    seen, stems, support = set(), set(), []
    total = 0
    for medium in MediaType:
        for key, _, seed in _anchors(pool.signals, medium):
            if key not in watched:
                continue
            work = pool.catalog.items.get(key)
            if not work or seed and seed.year and abs(seed.year - work.item.year) > YEAR_TOLERANCE:
                total += 1
                continue
            item = work.item
            if not KIDS.intersection(item.genre_ids) or cross_format._explicit(work):
                return ()
            names = {_series_stem(t) for t in (item.title, item.original_title) if t}
            if names & stems or work.franchise and work.franchise in seen:
                continue
            stems.update(names)
            seen.add(work.franchise)
            total += 1
            if (cross_format._family(work, source=True)
                    and not pool.signals.avoided_genres(medium).intersection(item.genre_ids)
                    and item.original_language not in pool.signals.avoid_languages):
                support.append(work)
    if len(support) < 4 or 4 * len(support) < 3 * total:
        return ()
    return tuple(w for w in support if w.item.key in pool.anchors)


def _aligned(work):
    if not work or not KIDS.intersection(work.item.genre_ids):
        return False
    return (not {27, 53, 80, 99, 10752, 10768}.intersection(work.item.genre_ids)
            and not cross_format._explicit(work)
            and not any(f.startswith("black comedy") or cross_format._MATURE.intersection(f.split())
                        for f in work.facts))


def needs_alternative(pool, slot, opts, old):
    """Only displace a verified mismatch, including a mismatch in the tail."""
    if (not pool.use_tracker or not pool.family or pool.audiences or not pool.anchors
            or slot.size < 5 or opts.get("fixed_interests") or slot.filters and slot.filters.genres
            or not old.items):
        return False
    if not any((work := pool.items.get(i.key)) and not _aligned(work) for i in old.items):
        return False
    if not hasattr(pool, "_family_watches"):
        pool._family_watches = _support(pool)
    return bool(pool._family_watches)


_TOPICS = {
    12: ("Animated Adventures", "Family Adventures"),
    35: ("Animated Comedies", "Family Comedies"),
    14: ("Animated Fantasy Movies", "Family Fantasy Movies"),
    878: ("Animated Sci-Fi Movies", "Family Sci-Fi Movies"),
    28: ("Animated Action Movies", "Family Action Movies"),
    10759: ("Animated Action & Adventure Series", "Family Adventure Series"),
    10765: ("Animated Sci-Fi & Fantasy", "Family Sci-Fi & Fantasy Series"),
}


def _ideas(pool, premise):
    """Literal alternatives drawn from the same inventory as the ordinary editor."""
    series = pool.kind is MediaType.SERIES
    anchors = pool._family_watches
    support = Counter(g for w in anchors for g in w.item.genre_ids)
    names = vocab.genre_names(pool.kind)
    languages = Counter(w.item.original_language for w in anchors)
    reason = "Several animated titles you watched have a Kids or Family classification."
    drafts = {}

    def add(title, tags, specificity, proof):
        if tags not in drafts:
            drafts[tags] = premise(title, tags, reason, specificity)
        drafts[tags].members[key] = proof

    for key, work in pool.items.items():
        if not _aligned(work):
            continue
        item = work.item
        genres = set(item.genre_ids)
        decade = item.year // 10 * 10
        proof = f"{item.year} · " + ", ".join(names[g] for g in sorted(genres) if g in names)
        animated = 16 in genres
        if series and animated:
            add("Animated Kids & Family Series", ("genre:16", "family:combined"), .16, proof)
        for topic in sorted(genres & _TOPICS.keys()):
            if support[topic] < 2:
                continue
            for genre, title in zip((16, 10751), _TOPICS[topic]):
                if genre not in genres:
                    continue
                tags = (f"genre:{genre}", f"genre:{topic}")
                add(title, tags, .19, proof)
                if decade >= 2000:
                    add(f"{title} of the {decade}s", (*tags, f"era:{decade}"), .18, proof)
        if not series:
            minutes = work.identity.runtime
            if minutes and minutes < 100:
                add("Family Movies Under 100 Minutes", ("genre:10751", "runtime:<100"),
                    .14, f"{minutes} min · {proof}")
            if animated and decade >= 2000:
                add(f"Animated Family Movies of the {decade}s", ("genre:16", "genre:10751", f"era:{decade}"),
                    .15, proof)
        # A small verified catalog can exhaust its genre pairs before the
        # configured title and heading exclusions expire. Offer independent
        # factual cuts at lower priority, including older and international
        # works, while requiring the same audience in every position.
        if 10751 not in genres:
            continue
        base = "Family Series" if series else "Family Movies"
        if decade < 2000:
            add(f"{base} of the {decade}s", ("genre:10751", f"era:{decade}"), .02, proof)
            add(f"{base} Before 2000", ("genre:10751", "before:2000"), .01, proof)
            if animated:
                add("Family Animation Before 2000", ("genre:16", "genre:10751", "before:2000"), .03, proof)
        if item.original_language == "en" and languages["en"] >= 2:
            add(f"{base} in English", ("genre:10751", "original:en"), .045, f"English · {proof}")
        if len(item.countries) == 1:
            add(f"{base} from Around the World", ("genre:10751", "world"), .05,
                f"Origin · {item.countries[0]} · {proof}")
        if item.vote_count >= 25:
            votes = f"{item.vote_average:.1f}/10 · {item.vote_count:,} votes · {proof}"
            if item.vote_average >= 7:
                add(f"{base} Rated 7 or Higher", ("genre:10751", "rating:7+"), .065, votes)
            if item.vote_count < 500:
                add(f"Lesser-Known {base}", ("genre:10751", "votes:<500"), .02, votes)
    return tuple(drafts.values())


def options(pool, premise):
    if not hasattr(pool, "_family_ideas"):
        pool._family_ideas = _ideas(pool, premise)
    return pool._family_ideas


def best(pool, choices, page, size):
    """Prefer short exposure histories within a complete, audience-aligned menu."""
    candidates = []
    for score, proposal, items in choices:
        if len(items) != size or not all(_aligned(pool.items[i.key]) for i in items):
            continue
        if "world" in proposal.tags:
            origins = Counter(pool.items[i.key].item.countries[0] for i in items)
            if len(origins) < 3 or max(origins.values()) * 3 > size * 2:
                continue
        animated = sum(16 in pool.items[i.key].item.genre_ids for i in items)
        repeats = sum(i.stremio_id in page.displayed for i in items[:5])
        candidates.append((score + .24 * animated / size, repeats, proposal, items))
    if candidates:
        return min(candidates, key=lambda v: (-v[0], v[1], v[2].title))[2:]
