"""P11.9 shelf coherence: a title can match a theme and still be a poor fit for that particular shelf.

"Time Travel Stories" with Loki and Dark beside Doraemon and Regular Show: each matches the keyword, but the shelf
mixes audiences, formats and tones. The original contextual ranking uses a shelf's core (its best
ten titles by the recipe's own ranking) to define the shelf. Titles that differ from that core move down,
so they appear only when nothing closer is available.

* audience: children's and family titles in a shelf whose core has few of them;
* format: animation in a live-action core, or live action in an animation core;
* tone: a comedy in a core that is mostly not comedic (Regular Show beside Dark and Steins;Gate);
* story: with a discovery library, titles whose story vector is far from the core's centroid (more than two
  standard deviations below the core's own similarity), e.g. E.T. in "Reality Is Not What It Seems".

Automatic thematic rows also check the eligible pool for crime, drama or suspense combinations before spending
identity requests. When the verified supply supports the minimum the engine can leave out corroborated children's
or family titles. This is an editorial signal, never an age classification.

Applied only to thematic shelves (themes, concepts, genre and rating angles); Because You Watched, people,
trending and recency shelves keep their own logic. Children's or animated shelves are coherent by construction
(their core is children's or animated), and users whose history is mostly animation keep animated cores.
"""
from __future__ import annotations

from dataclasses import replace

KIDS = frozenset({10762, 10751})
THEMATIC = frozenset({"theme", "concept", "composed", "genre_blend", "hidden_gems", "genre_essentials",
                      "world_cinema", "anime", "top_rated_decade"})
CORE = 10
AUDIENCE_PENALTY = 0.15
FORMAT_PENALTY = 0.08
STORY_PENALTY = 0.10
TONE_PENALTY = 0.08
DRAMA = frozenset({18, 80, 9648, 53, 27})  # drama, crime, mystery, thriller, horror


def dream_fiction(recipe, params):
    """The curated OR query includes 'dream', which also matches real-life aspirations."""
    if recipe != "composed" or not params.get("keyword_set"):
        return False
    from .concept_evidence import premise
    return premise(recipe, params) == "reality_illusion"


def unsupported_format(accepted, seed_genres):
    """Decline a seed when almost all verified matches cross into unsupported animation.

    Caller checks audience interest and the automatic scope. A corroborating provider
    source or a positive relationship from the library counts against abstention.
    """
    if (len(accepted) < 4 or not seed_genres or 16 in seed_genres
            or not KIDS.isdisjoint(seed_genres)):
        return False
    unsupported = sum(16 in s.candidate.genre_ids and s.sources == ("semantic",)
                      and s.components.get("seed_relationship", 0.) <= 0
                      for s, _, _ in accepted)
    return unsupported * 4 >= 3 * len(accepted)


def dramatic(genres) -> bool:
    """Two compatible story cues. Animation, anime origin or a bare Mystery tag tell us too little."""
    return not KIDS.intersection(genres) and 99 not in genres and len(DRAMA.intersection(genres)) >= 2


def family_entertainment(genres) -> bool:
    """Require Kids/Family plus a second cue, including each other."""
    return bool(KIDS.intersection(genres) and
                (KIDS.issubset(genres) or {16, 35, 12, 14, 10759}.intersection(genres)))


def dramatic_pool(candidates, requested) -> bool:
    """Infer a dramatic audience from eligible neighbours, even on a five-title shelf."""
    if requested.intersection(KIDS | {16, 99, 35}):
        return False
    matches = [c for c in candidates if dramatic(c.genre_ids)]
    support, total = len(matches), len(candidates)
    if support >= 3 and support * 2 > total:
        return bool(requested & DRAMA) or support * 3 >= 2 * total
    # In a short focused shelf two crime dramas can agree strongly even
    # with a lighter crossover. Require three cues on each, and agreement
    # among at least two thirds of the non-family majority.
    if not (requested & DRAMA) or support < 2:
        return False
    others = total - sum(family_entertainment(c.genre_ids) for c in candidates)
    return (2 * others > total and 3 * support >= 2 * others
            and sum(len(DRAMA.intersection(c.genre_ids)) >= 3 for c in matches) >= 2)


