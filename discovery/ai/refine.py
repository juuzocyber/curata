"""Feasibility refinement of AI themes (P12.6), deterministic and free.

P12.5: AI composed genre + keyword + place + decade themes that matched too few titles ("Corruption Thrillers from
the 2010s": 1 of 20; five-facet compositions filled 47% on average). The concept was usually fine; the restrictions
the model added on its own (a decade, a country) were not needed. Each AI theme therefore carries refined variants
right behind it, removing AI-inferred restrictions one at a time, era first, then place, and keeping:

* the concept (keywords, description, genres);
* every explicit restriction: the shelf's and group's constraints and anything the owner wrote;
* a truthful name: the AI's own name with the removed words taken out (titles.best_repair), else a generated one.

The engine tries a variant only when the theme before it came up short (engine: thin AI shelves are held while their
refinements are tried; the fullest is kept), so a theme that fills is never changed. AI-written refinement with
retrieval feedback is a separate, bounded request (ai.curator.refine_request).
"""
from __future__ import annotations

from datetime import date
from typing import Any, Mapping

from ..model import MediaType

ERA = ("year_from", "year_to")
PLACE = ("language", "country")


def _locked(constraints) -> set[str]:
    out = set()
    if constraints is None:
        return out
    for name in ("year_from", "year_to", "language", "country"):
        if getattr(constraints, name, None):
            out.add(name)
    return out


def variants(theme: Mapping[str, Any], media: MediaType, constraints, today: date) -> list[dict[str, Any]]:
    """Refined theme dicts (the planner's stored form) to try after ``theme``, in order."""
    recipe, params = theme.get("recipe"), dict(theme.get("params") or {})
    locked = _locked(constraints)
    out: list[dict[str, Any]] = []
    if recipe == "composed":
        from ..composed import canonical
        from .titles import best_repair, check_title, natural_title
        anime = params.get("language") == "ja" and 16 in (params.get("genres_all") or ())
        steps: list[tuple[str, tuple[str, ...]]] = []
        if any(params.get(k) for k in ERA) and not (locked & set(ERA)):
            steps.append(("era", ERA))
        if any(params.get(k) for k in PLACE) and not (locked & set(PLACE)) and not anime and params.get("keywords_any"):
            steps.append(("place", PLACE))          # a place is the concept itself unless a keyword carries it
        current, removed = dict(params), []
        for label, keys in steps:
            current = {k: v for k, v in current.items() if k not in keys}
            removed.append(label)
            spec = canonical({k: v for k, v in current.items() if k not in ("title", "refined")})
            if not any(spec.get(k) for k in ("genres_all", "genres_any", "keywords_any", "company", "language",
                                             "country")):
                break
            title, source = natural_title(spec, media, today), "generated"
            original = str(theme.get("title") or params.get("title") or "")
            if original and not check_title(original, spec, media, today):
                title, source = original, "ai"              # still true without the removed restriction
            elif original:
                better, outcome, _removed = best_repair(original, spec, media, today)
                if outcome == "repaired":
                    title, source = better, "ai"
            spec["title"] = title
            spec["refined"] = "+".join(removed)
            out.append(_entry(theme, spec, title, source, removed))
    elif recipe == "described":
        from ..semantic.described import _title
        from .titles import described_title_problems
        steps = []
        if (params.get("date_min") or params.get("date_max")) and not (locked & set(ERA)):
            steps.append(("era", ("date_min", "date_max")))
        if params.get("lang") and not params.get("anime") and not (locked & {"language"}):
            steps.append(("place", ("lang", "languages_none")))
        current, removed = dict(params), []
        for label, keys in steps:
            current = {k: v for k, v in current.items() if k not in keys}
            removed.append(label)
            spec = {k: v for k, v in current.items() if k not in ("title", "refined")}
            original = str(theme.get("title") or params.get("title") or "")
            if original and not described_title_problems(original, spec, media, today):
                title, source = original, "ai"
            else:
                title, source = _title(str(spec.get("q", "")), media, spec), "generated"
            if not title:
                break
            spec["title"] = title
            spec["refined"] = "+".join(removed)
            out.append(_entry(theme, spec, title, source, removed))
    return out


def _entry(theme, params, title, source, removed) -> dict[str, Any]:
    return {"recipe": theme["recipe"], "params": params, "title": title, "title_source": source,
            "rationale": theme.get("rationale", ""), "refined_from": theme.get("title") or theme["params"].get("title"),
            "notes": [*theme.get("notes", ()), f"refined: {' and '.join(removed)} removed (AI-inferred, too few titles)"]}
