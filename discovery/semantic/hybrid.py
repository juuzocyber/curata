"""Hybrid retrieval: semantic sources next to TMDB sources, chosen by what a shelf is for (P11.1).

Shelf purpose decides the sources (``POLICY``):

* Because You Watched (``more_like``): TMDB recommendations + similar (accepted) + semantic neighbours of the
  seed's story. Reciprocal-rank fusion in ranking.score() combines them; agreement ranks highest.
* Personal picks (``top_picks``): neighbours of the strongest seeds, lightly weighted.
* Hidden gems: neighbours of the viewer's taste (seed centroid), still under the gems vote/rating/age rules.
* Curated keyword themes (``theme``): the theme's description as a query; the TMDB keyword stays the anchor,
  semantic titles must still satisfy the theme's genre rules.
* Concept shelves (``concept``) and composed specs carrying a ``concept`` text: semantic retrieval is the
  defining evidence; genres, language and vote/rating floors stay hard filters.
* Trending, popular, new and upcoming releases, people, studios, eras, genre essentials: no semantic source.
  Popularity and verified credits are what those shelves claim.

A semantic candidate is a TMDB title found through the library's Wikidata TMDB identifier, then *hydrated* from
TMDB (details, cached 30 days, bounded per shelf) so it passes exactly the same filters, identity verification,
watched exclusions and ranking as any other title. A library record whose TMDB year disagrees with Wikidata by
more than a year is treated as a mismatched identity and dropped.

Nothing here is required: no library, an unreadable library, a missing model or an unindexed seed all leave
the shelf to the deterministic sources.
"""
from __future__ import annotations

import contextvars
import math
import time
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Iterable, Mapping, Sequence

from ..model import Candidate, MediaKey, MediaType, SourceHit
from ..tmdb import Pool, SourceQuery, _LIST_FIELDS, candidate_from
from .concepts import CONCEPTS
from .franchise import DEFAULT_SHARE, exempt, franchise_key

CURRENT: contextvars.ContextVar["SemanticSession | None"] = contextvars.ContextVar("curata_semantic", default=None)

# recipe -> (mode, weight). Weight is the source's RRF weight next to TMDB's (recommendations 1.0, similar 0.5).
# BYW and personal picks: a light supplement (P11.1 sweep, P11_BENCHMARK2.md: 0.9 and 0.5 diluted TMDB's
# recommendations in the top 10; 0.3 kept top-10 relevance and improved positions 31-50).
POLICY: dict[str, tuple[str, float]] = {
    "more_like": ("seed", 0.3),
    "top_picks": ("seeds", 0.3),
    "hidden_gems": ("taste", 0.6),
    "theme": ("text", 0.6),
    "composed": ("text", 1.0),       # only with a ``concept`` text
}
LABEL = "semantic"
HYDRATE_PER_POOL = 60          # uncached TMDB detail requests one semantic pool may spend (online)
YEAR_TOLERANCE = 1


def current() -> "SemanticSession | None":
    return CURRENT.get()


def trim_details(data: Mapping[str, Any]) -> dict[str, Any]:
    """A TMDB details response reduced to the list-item fields candidates are built from."""
    out = {k: data[k] for k in _LIST_FIELDS if k in data and data[k] not in (None, "")}
    out["genre_ids"] = [int(g["id"]) for g in data.get("genres") or [] if isinstance(g, dict) and "id" in g]
    if not out.get("origin_country"):
        out["origin_country"] = [c["iso_3166_1"] for c in data.get("production_countries") or []
                                 if isinstance(c, dict) and c.get("iso_3166_1")]
    out["art"] = bool(data.get("poster_path"))
    return out


@dataclass
class Stats:
    pools: int = 0
    neighbours: int = 0
    hydrated_cache: int = 0
    hydrated_network: int = 0
    not_hydrated: int = 0
    excluded_before_network: int = 0
    identity_mismatch: int = 0
    unindexed_seeds: int = 0
    encoder_errors: int = 0
    seconds: float = 0.0

    def to_json(self) -> dict[str, Any]:
        return {k: (round(v, 3) if isinstance(v, float) else v) for k, v in self.__dict__.items()}


