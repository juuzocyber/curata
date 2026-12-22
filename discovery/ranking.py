"""Candidate scoring and row selection.

Established techniques, implemented from their published descriptions:

* Bayesian (IMDb-style) weighted rating ``WR = v/(v+m)·R + m/(v+m)·C`` – shrinks
  low-vote averages toward a prior so 9.4-from-12-votes cannot outrank classics.
* Reciprocal Rank Fusion (Cormack, Clarke & Büttcher, SIGIR 2009) – fuses several
  source orderings (recommendations + similar, trending + discover) without having to
  calibrate their raw scores.
* Gumbel-top-k (Vieira 2014; Kool et al. 2019) – adding Gumbel noise scaled by a
  temperature and taking the top k samples without replacement from softmax(score/τ).
  Noise is derived from a hash of (seed, title), so it is deterministic for a seed,
  independent of pool order, and different for every rotation seed.
* Maximal Marginal Relevance (Carbonell & Goldstein, SIGIR 1998) – greedy selection
  trading score against similarity to already-picked titles, plus share caps.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, replace
from datetime import date
from typing import Iterable, Mapping, Sequence

from .model import Candidate, MediaKey, MediaType, SourceHit
from .signals import PreferenceSignals

RRF_K = 60.0
# (prior mean C, prior votes m, confidence scale) per media type. TMDB TV averages run
# higher than movie averages; Watchly (MIT) uses similar priors (6.8 / 7.2).
PRIORS = {MediaType.MOVIE: (6.8, 200.0, 400.0), MediaType.SERIES: (7.2, 100.0, 150.0)}


@dataclass(frozen=True, slots=True)
class RankProfile:
    quality: float = 0.35
    confidence: float = 0.15
    popularity: float = 0.15
    novelty: float = 0.0
    relevance: float = 0.25
    recency: float = 0.0
    affinity: float = 0.10
    half_life_days: float = 365.0
    temperature: float = 0.04      # Gumbel scale; 0 = greedy, larger = more rotation variety
    diversity: float = 0.25        # MMR trade-off; 0 = pure score
    genre_cap: float = 0.5         # max share of one primary genre in a row (1.0 = off)
    language_cap: float = 1.0      # max share of one original language (1.0 = off)
    exposure_penalty: float = 0.30 # penalty for titles shown in this row's previous generation
    era: float = 0.0               # P11.7: fit with the user's release-era evidence (personal shelves only)


@dataclass(frozen=True, slots=True)
class Scored:
    candidate: Candidate
    score: float
    base: float
    components: Mapping[str, float]
    sources: tuple[str, ...]


def weighted_rating(vote_average: float, vote_count: int, media_type: MediaType) -> float:
    prior, m, _ = PRIORS[media_type]
    v = max(0, vote_count)
    return (v / (v + m)) * vote_average + (m / (v + m)) * prior


def unit_hash(*parts: str) -> float:
    """Deterministic uniform value in (0, 1) from text parts."""
    digest = hashlib.sha256("\x1f".join(parts).encode()).digest()
    return (int.from_bytes(digest[:8], "big") + 0.5) / 2.0 ** 64


def gumbel(*parts: str) -> float:
    return -math.log(-math.log(unit_hash(*parts)))


def _percentiles(values: Sequence[float]) -> list[float]:
    n = len(values)
    if n <= 1:
        return [0.5] * n
    order = sorted(range(n), key=lambda i: values[i])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        mean = (i + j) / 2 / (n - 1)
        for k in range(i, j + 1):
            ranks[order[k]] = mean
        i = j + 1
    return ranks


def popularity_adjustments(candidates: Iterable[Candidate], control: float | None) -> dict[MediaKey, float]:
    """A soft preference within one eligible pool, never a source or filter.

    Compare audience reach (vote volume) and current provider popularity on
    their own scales. The same film can be well known among hidden gems but
    obscure on a broader shelf. Missing or tied evidence gives no advantage.
    """
    if control is None or control == 0.5:
        return {}
    items = list(candidates)
    delta: dict[MediaKey, float] = {}
    strength = 0.10 * (2 * control - 1)
    for attribute, weight in (("vote_count", 0.7), ("popularity", 0.3)):
        known = [(c.key, value) for c in items
                 if (value := getattr(c, attribute)) > 0 and math.isfinite(value)]
        if len(known) < 2:
            continue
        ranks = _percentiles([value for _, value in known])
        for (key, _), percentile in zip(known, ranks):
            delta[key] = delta.get(key, 0.) + strength * weight * (2 * percentile - 1)
    return {key: adjustment for key, adjustment in delta.items() if adjustment}


def order_by_popularity(ranked: list[Scored], control: float | None, recipe: str,
                        profile: RankProfile) -> list[Scored]:
    """Adjust verified candidates once, preserving the recipe's other signals."""
    changes = popularity_adjustments((s.candidate for s in ranked), control)
    if not changes or control is None:
        return ranked
    # Keep the actual relationship to a seed decisive.
    scale = 0.4 if recipe in {"more_like", "more_like_these"} else 1.
    result = []
    for item in ranked:
        delta = changes.get(item.candidate.key, 0.)
        # A gem recipe can already favour low provider popularity strongly
        # enough to drown out even a clear audience preference. Fade up to
        # half of that existing tilt only where it opposes the requested
        # change. Keep quality, affinity, exclusions and penalties intact.
        if item.candidate.popularity > 0:
            prior = (profile.popularity - profile.novelty) * (item.components["popularity"] - 0.5)
            if delta * prior < 0:
                delta -= abs(control - 0.5) * prior
        delta *= scale
        result.append(replace(item, score=item.score + delta, base=item.base + delta,
                              components={**item.components, "title_popularity": delta}))
    return sorted(result, key=lambda s: (-s.score, s.candidate.key))


