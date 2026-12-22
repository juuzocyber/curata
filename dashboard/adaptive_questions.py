"""Stable local adaptive questionnaire. Selection has no provider or storage access."""
from collections import Counter
from functools import lru_cache
from math import isfinite

from . import adaptive_bank as bank
from . import questions as legacy

VERSION = 2
QUESTIONS = {}
PAIRS = {}
_KINDS = {}


def _register(kind, rows):
    for line in rows:
        key, prompt, left, right = line.split("|")
        a, label_a = left.split(" ", 1)
        b, label_b = right.split(" ", 1)
        if key in QUESTIONS:
            raise ValueError("Duplicate question ID " + key)
        QUESTIONS[key] = dict(prompt=prompt, left=label_a, right=label_b)
        PAIRS[key] = (tuple(a.split("+")), tuple(b.split("+")))
        _KINDS[key] = kind


_register("genre", bank.GENRES)
_register("habit", bank.HABITS)
_register("era", bank.ERAS)
_register("language", bank.LANGUAGE)
_register("style", bank.STYLE)
_register("story", bank.STORIES)
_register("mix", bank.MIX)
_register("cross", bank.CROSS)

# Frozen questions can occupy answered slots after an upgrade. Never draw them
# as new questions or reinterpret a neutral answer from the original version.
for _index, (_copy, (_a, _b)) in enumerate(zip(legacy.QUESTIONS, legacy.PAIRS, strict=True)):
    _key = f"v1-{_index}"
    QUESTIONS[_key] = dict(_copy)
    PAIRS[_key] = ((_a,), (_b,))

_TAGS = {key: frozenset(a + b) for key, (a, b) in PAIRS.items()}
_SHARED = {key: frozenset(a) & frozenset(b) for key, (a, b) in PAIRS.items()}
_DIFFERENCES = {key: tags - _SHARED[key] for key, tags in _TAGS.items()}
_GENRES = frozenset().union(*(_TAGS[k] for k in _KINDS if _KINDS[k] == "genre"))
_TOPICS = {
    "western": "Westerns", "comedy": "Comedy", "science": "Science fiction", "mystery": "Mysteries",
    "drama": "Drama", "horror": "Horror", "romance": "Romance", "action": "Action", "war": "War stories",
    "family": "Family movies", "music": "Music", "history": "History", "documentary": "Documentaries",
    "adventure": "Adventure", "animation": "Animated stories", "fantasy": "Fantasy", "thriller": "Thrillers",
    "crime": "Crime stories", "frontier": "Space travel", "time": "Time travel", "investigation": "Detectives",
    "growing": "Growing up", "vendetta": "Revenge", "underworld": "Organized crime",
}
for _key, _context in _SHARED.items():
    if len(_context) == 1 and (_tag := next(iter(_context))) in _TOPICS:
        QUESTIONS[_key]["context"] = _TOPICS[_tag]

# Related stories guide which question to ask, never what to infer as an answer.
_RELATED = {
    "western": ("vendetta", "theft"), "comedy": ("society", "growing"), "mystery": ("investigation", "perception"),
    "science": ("time", "contact", "frontier"), "drama": ("society", "growing"), "war": ("control", "collapse"),
    "romance": ("growing",), "crime": ("theft", "underworld"), "horror": ("collapse", "obsession"),
    "action": ("theft", "vendetta"), "history": ("society", "control"), "documentary": ("investigation", "society"),
    "fantasy": ("journey", "perception"), "adventure": ("journey", "frontier"), "music": ("obsession", "growing"),
    "family": ("growing",), "animation": ("journey", "growing"), "thriller": ("obsession", "control"),
}
_MIXES = tuple((_SHARED[k], _DIFFERENCES[k]) for k in _KINDS if _KINDS[k] == "mix")
# The first three broad choices can jointly unlock a crossover by question four.
# There are nine genre comparisons by 15. The longer paths leave more room for
# specific stories, crossovers and checking a preference in a different context.
_ROUTE = (
    "genre genre genre mix genre habit genre mix genre genre story genre era genre language "
    "story mix genre story style cross habit story genre mix story style genre cross story "
    "habit mix story genre cross mix story genre cross story era mix story habit genre "
    "cross story style genre mix"
).split()


_PARTNERS = {tag: frozenset().union(*(_TAGS[key] for key in _KINDS
                                      if _KINDS[key] == "genre" and tag in _TAGS[key])) - {tag}
             for tag in _GENRES}


@lru_cache(maxsize=1024)
def _can_cover(unseen, slots):
    """Does the authored genre graph still allow full coverage in Basic?"""
    if len(unseen) <= slots:
        return True
    if len(unseen) > 2 * slots:
        return False
    # Try the genre with the fewest available partners first. One unpaired
    # genre can fill a slot by itself if another question already covered two.
    first = min(unseen, key=lambda tag: (len(_PARTNERS[tag] & unseen), tag))
    rest = unseen - {first}
    return (any(_can_cover(rest - {second}, slots - 1) for second in sorted(_PARTNERS[first] & rest))
            or _can_cover(rest, slots - 1))


def _preferences(active, answers, signals):
    evidence = Counter()
    for key in active:
        vote = answers.get(key)
        left, right = PAIRS[key]
        if vote in ("left", "right"):
            picked, other = (left, right) if vote == "left" else (right, left)
            for tag in picked:
                evidence[tag] += 1 / len(picked)
            for tag in other:
                if tag not in picked:
                    evidence[tag] -= .25 / len(other)
        elif not key.startswith("v1-") and vote in ("both", "neither"):
            for tag in _TAGS[key]:
                evidence[tag] += .7 if vote == "both" else -1.25
    # Background affinities are hints only. Even a very strong one cannot
    # countermand a refusal or dominate a choice the owner just made.
    for tag, score in (signals or {}).items():
        if isinstance(score, (int, float)) and isfinite(score):
            evidence[tag] += .4 * max(-1., min(1., score))
    return {tag: max(-2., min(1.5, value)) for tag, value in evidence.items()}