def adjust(scored: list, recipe_id: str, session=None, media: str = "movie", *, drama=False) -> tuple[list, dict]:
    """Scored candidates with coherence penalties applied, and a summary for provenance."""
    if recipe_id not in THEMATIC or len(scored) <= CORE:
        return scored, {}
    order = sorted(scored, key=lambda s: -s.score)
    core = order[:CORE]
    kids_share = sum(1 for s in core if KIDS & set(s.candidate.genre_ids)) / len(core)
    anim_share = sum(1 for s in core if 16 in s.candidate.genre_ids) / len(core)
    comedy_share = sum(1 for s in core if 35 in s.candidate.genre_ids) / len(core)
    sims, threshold = {}, None
    if session is not None:
        try:
            import numpy as np
            snap = session.snapshot
            vecs = {}
            for s in order[: max(60, CORE * 4)]:
                loc = snap.locate(media, s.candidate.key.tmdb_id)
                if loc is not None and snap.searchable_at(loc):
                    vecs[s.candidate.key] = np.asarray(snap.vector(loc), dtype=np.float32)
            core_vecs = [vecs[s.candidate.key] for s in core if s.candidate.key in vecs]
            if len(core_vecs) >= 6:
                centroid = sum(core_vecs)
                centroid = centroid / max(1e-9, float(np.linalg.norm(centroid)))
                sims = {k: float(np.dot(v, centroid)) for k, v in vecs.items()}
                own = [sims[s.candidate.key] for s in core if s.candidate.key in sims]
                mean = sum(own) / len(own)
                sd = (sum((x - mean) ** 2 for x in own) / len(own)) ** 0.5
                threshold = mean - 2 * max(sd, 0.02)
        except Exception:  # noqa: BLE001 - coherence is advisory; a library problem never blocks a shelf
            sims, threshold = {}, None
    out, moved = [], 0
    for s in scored:
        genres = set(s.candidate.genre_ids)
        penalty = 0.0
        if genres & KIDS and kids_share < 0.3:
            penalty += AUDIENCE_PENALTY
        if 16 in genres and anim_share < 0.3 and not (drama and dramatic(genres)):
            penalty += FORMAT_PENALTY
        elif 16 not in genres and anim_share > 0.7:
            penalty += FORMAT_PENALTY
        if 35 in genres and comedy_share < 0.3:
            penalty += TONE_PENALTY
        sim = sims.get(s.candidate.key)
        if threshold is not None and sim is not None and sim < threshold:
            penalty += STORY_PENALTY
        if penalty:
            moved += 1
            out.append(replace(s, score=s.score - penalty))
        else:
            out.append(s)
    return out, {"kids_core": round(kids_share, 2), "animation_core": round(anim_share, 2),
                 "comedy_core": round(comedy_share, 2), "moved": moved,
                 "story_threshold": round(threshold, 3) if threshold is not None else None}


CONCEPT_DELTA = 0.10     # P11.10: a concept title must be within this cosine of the concept's best library match
CONCEPT_CLOSE = 0.06     # ...and beyond this one it also needs a corroborating Wikidata fact (concepts.EVIDENCE)
_TOP: dict = {}


def concept_floor(accepted: list, concept_key: str, session, media: str, params=None) -> tuple[list, dict]:
    """Keep only titles with meaningful semantic evidence for the advertised concept (P11.10).

    Calibrated on the P11.6/P11.7 blind labels (research/p1110/concept_floor.py): titles within 0.06 of the
    concept's best library match were relevant 75% of the time, 0.06-0.10 about 57%, beyond 0.10 only 40%
    ("The Fall of the House of Usher" in Time Loops). A shelf may come out shorter; it is never padded."""
    from .semantic.concepts import CONCEPTS, EVIDENCE
    c = CONCEPTS.get(concept_key)
    if c is None:
        return accepted, {}
    params = params or {}
    attr = {"lang": params["lang"]} if params.get("lang") else {"anime": True} if params.get("anime") else {}
    kept, info = query_floor(accepted, c.query, session, media, attr, EVIDENCE.get(concept_key, ()))
    if params.get("facet"):
        from .concept_evidence import qualify
        return qualify(kept, session, concept_key, params["facet"], media, info)
    return kept, info