def score(candidates: Iterable[Candidate], hits: Mapping[MediaKey, Sequence[SourceHit]], profile: RankProfile, *,
          today: date, seed: str, penalties: Mapping[MediaKey, float] | None = None,
          signals: PreferenceSignals | None = None, discovery: float | None = None) -> list[Scored]:
    items = sorted(set(candidates), key=lambda c: c.key)
    if not items:
        return []
    penalties = penalties or {}
    pop_pct = _percentiles([math.log1p(max(0.0, c.popularity)) for c in items])
    rrf = [sum(h.weight / (RRF_K + h.position + 1) for h in hits.get(c.key, ())) for c in items]
    rrf_max = max(rrf) or 1.0
    out: list[Scored] = []
    for index, c in enumerate(items):
        media = c.key.media_type
        _, _, conf_scale = PRIORS[media]
        wr = weighted_rating(c.vote_average, c.vote_count, media)
        parts = {
            "quality": min(1.0, max(0.0, (wr - 5.5) / 3.0)),
            "confidence": 1.0 - math.exp(-c.vote_count / conf_scale),
            "popularity": pop_pct[index],
            "novelty": 1.0 - pop_pct[index],
            "relevance": rrf[index] / rrf_max,
            "recency": _recency(c, today, profile.half_life_days),
            "affinity": (signals.affinity(c) + 1.0) / 2.0 if signals is not None and not signals.empty else 0.5,
        }
        if profile.era:
            parts["era"] = era_fit(signals, c)
        base = sum(getattr(profile, name) * value for name, value in parts.items())
        if profile.affinity and parts["affinity"] != .5 and discovery is not None and discovery != .5:
            # Unknown is neutral (.5). More exploration narrows the gap to
            # favourites, without making a known dislike more attractive.
            delta = (.5 - discovery) * 1.6
            offset = parts["affinity"] - .5
            parts["discovery"] = profile.affinity * offset * (delta if offset >= 0 else abs(delta))
            base += parts["discovery"]
        noise = profile.temperature * gumbel(seed, str(c.key)) if profile.temperature > 0 else 0.0
        penalty = penalties.get(c.key, 0.0)
        parts["noise"] = noise
        parts["penalty"] = -penalty
        sources = tuple(sorted({h.source for h in hits.get(c.key, ())}))
        out.append(Scored(c, base + noise - penalty, base, parts, sources))
    out.sort(key=lambda s: (-s.score, s.candidate.key))
    return out


