from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping

from discovery.model import MediaType
from discovery.signals import PreferenceSignals, parse_signals

from .model import Feed
from .learning import DAY, RECENT_DAYS, learn, recommendations, unreliable_times
from .enrichment import CachedTMDB
from .progressive import project
from .favorites import applicable, overlay


CATEGORY = {"genres": "genre_affinity", "languages": "language_affinity", "countries": "country_affinity",
            "decades": "decade_affinity", "years": "year_affinity",
            # P11.7: per medium (anime, animation, film, series), so anime viewing is not live-action evidence
            "media_languages": "medium_language_affinity", "media_decades": "medium_decade_affinity"}
IDENTITY_ORDER = {"tracker_id_only": 0, "tmdb_type_and_id": 1, "external_id_match": 2}


def _latest(entries, identity):
    latest = {}
    for key, row in entries:
        index = identity(key, row)
        old = latest.get(index)
        if old is None or (row.at, row.key) > (old.at, old.key):
            latest[index] = row
    return latest


def _part(key, row):
    return key, row.season, row.episode


def _facets(title):
    from discovery.signals import medium_of
    medium = medium_of(title.key.media_type, title.genres, title.language, title.countries)
    language = title.language if title.genres or title.language != "ja" else None
    if language:
        yield "media_languages", f"{medium}:{title.language}", f"{medium}:{title.language}"
    if title.year:
        decade = str(title.year // 10 * 10)
        yield "media_decades", f"{medium}:{decade}", f"{medium}:{decade}"
    for genre in title.genres:
        key = f"{title.key.media_type.value}/{genre}"
        yield "genres", key, key
    if language:
        yield "languages", title.language, title.language
    for country in title.countries:
        if country != "JP" or (title.genres and medium != "anime"):
            yield "countries", country, country
    if title.year:
        yield "years", str(title.year), str(title.year)
        decade = str(title.year // 10 * 10)
        yield "decades", decade, decade
    cast = "animation_cast" if medium in {"anime", "animation"} else "actors"
    for role in ("actors", "directors", "creators", "writers", "studios"):
        for person in getattr(title, role, ()):
            yield cast if role == "actors" else role, str(person.id), person.name


def _affinities(evidence, titles, now, *, recent):
    scores = defaultdict(lambda: defaultdict(list))
    for key, item in evidence.items():
        weight = item.decay(now, recent=recent)
        if not weight or not item.strength:
            continue
        for category, facet, label in _facets(titles[key]):
            scores[category][facet].append((item.strength * weight, weight, label))
    result = {}
    for category in (*CATEGORY, "actors", "animation_cast", "directors", "creators", "writers", "studios"):
        values = []
        for facet, samples in scores[category].items():
            score = round(sum(sample[0] for sample in samples) / (1 + sum(sample[1] for sample in samples)), 4)
            if score:
                values.append({"key": facet, "label": min(sample[2] for sample in samples),
                               "score": score, "titles": len(samples)})
        result[category] = sorted(values, key=lambda row: (-abs(row["score"]), row["key"]))
    return result


def _title_record(key, row, titles):
    title = titles[key]
    return {"key": str(key), "title": title.title, "year": title.year, "at": row.at}


def build_profile(provider, feeds: Mapping, resolver, now, *, previous=None):
    """Build a coherent projection from the staged feeds, without accessing the tracker."""
    resolved, state, progress, by_type = {}, {}, {}, {}
    if isinstance(resolver, CachedTMDB):
        resolved, state, progress, by_type = project(resolver, feeds, previous or {}, now)
    titles = {}
    identity_checks = {kind.value: Counter() for kind in MediaType}
    items = {feed: [] for feed in Feed}
    unresolved = 0
    for feed in Feed:
        for row in feeds[feed]:
            if row.media not in resolved:
                resolved[row.media] = resolver.resolve(row.media)
            title = resolved[row.media]
            if title is None:
                unresolved += 1
                continue
            items[feed].append((title.key, row))
            prior = titles.get(title.key)
            if prior is None or IDENTITY_ORDER[title.identity_evidence] > IDENTITY_ORDER[prior.identity_evidence]:
                titles[title.key] = title

    for title in titles.values():
        identity_checks[title.key.media_type.value][title.identity_evidence] += 1

    history, watchlist, ratings = (_latest(items[feed], lambda key, _: key)
                                   for feed in (Feed.HISTORY, Feed.WATCHLIST, Feed.RATINGS))
    watched_parts = _latest(items[Feed.HISTORY], _part)
    playback = {}
    for part, row in _latest(items[Feed.PLAYBACK], _part).items():
        watched = watched_parts.get(part)
        if 0 < row.progress < 1 and (watched is None or watched.at < row.at):
            playback[part] = row
    playing_titles = _latest(((key, row) for (key, _, _), row in playback.items()), lambda key, _: key)
    unreliable = unreliable_times(feeds[Feed.HISTORY], now)
    evidence = learn(items[Feed.HISTORY], ratings, unreliable)
    horizons = {horizon: _affinities(evidence, titles, now, recent=horizon == "recent")
                for horizon in ("recent", "long_term")}
    seeds, recent = recommendations(evidence, titles, ratings, history, now)
    recent_history = [_title_record(key, row, titles) for key, row in
                      sorted(history.items(), key=lambda item: (-item[1].at, item[0]))[:50]]
    signals = {
        "watched": sorted(map(str, history)),
        "completed": sorted(str(key) for key in history if key.media_type is MediaType.MOVIE),
        "started_series": sorted(str(key) for key in history.keys() | playing_titles.keys()
                                 if key.media_type is MediaType.SERIES),
        "in_progress": sorted(map(str, playing_titles)),
        "watchlist": sorted(map(str, watchlist)),
        "excluded": [],
        "ratings": {str(key): row.rating for key, row in sorted(ratings.items())},
        "title_evidence": {str(key): item.strength for key, item in evidence.items()},
        "seeds": seeds,
        "recent": recent,
    }
    for category, signal in CATEGORY.items():
        recent = {row["key"]: row["score"] for row in horizons["recent"][category]}
        long_term = {row["key"]: row["score"] for row in horizons["long_term"][category]}
        signals[signal] = {key: round(0.4 * recent.get(key, 0) + 0.6 * long_term.get(key, 0), 4)
                           for key in sorted(recent.keys() | long_term.keys())}

    snapshot = {
        "schema_version": 1,
        "provider": provider,
        "as_of": now,
        "unresolved_records": unresolved,
        "identity_checks": identity_checks,
        "coverage": _coverage(feeds[Feed.HISTORY], resolved, titles, unreliable, by_type) | progress,
        "enrichment": state,
        "signals": signals,
        "affinities": horizons,
        "recently_watched": recent_history,
        "continue_watching": [_title_record(key, row, titles) | {"season": season, "episode": episode,
                                                               "progress": row.progress}
                              for (key, season, episode), row in sorted(playback.items(), key=lambda item: (
                                  -item[1].at, item[0][0], item[1].key))],
    }
    if provider == "simkl":
        from .simkl import simkl_url
        # Separate anime seasons can resolve to one TMDB series. Never attach
        # an arbitrary season's link to the whole series.
        links = defaultdict(dict)
        for entries in items.values():
            for key, row in entries:
                if url := simkl_url(row.media):
                    group = links[str(key)]
                    if row.media.simkl_slug or row.media.simkl not in group:
                        group[row.media.simkl] = url
        snapshot["simkl_urls"] = {key: next(iter(urls.values())) for key, urls in links.items() if len(urls) == 1}
    return snapshot


def _coverage(rows, resolved, titles, unreliable, progress):
    """Count unique watched titles and unmatched references separately from event volume."""
    by_type = {}
    for kind in MediaType:
        history = [r for r in rows if r.media.type is kind]
        matched = {resolved[r.media].key for r in history if resolved[r.media] is not None}
        unknown = {r.media for r in history if resolved[r.media] is None}
        known = [titles[key] for key in matched]
        by_type[kind.value] = {
            **progress.get(kind.value, {}),
            "history_records": len(history),
            "distinct_watched": len(matched) + len(unknown),
            "identified": len(matched),
            "genres": sum(bool(t.genres) for t in known),
            "creators": sum(any(getattr(t, role, ()) for role in ("directors", "creators", "writers"))
                            for t in known),
            "cast": sum(bool(t.actors) for t in known),
            "insufficient": max(0, len(unknown) - progress.get(kind.value, {}).get("conflicts", 0)),
            "unreliable_times": sum(r.key in unreliable for r in history),
        }
    totals = {k: sum(values[k] for values in by_type.values()) for k in next(iter(by_type.values()))}
    return {**totals, "by_type": by_type}


MIN_EVIDENCE_TITLES = 3     # P11.9: titles a language or country preference needs before it shapes a homepage
EVIDENCE = {"language_affinity": "languages", "country_affinity": "countries",
            "medium_language_affinity": "media_languages"}


def _evidence_floor(signals, affinities):
    """Drop language and country preferences that rest on fewer than MIN_EVIDENCE_TITLES titles (P11.9: one
    Spanish film produced "Spanish-Language Cinema Worth Discovering"). Snapshots without title counts are kept."""
    for name, category in EVIDENCE.items():
        rows = [row for horizon in ("long_term", "recent") for row in (affinities.get(horizon) or {}).get(category) or ()]
        if not rows or not isinstance(signals.get(name), dict):
            continue
        counts = {}
        for row in rows:
            counts[row["key"]] = max(counts.get(row["key"], 0), int(row.get("titles") or 0))
        signals[name] = {key: value for key, value in signals[name].items()
                         if counts.get(key, MIN_EVIDENCE_TITLES) >= MIN_EVIDENCE_TITLES}
    return signals


def snapshot_signals(data):
    """Read both current and pre-completion-aware tracker snapshots."""
    if not data:
        return PreferenceSignals()
    from discovery import curation
    signals = dict(data["signals"])
    if curation.on("personalization"):
        signals = _evidence_floor(signals, data.get("affinities") or {})
    # Compatibility for previously synced histories. Preserve every watched
    # title for exclusions, even when it cannot justify a positive suggestion.
    lows = {k for k, v in (signals.get("ratings") or {}).items() if float(v) <= 0.5}
    if lows:
        for field in ("seeds", "recent"):
            signals[field] = [row for row in signals.get(field, ()) if row["key"] not in lows]
    history = signals.get("watched", ())
    progress = {row["key"] for row in data.get("continue_watching", ())}
    signals.setdefault("completed", [key for key in history if key.startswith("movie/")])
    signals.setdefault("started_series", sorted(key for key in set(history) | progress if key.startswith("series/")))
    signals.setdefault("in_progress", sorted(progress))
    return overlay(parse_signals(signals, source=data["provider"]), applicable(data))


class TrackerSignals:
    """Local Discovery adapter and aggregate view for an in-process theme generator."""

    def __init__(self, store):
        self.store = store

    def load(self, profile: str) -> PreferenceSignals:
        return snapshot_signals(self.store.snapshot(profile))

    def watched_titles(self, profile: str) -> frozenset[str]:
        snapshot = self.store.snapshot(profile) or {}
        recent = (row.get("title") for row in snapshot.get("recently_watched", ()))
        return self.store.watched_titles(profile) | frozenset(title for title in recent if title)

    def theme_context(self, profile: str) -> dict | None:
        data = self.store.snapshot(profile)
        if data is None:
            return None
        preferences = {}
        for horizon, facets in data["affinities"].items():
            preferences[horizon] = {
                name: {"positive": [row for row in rows if row["score"] > 0][:8],
                       "negative": [row for row in rows if row["score"] < 0][:8]}
                for name, rows in facets.items()
            }
        return {"schema_version": 1, "as_of": data["as_of"], "recent_window_days": RECENT_DAYS,
                "preferences": preferences}
