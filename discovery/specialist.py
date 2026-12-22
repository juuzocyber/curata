"""Alternatives for redundant specialist shelves in the local comparison."""
from collections import Counter
from dataclasses import replace

from . import coherence, vocab
from .model import MediaType
from .signals import medium_of


def _context(work):
    item = work.item
    medium = medium_of(item.key.media_type, item.genre_ids, item.original_language, item.countries)
    return medium, item.original_language, bool(coherence.KIDS.intersection(item.genre_ids))


def options(pool, old, page, language_name):
    """Keep the language, format and audience, with a topic supported in that context."""
    if len(old.items) < 5 or pool.audiences or pool.family:
        return
    overlap = sum((pool.kind.value, item.stremio_id) in page.visible for item in old.items)
    if overlap * 5 < len(old.items) * 2 or any(item.key not in pool.items for item in old.items):
        return
    contexts = {_context(pool.items[item.key]) for item in old.items}
    if len(contexts) != 1:
        return
    context = contexts.pop()
    medium, language, family = context
    adjective = language_name(language)
    if family or language == "en" or not adjective:
        return

    # Pool has already collapsed known franchises and screened out weak
    # engagement. Aggregate preferences alone cannot justify a replacement.
    counts = Counter()
    for key, (genres, _) in pool.anchors.items():
        if key in pool.items and _context(pool.items[key]) == context:
            counts.update(genres)
    original = {item.key for item in old.items}
    for genre, count in sorted(counts.items()):
        if genre in {16, 18, 99} or count < 2:
            continue
        source = pool.proposals.get((f"genre:{genre}",))
        if not source:
            continue
        label = f"{adjective} {source.title}"
        tags = (*source.tags, f"language:{language}")
        if medium in {"anime", "animation"}:
            noun = "Films" if pool.kind is MediaType.MOVIE else "Series"
            topic = vocab.genre_adj(pool.kind, genre)
            label = (f"{topic} Anime {noun}" if medium == "anime"
                     else f"{adjective} Animated {topic} {noun}")
            tags += ("genre:16",)
        if len(label) > 55:
            continue
        matches = {key: f"{adjective} · {proof}" for key, proof in source.members.items()
                   if key not in original and pool.items[key].identity.imdb_id not in page.displayed
                   and _context(pool.items[key]) == context}
        # The extra preference applies only to this fresh, narrower subset.
        # Normal eligibility, completeness and incumbent comparisons still run.
        yield replace(source, title=label, tags=tags, specificity=.36, members=matches, repair=True,
                      why="Several works in your profile share this genre, language and format.")


def format_topics(tags):
    """Remember language and format only when they co-occur with a topic in one row."""
    if "genre:16" in tags and any(t.startswith("genre:") and t != "genre:16" for t in tags):
        return {t[9:] for t in tags if t.startswith("language:")}
    return set()


def crowding(pool, page, tags, members):
    """Discount at most one use of animation, never a language or a repeated topic."""
    cost = sum(page.themes[tag] for tag in tags)
    if not page.format_topics or "genre:16" not in tags:
        return cost
    topics = {int(t[6:]) for t in tags if t.startswith("genre:") and t not in {"genre:16", "genre:18"}}
    if not topics or any(page.themes[f"genre:{g}"] for g in topics):
        return cost
    for language in page.format_topics:
        def matches(key):
            item = pool.items[key].item
            return 16 in item.genre_ids and item.original_language == language

        anchors = [genres for key, (genres, _) in pool.anchors.items() if key in pool.items and matches(key)]
        if (len(anchors) >= 3 and len(anchors) * 4 >= 3 * len(pool.anchors)
                and sum(topics <= genres for genres in anchors) >= 2
                and sum(map(matches, members)) * 5 >= 4 * len(members)):
            return cost - 1
    return cost