def seed_relationships(ranked: list[Scored], seed: MediaKey, signals: PreferenceSignals, session,
                       year: int | None = None) -> list[Scored]:
    """Rerank the existing seed pool before identity spending and diversity selection.

    Compare every source on the same axes. Neither a genre nor a near vector alone
    earns a lift. Missing or inconsistent library records leave the provider score
    intact. Only the aggregate adjustment is retained, never the supporting history.
    """
    if not ranked or session is None:
        return ranked
    origin = next((s for s in signals.seeds if s.key == seed), None)
    recent = next((r for r in signals.recent if r.key == seed), None)
    genres = set(signals.genres_of(seed))
    # The same three genres can describe most of a crime-series pool but
    # only a few of a science fiction pool. Prefer distinguishing evidence.
    combination = genres - {16}
    uncommon = len(combination) >= 2 and sum(
        combination.issubset(s.candidate.genre_ids) for s in ranked) * 4 <= len(ranked)
    try:
        snap = session.snapshot

        def locate(key, when):
            loc = snap.locate(key.media_type.tmdb_path, key.tmdb_id)
            if loc is None or not snap.searchable_at(loc):
                return None
            known = snap.year_of(loc)
            return None if known and when and abs(known - when) > 1 else loc

        ref = locate(seed, year or (origin and origin.year) or (recent and recent.year))
        if ref is None:
            return ranked
        facts = snap.record(ref).get("facts") or {}
        vector = snap.vector(ref)
        # Other positive seeds may corroborate an interpretation. They must be
        # close to THIS seed as well as the candidate, with bounded influence.
        peers = []
        evidence = getattr(signals, "title_evidence", {})
        related = (s for s in signals.seeds if s.key != seed and s.key.media_type is seed.media_type
                   and s.weight > 0 and s.key not in signals.excluded and signals.ratings.get(s.key, 1) > .5
                   and evidence.get(s.key, 1) > .2)
        for peer in sorted(related, key=lambda s: (-s.weight, s.key))[:8]:
            loc = locate(peer.key, peer.year)
            if loc is not None:
                v = snap.vector(loc)
                if float(v @ vector) >= .60:
                    peers.append(v)

        def adjust(item):
            c = item.candidate
            loc = locate(c.key, c.year)
            if loc is None:
                return item
            v = snap.vector(loc)
            similarity = float(v @ vector)
            family = {10751, 10762}
            if genres and (bool(genres & family) != bool(family.intersection(c.genre_ids))):
                return item
            # Avoid using genre combinations as a proxy for anime interest.
            # Mixed animated traditions need a specific subject or artist.
            match = uncommon and 16 not in genres and combination.issubset(c.genre_ids)
            tone_change = ({35, 27, 10749, 99} & set(c.genre_ids)) - genres
            if similarity <= .60 and not (genres and tone_change):
                return item
            other = snap.record(loc).get("facts") or {}

            def shared(field):
                return set(facts.get(field) or ()) & set(other.get(field) or ())

            subject = bool(shared("subject") or shared("based_on"))
            creator = bool(shared("director") or shared("creator"))
            if not (subject or creator or match):
                # A weak story link plus a new comic, romantic, horror or
                # documentary angle needs more than a partial genre match.
                if len(combination) >= 2 and tone_change and similarity < .63 and not combination.issubset(c.genre_ids):
                    return change(item, -.10)
                return item
            if similarity <= .60:
                return item
            story = min(1., (similarity - .60) / .12)
            context = max((float(v @ p) for p in peers), default=0)
            support = min(1., max(0., (context - .63) / .10))
            delta = min(.26, story * (.24 * subject + .07 * creator + .14 * match + .04 * support))
            return change(item, delta)

        def change(item, delta):
            return replace(item, score=item.score + delta, base=item.base + delta,
                           components={**item.components, "seed_relationship": delta})

        ranked = sorted(map(adjust, ranked), key=lambda s: (-s.score, s.candidate.key))
        from .review_policy import variant
        if variant() in {"standard", "precise", "editor", "context", "consensus"}:
            from .narrative import precise
            ranked = precise(ranked, snap, ref, locate, genres, peers)
            if variant() in {"context", "consensus"}:
                from .narrative import corroborated
                return corroborated(ranked, session, ref, locate, genres, peers, variant() == "consensus")
            return ranked
        if variant() in {"angles", "combined", "direct", "facts", "focus"}:
            from .narrative import rerank
            return rerank(ranked, session, ref, locate, genres, peers, variant())
        return ranked
    except Exception:  # An unavailable optional library must never break a conventional shelf.
        return ranked


ERA_UNKNOWN = 0.25     # a decade the user has no evidence for: unknown, not disliked (still eligible)


def era_fit(signals: PreferenceSignals | None, c: Candidate) -> float:
    """0..1: how well a title's decade matches the user's release-era evidence in its medium. 0.5 without evidence;
    the favourite decade 1.0; a decade never watched ERA_UNKNOWN (soft: quality and relevance still decide)."""
    if signals is None or not signals.has_era_evidence or not c.release_date or not c.release_date[:4].isdigit():
        return 0.5
    from .signals import medium_of
    medium = medium_of(c.key.media_type, c.genre_ids, c.original_language, c.countries)
    decade = int(c.release_date[:4]) // 10 * 10
    value = signals.decade_for(medium, decade)
    if value is None:
        return ERA_UNKNOWN
    pool = [w for k, w in signals.medium_decade_affinity.items() if k.startswith(f"{medium}:")] or         list(signals.decade_affinity.values())
    top = max((w for w in pool if w > 0), default=0.0)
    return max(0.0, min(1.0, value / top)) if top > 0 else ERA_UNKNOWN


