"""P11.9 interest clusters: distinct, specific interests derived locally from viewing history.

A user's taste is more than "likes anime, likes thrillers". Watched titles that the discovery library describes are
grouped by the similarity of their story vectors (the same local bge-base vectors as semantic search; nothing leaves
the host and no model is trained). A group becomes an interest only with enough independent evidence:

* use the tracker's engagement and rating evidence where available. Brief samples, neutral ratings,
  dislikes and future intent cannot form a cluster. Legacy profiles use watched and rating signals;
* one franchise counts once (its titles are merged into one point, weight capped), so a long-running series or a
  heavily watched franchise cannot become the whole profile;
* at least MIN_WORKS distinct works (franchises) per interest; anything thinner stays with the broader genre-based
  personalization;
* ``emerging``: most of the interest's evidence is recent (an emerging interest influences, it does not replace).

Interests are used to pick and explain editorial concept shelves (which story concept runs through what the user
watched) and to build multiple-seed shelves. Without a library, or with too little history, there are none and
the existing personalization applies unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .model import MediaKey, MediaType

MIN_WORKS = 3            # distinct works (franchises) an interest needs
JOIN = 0.76              # cosine to an interest's centroid needed to join it (bge-base story vectors)
SPLIT_WORKS = 18         # a larger cluster is a format or a broad taste ("anime"): split it at a stricter threshold
SPLIT_STEP = 0.03
MAX_INTERESTS = 16
FRANCHISE_CAP = 1.3      # weight of a whole franchise, at most
FIT_FLOOR = 0.50         # concept query vs interest centroid: below this a concept is not supported
FIT_FULL = 0.62          # ...and at this cosine it counts as fully supported


@dataclass
class Interest:
    members: list[tuple[MediaKey, str, float]]          # (key, title, weight), strongest first
    centroid: Any                                       # unit vector
    weight: float                                       # share of the user's weighted evidence
    works: int                                          # distinct franchises
    recent_share: float
    vectors: dict = field(default_factory=dict, repr=False)

    @property
    def emerging(self) -> bool:
        return self.recent_share >= 0.5

    def titles(self, n: int = 3, near=None) -> list[str]:
        """Member titles; with ``near`` (a vector), the members closest to it (the ones that explain a concept)."""
        import numpy as np
        members = self.members
        if near is not None:
            members = sorted(members, key=lambda m: -float(np.dot(self.vectors[m[0]], near)))
        out, seen = [], set()
        for key, title, _w in members:
            if title and title.casefold() not in seen:
                seen.add(title.casefold())
                out.append(title)
            if len(out) == n:
                break
        return out

    def media(self) -> set[MediaType]:
        return {k.media_type for k, _t, _w in self.members}


def evidence(signals, *, ratings=None, title_evidence=None) -> dict[MediaKey, float]:
    """Weighted positive evidence per watched title (see the module docstring)."""
    if ratings is None:
        ratings = signals.ratings or {}
    if title_evidence is None:
        title_evidence = signals.title_evidence
    completed = signals.completed or frozenset()
    recent = {r.key: r.weight for r in signals.recent}
    seeds = {s.key: s for s in signals.seeds}
    out: dict[MediaKey, float] = {}
    for key in sorted(set(signals.watched) | set(completed) | set(ratings) | set(seeds)):
        if key in signals.excluded:
            continue
        rating = ratings.get(key)
        if rating is not None and rating <= 0.5:
            continue
        favorite = key in seeds and seeds[key].reason == "favorite"
        if key in title_evidence:
            w = title_evidence[key]
            if w < 0.2 and not favorite:
                continue
        else:
            w = 0.5 + (0.1 if key in completed else 0.0)
            if rating is not None:
                w += max(0, rating - 0.5)
        if favorite and key not in title_evidence:
            w = max(1.1, w)
        w += 0.4 * min(1.0, float(recent.get(key, 0.0)))
        out[key] = w
    return out


def interests(signals, session) -> list[Interest]:
    """Interest clusters for these signals over the session's library (memoized per signals and library)."""
    if session is None or signals is None or signals.empty:
        return []
    snap = session.snapshot
    # Own at most one entry per operation. Keep the actual references (numeric ids
    # are reusable) and snapshot both mutable inputs to evidence.
    # Publish a complete tuple together so concurrent readers cannot mix two profiles.
    memo = getattr(session, "_interest_memo", None)
    ratings = dict(signals.ratings or {})
    title_evidence = dict(signals.title_evidence)
    revision = (snap.package, snap.version, ratings, title_evidence)
    if memo and memo[0] is signals and memo[1] is snap and memo[2] == revision:
        return memo[3]
    import numpy as np
    weights = evidence(signals, ratings=ratings, title_evidence=title_evidence)
    titles = {s.key: s.title for s in signals.seeds} | {r.key: r.title for r in signals.recent}
    recent_keys = {r.key for r in signals.recent}
    works: dict[str, dict] = {}
    for key, w in weights.items():
        loc = snap.locate("movie" if key.media_type is MediaType.MOVIE else "tv", key.tmdb_id)
        if loc is None or not snap.searchable_at(loc):
            continue
        vec = np.asarray(snap.vector(loc), dtype=np.float32)
        title = titles.get(key) or (snap.record(loc).get("label") or "")
        work = snap.franchise_of(loc) or f"{key}"
        entry = works.setdefault(work, {"keys": [], "vec": np.zeros_like(vec), "w": 0.0, "recent": 0.0})
        entry["keys"].append((key, title, w, vec))
        entry["vec"] += w * vec
        entry["w"] = max(entry["w"], w)
        entry["recent"] += w if key in recent_keys else 0.0
    points = []
    for work, e in works.items():
        v = e["vec"] / max(1e-9, float(np.linalg.norm(e["vec"])))
        share = e["recent"] / max(1e-9, sum(k[2] for k in e["keys"]))
        # Add a small, bounded repeat bonus once. A long franchise still contributes one vote.
        weight = min(FRANCHISE_CAP, e["w"] + min(0.15, 0.05 * (len(e["keys"]) - 1)))
        points.append((work, v, weight, share, e["keys"]))
    points.sort(key=lambda p: (-p[2], p[0]))
    clusters = _split(_cluster(points, JOIN), JOIN)
    total = sum(p[2] for p in points) or 1.0
    out: list[Interest] = []
    for c in clusters:
        if len(c["points"]) < MIN_WORKS:
            continue
        members, vectors = [], {}
        for _work, _v, w, _s, keys in c["points"]:
            for key, title, kw, vec in keys:
                members.append((key, title, kw))
                vectors[key] = vec
        members.sort(key=lambda m: (-m[2], str(m[0])))
        recent_share = sum(p[2] * p[3] for p in c["points"]) / max(1e-9, c["w"])
        out.append(Interest(members, c["centroid"], c["w"] / total, len(c["points"]), recent_share, vectors))
    out.sort(key=lambda i: -i.weight)
    out = out[:MAX_INTERESTS]
    session._interest_memo = (signals, snap, revision, out)
    return out


