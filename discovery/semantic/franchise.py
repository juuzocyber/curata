"""Franchise identity for shelf diversity (P11.1).

A shelf should not be dominated by one franchise (three *The Roundup* films on a general Korean crime shelf),
but sequels stay recommendable: diversity works through ranking (MMR redundancy) and a soft per-shelf share,
never an exclusion rule. Franchise-focused shelves (a person's or studio's filmography, curated sets) are
exempt.

Identity, in order of trust:
1. the discovery library: Wikidata "part of the series" (P179), "media franchise" (P8345) or "fictional
   universe" (P1434) as published in the library record;
2. a conservative title-stem heuristic for titles without a library record: the part before a subtitle colon
   or a sequel marker, kept only when at least two words or six letters remain ("The Roundup: No Way Out" ->
   "the roundup"; "John Wick: Chapter 2" -> "john wick"; "Alien" and "Aliens" stay different).
"""
from __future__ import annotations

import re
import unicodedata


def anthology(label):
    """A ranked list or a studio's entire filmography says nothing about continuity."""
    return bool(re.search(r"\b(?:greatest|best|top \d+) (?:\w+ ){0,3}(?:films|movies)\b"
                          r"|\b(?:animation|studios?) feature films?$", label, re.I))

# Recipes whose shelves are about a franchise, a person's or studio's body of work, or a curated title set:
# repetition is their point, so no franchise limit applies.
EXEMPT_RECIPES = frozenset({"person_director", "person_actor", "people", "studio", "director", "actor",
                            "curated_set", "collection"})
DEFAULT_SHARE = 2            # titles per franchise before others come first (soft)

_SEQUEL = re.compile(
    r"(\s*[:\-–—]\s.*$)|(\s+(part|chapter|episode|vol\.?|volume|book)\s+([ivx]+|\d+|one|two|three|four|five)\b.*$)"
    r"|(\s+([2-9]|[1-9]\d|ii|iii|iv|v|vi|vii|viii|ix|x)$)", re.I)


def _norm(title: str) -> str:
    t = unicodedata.normalize("NFKD", title)
    t = "".join(ch for ch in t if not unicodedata.combining(ch)).casefold()
    t = t.replace("&", "and").replace("’", "'")
    return re.sub(r"\s+", " ", re.sub(r"[^\w':\-–— ]", " ", t)).strip()


def title_stem(title: str | None) -> str | None:
    if not title:
        return None
    t = _norm(title)
    stem = _SEQUEL.sub("", t).strip(" :-–—")
    if stem == t:
        return None                       # no subtitle or sequel marker: no franchise evidence
    words = stem.split()
    if len(words) >= 2 or len(stem.replace(" ", "")) >= 6:
        return "stem:" + stem
    return None


def franchise_key(library_key: str | None, title: str | None, original_title: str | None = None) -> str | None:
    if library_key:
        return "wd:" + library_key
    return title_stem(title) or title_stem(original_title)


def exempt(recipe_id: str, params) -> bool:
    if recipe_id in EXEMPT_RECIPES:
        return True
    if recipe_id == "composed" and (params.get("keyword_set") or params.get("company")):
        return True                       # curated keyword sets and studio specs
    return bool(params.get("collection"))
