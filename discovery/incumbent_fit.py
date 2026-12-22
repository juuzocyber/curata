"""When a specific Standard premise lacks support, use the ordinary opening comparison."""
from collections import Counter


def _features(genres, subjects):
    # Drama alone spans very different audiences and tones.
    return {f"genre:{g}" for g in genres if g != 18} | {f"subject:{s}" for s in subjects}


def unsupported(pool, old, best, members) -> bool:
    """Only relax the specificity premium for a well evidenced alternative."""
    if len(pool.anchors) < 3 or len(old.items) < 5 or len(members) < 5:
        return False
    history = Counter()
    for genres, subjects in pool.anchors.values():
        if not genres:
            return False
        history.update(_features(genres, subjects))

    # One actual premise must connect every member to independent positive works.
    common = {tag for tag in best.tags if history[tag] >= 2}
    for key in members:
        work = pool.items.get(key)
        if not common or not work or not work.item.genre_ids:
            return False
        common &= _features(work.item.genre_ids, work.subjects)
    if not common:
        return False

    # Give Standard the benefit of weaker or niche evidence. Unknown titles
    # cannot count against it, and a strong opening or a strong tail can save it.
    def unrelated(key):
        work = pool.items.get(key)
        if not work or not work.item.genre_ids:
            return False
        item = work.item
        lang = item.original_language
        return not (
            history.keys() & _features(item.genre_ids, work.subjects)
            or any(pool.genres[g] > 0 for g in item.genre_ids if g != 18)
            or lang in pool.signals.explicit_languages
            or pool.signals.explicit_countries.intersection(item.countries)
            or (lang != "en" and pool.languages[lang] >= 2)
            or max(pool.neighbors.get(key, {}).values(), default=0) >= .64
        )

    missing_links = [unrelated(i.key) for i in old.items]
    return sum(missing_links[:5]) >= 4 and sum(missing_links) * 3 >= len(old.items) * 2