def query_floor(accepted: list, query: str, session, media: str, attr=None, terms=()) -> tuple[list, dict]:
    """The concept evidence floor for any library query (P12: described themes use the same calibration).

    ``attr`` ({"lang": code} or {"anime": True}) makes the best match WITHIN the attribute the reference; ``terms``
    are the Wikidata facts that corroborate a mid-band title (none: the mid band is kept on similarity alone)."""
    try:
        import numpy as np
        if session is None or not query:
            return accepted, {}
        q = session._query_vector(query)
        if q is None:
            return accepted, {}
        snap = session.snapshot
        attr = dict(attr or {})
        memo = (snap.package, snap.version, query, media, tuple(sorted(attr.items())))
        if memo not in _TOP:
            from .semantic.concepts import loc_ok
            hits = query_hits(session, query, media)
            if attr:
                hits = [h for h in hits if loc_ok(snap, (h.shard, h.row), attr)]
            _TOP[memo] = float(hits[0].score) if hits else 0.0
        floor, close = _TOP[memo] - CONCEPT_DELTA, _TOP[memo] - CONCEPT_CLOSE
        kept, dropped, corroborated = [], 0, 0
        for entry in accepted:
            loc = snap.locate(media, entry[0].candidate.key.tmdb_id)
            sim = float(np.dot(snap.vector(loc), q)) if loc is not None and snap.searchable_at(loc) else None
            if sim is not None and sim >= close:
                kept.append(entry)
            elif sim is not None and sim >= floor and (not terms or _supported(snap.record(loc), terms)):
                kept.append(entry)
                corroborated += 1
            else:
                dropped += 1
        return kept, {"floor": round(floor, 3), "dropped": dropped, "corroborated": corroborated}
    except Exception:  # noqa: BLE001 - advisory; a library problem never blocks a shelf
        return accepted, {}


def _supported(record: dict, terms) -> bool:
    facts = record.get("facts") or {}
    text = " ".join(str(v) for k in ("genre", "subject") for v in (facts.get(k) or ())).casefold()
    return any(t in text for t in terms)


FRESH_PENALTY = 0.18     # Title on the previous rotation, half for the one before


def freshness(scored: list, recent: dict) -> tuple[list, int]:
    """Soft title freshness: titles recently shown anywhere on the page move down; strong ones still lead."""
    if not recent:
        return scored, 0
    out, moved = [], 0
    for s in scored:
        w = recent.get(s.candidate.key)
        if w:
            moved += 1
            out.append(replace(s, score=s.score - FRESH_PENALTY * w))
        else:
            out.append(s)
    return out, moved


_SUPPLY: dict = {}
_HITS: dict = {}


def query_hits(session, query: str, media: str):
    """One deep library search per query text and media type, shared by supply checks, evidence floors and the
    shelf's own pool (P11.10 for concepts; P12 keys it by text so described themes share it)."""
    snap = session.snapshot
    memo = (snap.package, snap.version, query, media)
    if memo not in _HITS:
        q = session._query_vector(query)
        _HITS[memo] = snap.search(q, 1500, media=media) if q is not None else []
        if len(_HITS) > 256:
            _HITS.pop(next(iter(_HITS)))
    return _HITS[memo]


TITLE_LIFT = 0.30        # P12.3: a creative title must describe the shelf's titles this much better than its peers
TITLE_CONTENT = 30       # titles compared (the shelf's own, or the description's best library matches)
_BACKGROUND: dict = {}


def _background(session, media: str, attr: dict):
    """A fixed random sample of library titles with the same attribute (language or anime), per library version."""
    import random
    import numpy as np
    from .semantic.concepts import loc_ok
    snap = session.snapshot
    attr = {k: v for k, v in (attr or {}).items() if k in ("lang", "anime") and v}
    memo = (snap.package, snap.version, media, tuple(sorted(attr.items())))
    if memo not in _BACKGROUND:
        locs = []
        for si, sh in enumerate(snap.shards):
            with sh.lock:
                rows = [r for (r,) in sh.db.execute("SELECT row FROM titles WHERE media=?", (0 if media == "movie" else 1,))]
            locs += [(si, r) for r in rows]
        pool = [loc for loc in locs if snap.searchable_at(loc) and (not attr or loc_ok(snap, loc, attr))]
        sample = random.Random(f"{snap.package}|{snap.version}|{media}|{sorted(attr.items())}").sample(
            pool, min(2000, len(pool)))
        _BACKGROUND[memo] = np.stack([snap.vector(loc) for loc in sample]) if len(sample) >= 50 else None
        if len(_BACKGROUND) > 32:
            _BACKGROUND.pop(next(iter(_BACKGROUND)))
    return _BACKGROUND[memo]


