"""Homepage-wide composition rules for AI-chosen themes (P12.6).

P12.5 (P12_5_BENCHMARK.md, research/p12/diagnose_p125.py) found that AI themes, planned group by group and checked
only against exact repeats, put the same concept on a page twice ("Kidnapping Thrillers" in For You, "Kidnapping
Thrillers of the 2010s" in Discover, sharing seven titles), one language on most shelves (Korean on 3-5 of 8) and the
same seed or person twice. The strategist's own rules (P7.11-P11.10) already prevent this for Standard shelves; this
module applies the same intent to AI alternatives, against everything already on the page in any group:

* **same concept**: the same subject once the decade, rating angle, place and media type are set aside, when that
  subject is specific (a keyword, concept or description) or two plain genre lists of the same genres;
* **same person or seed**: one spotlight or "Because You Watched" per person or title on a page;
* **near-duplicate names**: two names the library's own query model reads as nearly the same (>= 0.85), which also
  catches a described theme restating another shelf;
* **concentration**: at most PLACE_GROUP_CAP shelves on one language or country in a group and PLACE_PAGE_CAP on the
  page, and the same caps for the anime format, unless the group itself is scoped to that place or format.

Conflicting AI alternatives are not dropped: they move behind the Standard alternatives, so a page repeats itself
only when nothing else fills. Owner-written instructions are never held back (they are explicit requests).
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, Mapping, Sequence

from ..model import MediaType
from ..strategist import subject

PLACE_GROUP_CAP = 2
PLACE_PAGE_CAP = 2          # P12.6 replay: 3 still left 0.39 repeats per page (Standard: 0.03)
ANIME_GROUP_CAP = 2
ANIME_PAGE_CAP = 3
NAME_DUPLICATE = 0.85
DESCRIPTION_DUPLICATE = 0.78   # P12.7: any comparison involving a description theme (calibrated on P12.6 pages:
                               # 0.80-0.91 restated one concept, 0.68 and below were different shelves)
PEOPLE = ("director", "actor", "person", "people")


def _subject(recipe_id: str, params: Mapping[str, Any]) -> frozenset[str]:
    about = set(subject(recipe_id, params))
    if recipe_id == "described":
        if params.get("lang") and not params.get("anime"):
            about.add(f"lang:{params['lang']}")
        about.add("desc")
    return frozenset(about)


def core(recipe_id: str, params: Mapping[str, Any]) -> frozenset[str] | None:
    """The subject without place, era, rating angle or media type (None when a shelf has no fixed subject)."""
    about = frozenset(x for x in _subject(recipe_id, params) if not x.startswith(("lang:", "country:")))
    return about or None


def specific(about: frozenset[str] | None) -> bool:
    return bool(about) and any(x.startswith("kw:") or x == "desc" for x in about)


def anime_format(recipe_id: str, params: Mapping[str, Any]) -> bool:
    genres = set(params.get("genres_all") or ()) | set(params.get("genres_any") or ())
    language = params.get("language") or params.get("lang")
    return bool(recipe_id == "anime" or params.get("anime") or (language == "ja" and 16 in genres)
                or (recipe_id == "concept" and str(params.get("concept", "")).startswith("anime")))


def places(recipe_id: str, params: Mapping[str, Any]) -> set[str]:
    return {x for x in _subject(recipe_id, params) if x.startswith(("lang:", "country:"))}


def same_concept(a: tuple[str, Mapping[str, Any]], b: tuple[str, Mapping[str, Any]], narrow: bool = False) -> bool:
    """Same subject once era, rating angle, place and media are set aside. Specific subjects (keywords, concepts)
    match when one contains the other; plain genre lists when identical. Descriptions
    are compared by name (near-duplicate check), not by facets."""
    ca, cb = core(*a), core(*b)
    if not ca or not cb or "desc" in ca or "desc" in cb:
        return False
    if specific(ca) or specific(cb):
        return specific(ca) and specific(cb) and (ca <= cb or cb <= ca)
    # the same genre list, whatever its decade, angle or medium; inside a group the owner narrowed to one subject
    # ("Korean crime, please"), varying era and angle is the point (P8), so only specific subjects count there
    return ca == cb and not narrow


def _person(recipe_id: str, params: Mapping[str, Any]) -> frozenset[str]:
    """Every identifier of the shelf's person (an AI theme names them; a resolved row also has the TMDB id)."""
    if recipe_id in PEOPLE or params.get("person_id") or params.get("person"):
        return frozenset(x for x in (f"id:{params['person_id']}" if params.get("person_id") else None,
                                     " ".join(str(params.get("person") or "").casefold().split()) or None) if x)
    return frozenset()