def _cluster(points, join: float) -> list[dict]:
    """Leader clustering by descending weight: each work joins the closest centroid at or above ``join``."""
    import numpy as np
    clusters: list[dict] = []
    for point in points:
        _work, v, w, _share, _keys = point
        best, best_cos = None, join
        for c in clusters:
            cos = float(np.dot(v, c["centroid"]))
            if cos >= best_cos:
                best, best_cos = c, cos
        if best is None:
            best = {"sum": np.zeros_like(v), "w": 0.0, "points": [], "centroid": v}
            clusters.append(best)
        best["sum"] += w * v
        best["w"] += w
        best["points"].append(point)
        best["centroid"] = best["sum"] / max(1e-9, float(np.linalg.norm(best["sum"])))
    return clusters


def _split(clusters: list[dict], join: float, depth: int = 0) -> list[dict]:
    """Split clusters of more than SPLIT_WORKS works with spherical k-means (about one sub-interest per 10 works,
    deterministic farthest-point initialisation from the heaviest work)."""
    import numpy as np
    out = []
    for c in clusters:
        pts = c["points"]
        if len(pts) <= SPLIT_WORKS:
            out.append(c)
            continue
        k = max(2, min(6, round(len(pts) / 10)))
        V = np.stack([p[1] for p in pts])
        W = np.array([p[2] for p in pts], dtype=np.float32)
        centres = [V[int(np.argmax(W))]]
        while len(centres) < k:
            sims = np.max(np.stack([V @ x for x in centres]), axis=0)
            centres.append(V[int(np.argmin(sims))])
        C = np.stack(centres)
        for _ in range(12):
            assign = np.argmax(V @ C.T, axis=1)
            for j in range(k):
                mask = assign == j
                if mask.any():
                    acc = (V[mask] * W[mask, None]).sum(axis=0)
                    C[j] = acc / max(1e-9, float(np.linalg.norm(acc)))
        for j in range(k):
            members = [pts[i] for i in range(len(pts)) if assign[i] == j]
            if not members:
                continue
            acc = sum(p[2] * p[1] for p in members)
            sub = {"sum": acc, "w": sum(p[2] for p in members), "points": members,
                   "centroid": acc / max(1e-9, float(np.linalg.norm(acc)))}
            out += _split([sub], join, depth + 1) if depth < 2 else [sub]
    return out


def concept_fit(found: list[Interest], query_vector) -> tuple[float, Interest | None]:
    """(0..1 support, the interest supporting it) for a concept's query vector: how close the concept is to the
    centre of one of the user's interests, scaled between FIT_FLOOR and FIT_FULL, times that interest's weight
    relative to the strongest interest (a minor interest supports a concept less)."""
    import numpy as np
    if not found or query_vector is None:
        return 0.0, None
    top = max(i.weight for i in found)
    best, which = 0.0, None
    for i in found:
        cos = float(np.dot(i.centroid, query_vector))
        fit = max(0.0, min(1.0, (cos - FIT_FLOOR) / (FIT_FULL - FIT_FLOOR))) * (0.5 + 0.5 * i.weight / top)
        if fit > best:
            best, which = fit, i
    return best, which