def title_lift(session, title: str, query: str, media: str, attr=None, keys=None) -> float | None:
    """How much better ``title`` describes a shelf's titles than other library titles of the same language or
    format, relative to the shelf's own description (P12.3; calibrated in research/p12/title_lift.py: hand-labelled
    apt titles median ~0.6, misleading ~0.0, threshold TITLE_LIFT keeps nearly every misleading title out).

    ``keys``: the shelf's chosen MediaKeys (final check); otherwise the description's best library matches stand in
    for the content (validation, before any TMDB request). None when the library cannot answer."""
    try:
        import numpy as np
        snap = session.snapshot
        if keys is not None:
            locs = [snap.locate(media, k.tmdb_id) for k in list(keys)[:TITLE_CONTENT]]
            locs = [loc for loc in locs if loc is not None and snap.searchable_at(loc)]
        else:
            from .semantic.concepts import loc_ok
            hits = query_hits(session, query, media)
            if attr:
                hits = [h for h in hits if loc_ok(snap, (h.shard, h.row), attr)]
            locs = [(h.shard, h.row) for h in hits[:TITLE_CONTENT]]
        if len(locs) < 5:
            return None
        bg = _background(session, media, attr or {})
        t, q = session._query_vector(title), session._query_vector(query)
        if bg is None or t is None or q is None:
            return None
        content = np.stack([snap.vector(loc) for loc in locs])
        base = float(np.mean(content @ q) - np.mean(bg @ q))
        if base <= 1e-6:
            return None
        return float(np.mean(content @ t) - np.mean(bg @ t)) / base
    except Exception:  # noqa: BLE001 - advisory: no answer means the strict wording rule applies
        return None


def concept_hits(session, concept_key: str, media: str):
    from .semantic.concepts import CONCEPTS
    return query_hits(session, CONCEPTS[concept_key].query, media)


def prefetch(session, concept_keys, media: str) -> None:
    """Fill the search cache for several concepts in one pass over the library (search_many)."""
    try:
        from .semantic.concepts import CONCEPTS
        snap = session.snapshot
        queries = [CONCEPTS[k].query for k in dict.fromkeys(concept_keys)]
        missing = [q for q in queries if (snap.package, snap.version, q, media) not in _HITS]
        vectors = [(q, session._query_vector(q)) for q in missing]
        vectors = [(q, v) for q, v in vectors if v is not None]
        if not vectors or not hasattr(snap, "search_many"):
            return
        for (q, _v), hits in zip(vectors, snap.search_many([v for _q, v in vectors], 1500, media=media)):
            _HITS[(snap.package, snap.version, q, media)] = hits
    except Exception:  # noqa: BLE001 - a prefetch is only an optimisation
        return


def concept_supply(session, concept_key: str, media: str, attr: dict) -> int:
    """Library titles that pass the concept's evidence floor and agree with the attribute (P11.10; library only,
    no TMDB). Hidden gems and the modern era are decided by TMDB metadata, so they count the concept's own supply."""
    from .semantic.concepts import CONCEPTS
    c = CONCEPTS.get(concept_key)
    return query_supply(session, c.query, media, attr) if c is not None else 0


def query_supply(session, query: str, media: str, attr: dict) -> int:
    try:
        from .semantic.concepts import loc_ok
        snap = session.snapshot
        attr = {k: v for k, v in (attr or {}).items() if k in ("lang", "anime", "years") and v}
        memo = (snap.package, snap.version, query, media, tuple(sorted(attr.items())))
        if memo in _SUPPLY:
            return _SUPPLY[memo]
        hits = query_hits(session, query, media)
        keep = [h for h in hits if loc_ok(snap, (h.shard, h.row), attr)] if attr else hits
        top = keep[0].score if keep else 0.0
        _SUPPLY[memo] = sum(1 for h in keep if h.score >= top - CONCEPT_DELTA) if keep else 0
        return _SUPPLY[memo]
    except Exception:  # noqa: BLE001
        return 0
