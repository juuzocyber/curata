"""The local boundary for names taken from viewing history and provider-backed shelves."""
from __future__ import annotations

import re
import unicodedata


def _words(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    return " ".join(re.findall(r"[^\W_]+", text.replace("'", "")))


_HISTORY_WORDING = re.compile(
    r"\b(?:because (?:you|i) (?:watched|saw|loved)|(?:ive|i have|i|weve|we have|we) "
    r"(?:(?:just|recently|already) )?(?:watched|saw|finished|binged)|(?:my|our) (?:watch|viewing) history "
    r"(?:contains|includes|lists|has))\b"
)
_MEDIA_REF = re.compile(r"(?i)\b(?:movie/|series/|tv/|tmdb:\s*|tt)\d+\b")


class PrivateTitles:
    def __init__(self, signals=None, *, names=(), store=None, now=None, snapshot=None, available=True):
        names = set(names)
        self.keys = frozenset()
        self.available = available
        if signals is not None:
            seeds = [seed for seed in signals.seeds if seed.reason != "curated" or seed.key in signals.watched]
            self.keys = signals.watched | (signals.completed or frozenset()) | frozenset(
                item.key for item in (*seeds, *signals.recent))
            names.update(item.title for item in (*seeds, *signals.recent) if item.title)
            if self.keys and store is not None:
                names.update(i.title for i in store.identities_get(self.keys, now, include_expired=True).values()
                             if i.title)
            if snapshot is not None:
                for key in self.keys:
                    loc = snapshot.locate(key.media_type.tmdb_path, key.tmdb_id)
                    if loc is not None:
                        label = (snapshot.record(loc) or {}).get("label")
                        if label:
                            names.add(label)
        titles = sorted({_words(t) for t in names if isinstance(t, str)} - {""}, key=lambda t: (-len(t), t))
        self._pattern = re.compile(r"\b(?:" + "|".join(map(re.escape, titles)) + r")\b") if titles else None

    def permits(self, text: str) -> bool:
        words = _words(text)
        return self.available and not _MEDIA_REF.search(text) and not _HISTORY_WORDING.search(words) and not (
            self._pattern is not None and self._pattern.search(words))


def history_seeded(recipe: str, params, private: PrivateTitles) -> bool:
    if recipe == "more_like_these":
        return True
    if recipe != "more_like":
        return False
    if params.get("reason") != "curated":
        return True
    seed = params.get("seed")
    if seed:
        from ..model import MediaKey
        try:
            if MediaKey.parse(seed) in private.keys:
                return True
        except (AttributeError, ValueError):
            return True
    return not private.permits(str(params.get("seed_title") or ""))


def public_shelf_name(recipe: str, params, media, today, private: PrivateTitles, *,
                      editorial_title=None, current_description=False) -> str | None:
    """Reconstruct the promise from permitted inputs, without using the rendered shelf title."""
    if history_seeded(recipe, params, private):
        return None
    if editorial_title and private.permits(editorial_title):
        return editorial_title
    from ..composed import KEYWORD_ADJ, compose_title
    from ..recipes import ACTORS, DIRECTORS, STUDIOS, THEMES, RecipeContext, get_recipe
    from ..semantic.concepts import CONCEPTS, composed_title
    from ..signals import PreferenceSignals

    if recipe == "described":
        name = params.get("q") if current_description else None
    elif recipe == "composed":
        facets = {k: v for k, v in params.items() if k in (
            "mode", "language", "country", "genres_all", "genres_any", "year_from", "year_to", "runtime_max")}
        facets["keywords_any"] = [k for k in params.get("keywords_any", ()) if k in KEYWORD_ADJ]
        name = compose_title(facets, media)
    elif recipe == "concept":
        key = params.get("concept")
        concept = CONCEPTS.get(key)
        name = composed_title(key, params, media) or (concept.title if concept else None)
    elif recipe == "theme":
        theme = THEMES.get(params.get("theme"))
        name = theme.title if theme else None
    elif recipe in ("actor", "director", "studio"):
        # A built-in name is independently authored. Arbitrary resolved names stay local.
        vocabulary = {"actor": ACTORS, "director": DIRECTORS, "studio": tuple(s.name for s in STUDIOS)}[recipe]
        person = params.get("company" if recipe == "studio" else "person")
        kind = recipe.capitalize() + " spotlight"
        name = f"{kind} featuring {person}" if person in vocabulary else kind
    elif recipe in ("people", "more_like", "top_picks"):
        name = {"people": "Featured creators", "more_like": "Related titles", "top_picks": "Top picks"}[recipe]
    elif recipe in ("trending", "popular", "upcoming", "new_releases", "rediscovered", "genre_essentials",
                    "crowd_pleasers", "genre_blend", "hidden_gems", "top_rated_decade", "best_of_year",
                    "world_cinema", "anime"):
        try:
            plan = get_recipe(recipe).build(params, RecipeContext(media, today, "US", PreferenceSignals(), lambda _: None))
        except (KeyError, TypeError, ValueError):  # older stored variants may be incomplete
            return None
        name = plan.title if plan else None
    else:
        name = None
    return name if isinstance(name, str) and private.permits(name) else None