def _replacement(current, kind, candidates, score):
    """Walk a stable ranking using the current ID as the only cursor."""
    # Some topics have very few distinct contrasts (e.g. English vs other
    # languages). Broaden to other browsing habits before leaving the topic.
    browsing = {"habit", "era", "language", "style"}

    def rank(key):
        same_area = (_KINDS[key] in browsing) == (kind in browsing)
        return (_KINDS[key] != kind, not same_area, -score(key), key)

    options = []
    differences = set()
    for key in sorted(candidates, key=rank):
        if _DIFFERENCES[key] not in differences:
            options.append(key)
            differences.add(_DIFFERENCES[key])
        if len(options) == 12:
            break
    if current not in options:
        return options[0]
    return options[(options.index(current) + 1) % len(options)]


def select(pinned, answers, size, signals=None, *, exclude=()):
    """Return stable IDs in slot order, preserving every pinned answer and skip.

    Pins outside the requested size reserve paused choices but contribute no
    preferences. Unanswered future slots do not count as affirmative evidence.
    Passing the other slots as pins allows replacing a single question.
    """
    if type(size) is not int or not 0 <= size <= len(_ROUTE):
        raise ValueError("Invalid questionnaire size")
    if (len(set(pinned.values())) != len(pinned)
            or any(type(i) is not int or not 0 <= i < len(_ROUTE) or k not in PAIRS
                   for i, k in pinned.items())):
        raise ValueError("Invalid pinned questions")
    active = [pinned[i] for i in sorted(pinned) if i < size]
    affinity = _preferences(active, answers, signals)
    excluded = set(exclude)
    replacing = len(active) == size - 1 and len(excluded) == 1
    reserved = set(pinned.values()) | excluded
    available = dict.fromkeys(k for k in _KINDS if k not in reserved)
    liked = {tag for tag, value in affinity.items() if value > 0}
    related = {story for genre in liked for story in _RELATED.get(genre, ())}
    seen_focus = Counter(t for key in active for t in _SHARED[key])
    counts = Counter(tag for key in active for tag in _TAGS[key])
    comparisons = {_DIFFERENCES[key] for key in active}
    order = []
    # Which additional genres would open up a relevant two-genre question?
    bridges = tuple(options for focus, options in _MIXES if focus & liked)
    partners = {tag for options in bridges if options & liked for tag in options}

    for pos, kind in enumerate(_ROUTE[:size]):
        if pos in pinned:
            order.append(pinned[pos])
            continue
        recent = _TAGS[order[-1]] if order else frozenset()
        unseen = _GENRES.difference(counts)
        later = sum(_ROUTE[i] == "genre" and i not in pinned for i in range(pos + 1, 15))
        if kind == "mix" and not liked.intersection(_GENRES):
            kind = "story" if pos == 3 else "cross"

        def score(key):
            tags = _TAGS[key]
            common = _SHARED[key]
            choices = _DIFFERENCES[key]
            new = sum(not counts[t] for t in tags)
            known = sum(affinity.get(t, 0.) for t in sorted(tags))
            burden = sum(counts[t] for t in tags)
            value = new * 1.5 + known * 2 - burden * .95
            value -= 4 * len(tags & recent) if pos != 3 else 0
            if kind == "genre":
                # Use a tracker hint on the first slot if present, then cover
                # unexplored genres even when early answers favor one corner.
                value += 25 * len(tags & unseen)
                if pos < 15 and _can_cover(unseen - tags, later):
                    value += 15
                if pos == 0 and liked & _GENRES:
                    value += 5 * known
                elif pos < 3:
                    value += 3 * len(tags & partners)
                    if any(options & tags and options != tags for options in bridges):
                        value += 1
                    if tags in bridges:
                        value -= 2
            elif kind == "story":
                value += len(tags & related)
            elif kind == "mix":
                # A real crossover needs an anchor the person likes and a
                # second compatible preference. Rotate anchors on later turns.
                value += 6 if common & liked else -16
                value += 5 * len(choices & liked)
                value -= 6 * sum(seen_focus[t] for t in common)
            elif kind == "cross":
                value += 2 * len(tags & liked)
                value -= 2 * sum(affinity.get(t, 0.) < -.5 for t in tags)
            elif kind == "style" and common:
                value += 4 if common & liked else -5
            # A favorite can come back for a different question, but leave
            # room for the rest of the catalog even after a run of strong yeses.
            value -= 12 * sum(counts[t] >= (3 if pos < 15 else 5 if pos < 30 else 6) for t in tags)
            return round(value, 6)

        # Don't repeat a comparison in a different costume (e.g. language
        # within comedy immediately after the same choice for all films).
        candidates = [k for k in available if _KINDS[k] == kind and _DIFFERENCES[k] not in comparisons]
        if not candidates:
            candidates = [k for k in available if _DIFFERENCES[k] not in comparisons] or list(available)
        if not candidates:
            raise ValueError("Question pool exhausted")
        if replacing:
            # Rank the same choices on every click. Reinsert the old ID only
            # as a cursor, never as evidence or as an eligible replacement.
            current, = excluded
            pool = [k for k in _KINDS if (k in available or k == current)
                    and _DIFFERENCES[k] not in comparisons]
            chosen = _replacement(current, kind, pool, score)
        else:
            chosen = max(candidates, key=score)
        order.append(chosen)
        seen_focus.update(_SHARED[chosen])
        counts.update(_TAGS[chosen])
        comparisons.add(_DIFFERENCES[chosen])
        del available[chosen]
    return order