def _recency(c: Candidate, today: date, half_life: float) -> float:
    if not c.release_date or half_life <= 0:
        return 0.0
    try:
        age = abs((today - date.fromisoformat(c.release_date)).days)
    except ValueError:
        return 0.0
    return 0.5 ** (age / half_life)


def similarity(a: Candidate, b: Candidate) -> float:
    """Genre Jaccard (0.5) + same decade (0.25) + same original language (0.25)."""
    return _feature_similarity(_features(a), _features(b))


def select(scored: Sequence[Scored], k: int, profile: RankProfile, *,
           franchise: Mapping[MediaKey, str] | None = None, franchise_limit: int | None = None,
           diagnostics: dict | None = None) -> list[Scored]:
    """MMR selection with primary-genre and language share caps.

    Each candidate's maximum similarity to the chosen set is maintained incrementally
    (one similarity per remaining candidate per step), so selection is O(window * k).
    Caps are soft: when honouring them would leave the row short, the best skipped
    titles fill the remaining positions (a full, slightly less diverse row beats an
    insufficient one).

    P11 franchise diversity (optional): titles of one franchise count as fully redundant
    with each other in MMR, and more than ``franchise_limit`` of them wait until every
    other title has been considered (soft, like the genre cap). Without ``franchise`` the
    selection is exactly the accepted one.
    """
    if k <= 0 or not scored:
        return []
    window = list(scored[: max(4 * k, 60)])
    hi, lo = window[0].score, min(s.score for s in window)
    span = (hi - lo) or 1.0
    features = [_features(s.candidate) for s in window]
    norm = [(s.score - lo) / span for s in window]
    redundancy = [0.0] * len(window)
    alive = list(range(len(window)))
    genre_limit = max(1, math.ceil(profile.genre_cap * k)) if profile.genre_cap < 1.0 else k
    lang_limit = max(1, math.ceil(profile.language_cap * k)) if profile.language_cap < 1.0 else k
    d = profile.diversity
    chosen: list[Scored] = []
    genres: dict[int, int] = {}
    langs: dict[str, int] = {}
    franchises: dict[str, int] = {}
    skipped: list[Scored] = []
    franchise_skips = 0
    while alive and len(chosen) < k:
        best = max(alive, key=lambda i: ((1 - d) * norm[i] - d * redundancy[i], -i))
        alive.remove(best)
        s = window[best]
        primary = s.candidate.genre_ids[0] if s.candidate.genre_ids else None
        lang = s.candidate.original_language
        fr = franchise.get(s.candidate.key) if franchise else None
        family_limit = fr is not None and franchise_limit is not None and franchises.get(fr, 0) >= franchise_limit
        if family_limit or (primary is not None and genres.get(primary, 0) >= genre_limit) or langs.get(lang, 0) >= lang_limit:
            franchise_skips += int(family_limit)
            skipped.append(s)
            continue
        chosen.append(s)
        if primary is not None:
            genres[primary] = genres.get(primary, 0) + 1
        langs[lang] = langs.get(lang, 0) + 1
        if fr is not None:
            franchises[fr] = franchises.get(fr, 0) + 1
        if d > 0:
            fb = features[best]
            for i in alive:
                sim = _feature_similarity(features[i], fb)
                if fr is not None and franchise.get(window[i].candidate.key) == fr:
                    sim = 1.0          # another entry of the same franchise: as redundant as a duplicate
                if sim > redundancy[i]:
                    redundancy[i] = sim
    if diagnostics is not None:
        diagnostics.update(franchise_deferred=franchise_skips, other_deferred=len(skipped) - franchise_skips)
    if len(chosen) < k:
        pool = sorted(skipped + [window[i] for i in alive] + list(scored[len(window):]),
                      key=lambda s: (-s.score, s.candidate.key))
        taken = {s.candidate.key for s in chosen}
        for s in pool:
            if len(chosen) >= k:
                break
            if s.candidate.key not in taken:
                chosen.append(s)
                taken.add(s.candidate.key)
    return chosen


def _features(c: Candidate) -> tuple[frozenset[int], int | None, str]:
    year = c.year
    return frozenset(c.genre_ids), (year // 10 if year is not None else None), c.original_language


def _feature_similarity(a, b) -> float:
    ga, gb = a[0], b[0]
    union = len(ga | gb)
    genre = len(ga & gb) / union if union else 0.0
    decade = 1.0 if a[1] is not None and a[1] == b[1] else 0.0
    language = 1.0 if a[2] and a[2] == b[2] else 0.0
    return 0.5 * genre + 0.25 * decade + 0.25 * language