def _seed(recipe_id: str, params: Mapping[str, Any]) -> str | None:
    if recipe_id == "more_like":
        return str(params.get("seed") or params.get("seed_title") or "").casefold() or None
    return None


def page_conflict(recipe_id: str, params: Mapping[str, Any], media: MediaType, title: str | None,
                  page: Sequence[tuple[str, Mapping[str, Any], MediaType, str, str]], group: str, *,
                  scope_places: Iterable[str] = (), scope_anime: bool = False, narrow: bool = False,
                  embed: Callable[[str], Any] | None = None) -> str | None:
    """Why this AI alternative should wait behind the Standard alternatives, or None.

    ``page``: (recipe, params, media type, group, title) of every row already on the homepage (all groups)."""
    person, seed = _person(recipe_id, params), _seed(recipe_id, params)
    mine = places(recipe_id, params)
    scoped = set(scope_places)
    for other_recipe, other_params, _m, other_group, other_title in page:
        if same_concept((recipe_id, params), (other_recipe, other_params), narrow and other_group == group):
            return f"same concept as “{other_title}”"
        if person and person & _person(other_recipe, other_params):
            return f"same person as “{other_title}”"
        if seed and seed == _seed(other_recipe, other_params):
            return f"same seed as “{other_title}”"
    for place in mine - scoped:
        in_group = sum(1 for r, p, _m, g, _t in page if g == group and place in places(r, p))
        on_page = sum(1 for r, p, _m, _g, _t in page if place in places(r, p))
        if in_group >= PLACE_GROUP_CAP or on_page >= PLACE_PAGE_CAP:
            return f"{place} already on {on_page} shelves"
    if anime_format(recipe_id, params) and not scope_anime:
        in_group = sum(1 for r, p, _m, g, _t in page if g == group and anime_format(r, p))
        on_page = sum(1 for r, p, _m, _g, _t in page if anime_format(r, p))
        if in_group >= ANIME_GROUP_CAP or on_page >= ANIME_PAGE_CAP:
            return f"anime already on {on_page} shelves"
    if embed is not None and (title or params.get("q")):
        mine = [(embed(title), False)] if title else []
        if params.get("q"):
            mine.append((embed(str(params["q"])), True))
        for _r, other_params, _m, _g, other_title in page:
            others = [(embed(other_title), False)] if other_title else []
            if other_params.get("q"):
                others.append((embed(str(other_params["q"])), True))
            for mv, m_desc in mine:
                for ov, o_desc in others:
                    if mv is None or ov is None:
                        continue
                    limit = DESCRIPTION_DUPLICATE if (m_desc or o_desc) else NAME_DUPLICATE
                    if float((mv * ov).sum()) >= limit:
                        return (f"the same idea as “{other_title}”" if (m_desc or o_desc)
                                else f"nearly the same name as “{other_title}”")
    return None


def requested_scope(*instructions: str | None) -> tuple[set[str], bool]:
    """Languages or countries, and the anime format, an owner names in a written instruction ("Korean crime,
    please"): requested, so not limited by the concentration caps."""
    import re
    from .. import vocab
    text = " ".join(t for t in instructions if t).casefold()
    if not text:
        return set(), False
    out = set()
    for code, adjective in vocab.LANGUAGE_ADJ.items():
        word = adjective.replace("-Language", "").casefold()
        if re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", text):
            out.add(f"lang:{code}")
    for code, adjective in vocab.COUNTRY_ADJ.items():
        if re.search(rf"(?<![a-z]){re.escape(adjective.casefold())}(?![a-z])", text):
            out.add(f"country:{code}")
    return out, bool(re.search(r"(?<![a-z])anime(?![a-z])", text))


def embedder(session) -> Callable[[str], Any] | None:
    """Title -> unit vector with the library's own query model (memoised per session), or None without a library."""
    if session is None:
        return None
    cache: dict[str, Any] = {}

    def embed(text: str):
        key = " ".join(str(text or "").casefold().split())
        if not key:
            return None
        if key not in cache:
            try:
                cache[key] = session._query_vector(key)
            except Exception:  # noqa: BLE001 - a missing model only removes this check
                cache[key] = None
        return cache[key]
    return embed