@dataclass
class SemanticSession:
    """One consistent library version for the duration of a preview, refresh or generation."""
    snapshot: Any                                   # library.Snapshot
    encoder_factory: Any = None                     # () -> Encoder | None (lazy; text queries only)
    query_store: Any = None                         # persistent text -> vector cache (get/put); see runtime
    hydrate_limit: int = HYDRATE_PER_POOL
    stats: Stats = field(default_factory=Stats)
    _encoder: Any = None
    _encoder_failed: bool = False
    _qcache: dict = field(default_factory=dict)
    _franchise: dict = field(default_factory=dict)
    _interest_memo: tuple | None = field(default=None, init=False, repr=False, compare=False)

    # ---------------------------------------------------------------- plan augmentation

    def augment(self, recipe_id: str, params: Mapping[str, Any], plan, media_type: MediaType, signals, size: int):
        mode_weight = POLICY.get(recipe_id)
        if mode_weight is None or plan is None:
            return plan
        mode, weight = mode_weight
        k = max(60, min(200, 3 * max(size, 10)))
        extra: list[SourceQuery] = []
        required = None
        if mode == "seed" and params.get("seed"):
            extra.append(SourceQuery("semantic", media_type, params=(("mode", "seed"), ("k", str(k))),
                                     subject=MediaKey.parse(params["seed"]).tmdb_id, weight=weight, label=LABEL))
        elif mode == "seed" and plan.exclude:
            seed = next(iter(plan.exclude))     # curated seed resolved by name: the plan excludes it
            extra.append(SourceQuery("semantic", media_type, params=(("mode", "seed"), ("k", str(k))),
                                     subject=seed.tmdb_id, weight=weight, label=LABEL))
        elif mode == "seeds" and signals is not None and not signals.empty:
            seeds = sorted((s for s in signals.seeds if s.key.media_type is media_type),
                           key=lambda s: (-s.weight, str(s.key)))[:3]
            for s in seeds:
                extra.append(SourceQuery("semantic", media_type, params=(("mode", "seed"), ("k", str(k // 2))),
                                         subject=s.key.tmdb_id, weight=weight, label=f"{LABEL}:{s.key.tmdb_id}"))
        elif mode == "taste" and signals is not None and not signals.empty:
            seeds = sorted((s for s in signals.seeds if s.key.media_type is media_type),
                           key=lambda s: (-s.weight, str(s.key)))[:8]
            if seeds:
                spec = ",".join(f"{s.key.tmdb_id}:{s.weight:.3f}" for s in seeds)
                extra.append(SourceQuery("semantic", media_type, params=(("mode", "taste"), ("k", str(k)),
                                                                         ("seeds", spec)),
                                         weight=weight, label=LABEL))
        elif mode == "text":
            text = self._text_for(recipe_id, params, media_type)
            if text:
                extra.append(SourceQuery("semantic", media_type, params=(("mode", "text"), ("k", str(k)),
                                                                         ("q", text)),
                                         weight=weight, label=LABEL))
                if recipe_id == "composed":
                    required = frozenset({LABEL})        # the concept is the claim: semantic evidence required
                elif plan.required_labels:
                    required = plan.required_labels | {LABEL}
        if not extra:
            return plan
        changes: dict[str, Any] = {"sources": tuple(plan.sources) + tuple(extra),
                                   "explanation": plan.explanation + f" Semantic source ({mode}, weight {weight})."}
        if required is not None:
            changes["required_labels"] = required
        return replace(plan, **changes)

    @staticmethod
    def _text_for(recipe_id: str, params: Mapping[str, Any], m: MediaType) -> str | None:
        if recipe_id == "concept":
            c = CONCEPTS.get(params.get("concept", ""))
            return c.query if c else None
        if recipe_id == "composed":
            return str(params["concept"]) if params.get("concept") else None
        if recipe_id == "theme":
            from ..recipes import THEMES
            t = THEMES.get(params.get("theme", ""))
            if t is None:
                return None
            return f"{t.title.lower()}: stories about {t.keyword}" + (
                f", {', '.join(t.support)}" if t.support else "")
        return None

    # ---------------------------------------------------------------- pools

    def wrap(self, provider):
        return _HybridProvider(provider, self)

    def pool(self, query: SourceQuery, today: date, provider, cancel=None, *, excluded=frozenset()) -> Pool:
        t0 = time.perf_counter()
        self.stats.pools += 1
        p = dict(query.params)
        k = int(p.get("k", 100))
        media = "movie" if query.media_type is MediaType.MOVIE else "tv"
        snap = self.snapshot
        hits = []
        exclude = []
        vector = None
        if p.get("mode") == "seed":
            loc = snap.locate(media, int(query.subject))
            if loc is None or not snap.searchable_at(loc):
                self.stats.unindexed_seeds += 1
            else:
                vector, exclude = snap.vector(loc), [loc]
        elif p.get("mode") == "taste":
            import numpy as np
            acc, used = None, []
            for part in str(p.get("seeds", "")).split(","):
                tid, _, w = part.partition(":")
                loc = snap.locate(media, int(tid)) if tid.isdigit() else None
                if loc is None or not snap.searchable_at(loc):
                    continue
                v = snap.vector(loc) * float(w or 1.0)
                acc = v if acc is None else acc + v
                used.append(loc)
            if acc is not None:
                vector = acc / max(1e-9, float(np.linalg.norm(acc)))
                exclude = used
        elif p.get("mode") == "text":
            vector = self._query_vector(str(p.get("q", "")))
        cached = None
        if vector is not None and p.get("mode") == "text" and not exclude:
            # P11.10: a concept's (P12: any text query's) deep search may already be cached (coherence.query_hits)
            from ..coherence import _HITS
            cached = _HITS.get((snap.package, snap.version, str(p.get("q", "")), media))
        attr = _prefilter(p)
        if cached is not None and attr:
            from .concepts import loc_ok
            hits = [h for h in cached if loc_ok(snap, (h.shard, h.row), attr)][:k]
        elif cached is not None:
            hits = list(cached[:k])
        elif vector is not None and attr:
            # P11.10: a compositional concept ("Korean ...", "... Anime") searches deeper and keeps only hits whose
            # library facts agree, so the hydration budget is spent on plausible titles (P12: release years too)
            from .concepts import loc_ok
            deep = snap.search(vector, min(1500, k * 8), media=media, exclude=exclude)
            hits = [h for h in deep if loc_ok(snap, (h.shard, h.row), attr)][:k]
        elif vector is not None:
            from ..review_policy import variant
            if p.get("mode") == "seed" and variant() in {"deep", "combined"} and provider.offline:
                from ..narrative import directions
                deep = snap.search(vector, k + 150, media=media, exclude=exclude)
                facts = snap.record(exclude[0]).get("facts") or {}
                cues = directions(facts)
                hits = list(deep[:k])
                for hit in deep[k:]:
                    detail = snap.record((hit.shard, hit.row)).get("facts") or {}
                    if (directions(detail) & cues or any(set(facts.get(f, ())) & set(detail.get(f, ()))
                                                         for f in ("based_on", "subject", "director", "creator"))):
                        hits.append(hit)
                        if len(hits) >= k + 32:
                            break
            else:
                hits = snap.search(vector, k, media=media, exclude=exclude)
        self.stats.neighbours += len(hits)
        items, evidence = self._hydrate(hits, query, provider, cancel,
                                        limit=min(max(self.hydrate_limit, k // 2), 120), excluded=excluded)
        self.stats.seconds += time.perf_counter() - t0
        return Pool(query, tuple(items), 1, True, "semantic", 0.0, 1,
                    source_positions=tuple(evidence[c.key][0] for c in items))

    def _query_vector(self, text: str):
        if not text:
            return None
        if text in self._qcache:
            return self._qcache[text]
        if self.query_store is not None:
            v = self.query_store.get(text)
            if v is not None:                       # known text: the query model is not loaded at all
                self._qcache[text] = v
                return v
        enc = self.encoder()
        if enc is None:
            return None
        try:
            v = enc.query(text)
        except Exception:  # noqa: BLE001 - a failing model only removes the semantic source
            self.stats.encoder_errors += 1
            return None
        self._qcache[text] = v
        if self.query_store is not None:
            self.query_store.put(text, v)
        return v

    def encoder(self):
        if self._encoder is None and not self._encoder_failed and self.encoder_factory is not None:
            try:
                self._encoder = self.encoder_factory()
            except Exception:  # noqa: BLE001
                self._encoder = None
            self._encoder_failed = self._encoder is None
        return self._encoder

    def _hydrate(self, hits, query: SourceQuery, provider, cancel, limit: int = HYDRATE_PER_POOL,
                 *, excluded=frozenset()
                 ) -> tuple[list[Candidate], dict]:
        client = getattr(provider, "client", None)
        items: list[Candidate] = []
        evidence: dict[MediaKey, tuple[int, float]] = {}
        if client is None:
            return items, evidence
        budget = getattr(client, "budget", None)
        if budget and budget.shared and budget.remaining is not None:
            # Leave room for the normal identity resolver, including reverse checks. All cache hits
            # remain eligible, even after the network allowance for this source has run out.
            cap = 18 if dict(query.params).get("mode") == "seed" else 12
            limit = min(limit, cap, max(0, budget.remaining - budget.verify_reserve))
        spent = 0
        snap = self.snapshot
        m = query.media_type
        for rank, h in _hydration_order(snap, hits):
            loc = (h.shard, h.row)
            media, tid = snap.key_of(loc)
            if tid < 1 or media != m.tmdb_path or MediaKey(m, tid) in evidence:
                continue
            path = f"/{m.tmdb_path}/{tid}"
            data = None
            for attempt in ("cache", "network"):
                if attempt == "network" and (client.offline or spent >= limit):
                    break
                try:
                    if attempt == "cache":
                        cached = client.store.cache_get(client.cache_key(path, {"language": client.language}),
                                                        client.clock.time())
                        if cached is None:
                            continue
                        data = cached[0]
                        self.stats.hydrated_cache += 1
                    else:
                        # Keep raw positions and cache hits. A miss that cannot possibly
                        # pass this slot's hard filter should not consume a request.
                        if MediaKey(m, tid) in excluded:
                            self.stats.excluded_before_network += 1
                            break
                        spent += 1
                        data = client.candidate_details(MediaKey(m, tid), trim_details, cancel)
                        self.stats.hydrated_network += 1
                    break
                except Exception as error:  # noqa: BLE001 - provider stops (budget, auth, cancel) propagate
                    if type(error).__name__ in ("AuthError", "BudgetExhausted", "CircuitOpen", "Cancelled"):
                        raise
                    data = None
                    break
            if data is None:
                self.stats.not_hydrated += 1
                continue
            c = candidate_from(data, m)
            if c is None or c.key.tmdb_id != tid:
                continue
            year = snap.year_of(loc)
            if year and c.year and abs(c.year - year) > YEAR_TOLERANCE:
                self.stats.identity_mismatch += 1
                continue
            items.append(c)
            evidence[c.key] = (rank, h.score)
            fr = snap.franchise_of(loc)
            if fr:
                self._franchise[c.key] = fr
        return items, evidence

    # ---------------------------------------------------------------- ranking helpers

    def franchise_of(self, key: MediaKey) -> str | None:
        if key in self._franchise:
            return self._franchise[key]
        loc = self.snapshot.locate("movie" if key.media_type is MediaType.MOVIE else "tv", key.tmdb_id)
        fr = self.snapshot.franchise_of(loc) if loc else None
        self._franchise[key] = fr
        return fr

    def diagnostics(self) -> dict[str, Any]:
        return {"library": self.snapshot.version, "package": self.snapshot.package, **self.stats.to_json()}


class _HybridProvider:
    """TMDBProvider stand-in that answers ``semantic`` sources from the library and delegates the rest."""

    def __init__(self, inner, session: SemanticSession, excluded=frozenset()) -> None:
        self.inner, self.session, self.excluded = inner, session, excluded

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def pool(self, query: SourceQuery, today: date, cancel=None) -> Pool:
        if query.kind == "semantic":
            return self.session.pool(query, today, self.inner, cancel, excluded=self.excluded)
        return self.inner.pool(query, today, cancel)


def for_shelf(provider, excluded: frozenset[MediaKey]):
    """Share the session without persisting exclusions or adding them to a provider query."""
    if isinstance(provider, _HybridProvider) and excluded:
        return _HybridProvider(provider.inner, provider.session, excluded)
    return provider


# ---------------------------------------------------------------- franchise map (also without a library)

def _prefilter(p: Mapping[str, Any]) -> dict[str, Any]:
    """Library-side prefilter of a text pool: ``only`` (lang:xx or anime) and ``years`` ("1990-1999", "2000-")."""
    attr: dict[str, Any] = {}
    only = str(p.get("only") or "")
    if only.startswith("lang:"):
        attr["lang"] = only.split(":", 1)[1]
    elif only == "anime":
        attr["anime"] = True
    years = str(p.get("years") or "")
    if years:
        low, _sep, high = years.partition("-")
        attr["years"] = (int(low) if low.isdigit() else None, int(high) if high.isdigit() else None)
    return attr


def franchise_map(candidates: Iterable[Candidate], session: SemanticSession | None) -> dict[MediaKey, str]:
    """Franchise key per candidate. A title without a subtitle joins a franchise only when another candidate's
    subtitle stem is exactly its name ("The Roundup" beside "The Roundup: Punishment")."""
    from .franchise import _norm
    out: dict[MediaKey, str] = {}
    bare: dict[MediaKey, str] = {}
    for c in candidates:
        lib = session.franchise_of(c.key) if session is not None else None
        key = franchise_key(lib, c.title, c.original_title)
        if key:
            out[c.key] = key
        else:
            bare[c.key] = "stem:" + _norm(c.title).strip(" :-–—")
    stems = set(out.values())
    for k, name in bare.items():
        if name in stems:
            out[k] = name
    return out


def franchise_limit(recipe_id: str, params: Mapping[str, Any]) -> int | None:
    return None if exempt(recipe_id, params) else DEFAULT_SHARE


# ---------------------------------------------------------------- evidence-based stopping (P11.1)

TAIL_RECIPES = frozenset({"more_like", "theme", "concept", "composed", "top_picks"})


def _family(label: str) -> str:
    base = label.split(":", 1)[0]
    return "discover" if base.startswith(("discover", "core", "support")) else base


def tail_evidence(scored, hits: Mapping[MediaKey, Sequence[SourceHit]]) -> dict[str, object]:
    """Only neighbours of this specific recipe can corroborate its own tail."""
    families = {_family(x) for x in scored.sources}
    rank = min((h.position for h in hits.get(scored.candidate.key, ()) if _family(h.source) == LABEL), default=None)
    return {"families": len(families), "semantic_rank": rank, "sources": sorted(families)}


def settle_tail(chosen: list, recipe_id: str, hits: Mapping[MediaKey, Sequence[SourceHit]], *, core: int = 10,
                min_families: int = 2, semantic_rank: int = 30) -> tuple[list, int]:
    """Keep the first ``core`` titles; beyond them keep a title only with corroborating evidence: found by at
    least ``min_families`` independent sources, or ranked within the first ``semantic_rank`` semantic neighbours.
    Raw similarity scores are not used (P11: they do not separate relevant from irrelevant titles). Returns the
    kept list and how many tail titles were cut. Shelves outside TAIL_RECIPES are returned unchanged."""
    if recipe_id not in TAIL_RECIPES or len(chosen) <= core:
        return chosen, 0
    kept = list(chosen[:core])
    for s in chosen[core:]:
        ev = tail_evidence(s, hits)
        rank = ev["semantic_rank"]
        if ev["families"] >= min_families or (rank is not None and rank < semantic_rank):
            kept.append(s)
    return kept, len(chosen) - len(kept)


# ---------------------------------------------------------------- adaptive Because You Watched weighting (P11.7)

CONVENTIONAL = frozenset({"recommendations", "similar"})
STRONG_LIST, SPARSE_LIST, SPARSE_BOOST = 16, 8, 3.0   # one TMDB page is 20: only genuinely sparse lists


def adapt_weights(recipe_id: str, pools, hits):
    """Because You Watched: TMDB's related lists stay the backbone when they are rich; when they are sparse (niche
    anime, international titles), semantic neighbours of the seed's story carry up to SPARSE_BOOST times their
    weight. Measured in P11: a high global semantic weight displaced excellent conventional recommendations, so the
    weight follows the evidence per seed instead. Agreement between sources is already rewarded by RRF."""
    if recipe_id != "more_like":
        return hits
    conventional = {c.key for p in pools if p.query.label in CONVENTIONAL for c in p.items}
    n = len(conventional)
    factor = 1.0 if n >= STRONG_LIST else SPARSE_BOOST if n <= SPARSE_LIST else         SPARSE_BOOST - (SPARSE_BOOST - 1.0) * (n - SPARSE_LIST) / (STRONG_LIST - SPARSE_LIST)
    if factor == 1.0:
        return hits
    return {k: [SourceHit(h.source, h.position, h.weight * factor) if h.source.split(":")[0] == LABEL else h
                for h in v] for k, v in hits.items()}


NOTABLE_SITELINKS = 5


def _hydration_order(snap, hits) -> list[tuple[int, Any]]:
    """(semantic rank, hit) in the order titles may spend the pool's TMDB budget: better-known works first (P11.7:
    with the Expanded library 43% of raw top-50 neighbours are obscure, against 24% with Essential, and those
    mostly fail the shelves' vote floors). Every title keeps its own semantic rank as evidence; cached titles cost
    nothing, so the order only decides which uncached ones are fetched within the cap."""
    ranked = list(enumerate(hits))
    def known(item):
        try:
            return int((snap.record((item[1].shard, item[1].row)) or {}).get("sitelinks") or 0) >= NOTABLE_SITELINKS
        except Exception:  # noqa: BLE001 - an unreadable record keeps its place
            return True
    return sorted(ranked, key=lambda item: (not known(item), item[0]))
