"""Use reviewed local editorial selections in isolated Studio previews."""

from datetime import datetime, timezone
from functools import lru_cache
from hashlib import file_digest
import logging
import os
from pathlib import Path
import re
import sqlite3

from discovery.ai import editorial_provider
from discovery.ai.editorial_metadata import POOL_REF, prequalify_pool
from discovery.ai.editorial_shelf import compose_shelf, final_copy, rank_supplements
from discovery.ai.editorial_validation import Story, Validator
from discovery.ai.privacy import PrivateTitles
from discovery import media_mix
from discovery.filters import Filters
from discovery.model import MediaKey, RowItem, RowResult
from discovery.semantic import runtime
from discovery.signals import PreferenceSignals

from .local_retrieval import DEFAULT_STORIES

MESSAGES = {
    "short": "This shelf has fewer titles than its target. The available titles support its theme.",
    "minimum_unmet": "Curata found fewer verified titles than this shelf's required minimum.",
    "collection_too_small": "Fewer than two verified titles support this AI theme, so it was not used.",
    "minimum_unreachable": "The required AI minimum exceeds this shelf's target.",
    "no_verified_core": "Curata could not verify any AI-selected recommendations for this shelf.",
    "ai_unavailable": "AI is unavailable. This shelf has no verified recommendations to preview.",
    "theme_unverified": "Curata could not verify a replacement for this shelf's existing theme.",
    "standard_fallback": "Standard discovery fallback is shown while verified AI selections are unavailable.",
}
# 0.13.1: why an explicit Experimental AI preview did or did not change a shelf, in the owner's words. Keys are the
# request outcomes (editorial_provider) and the local reasons propose() returns before any request is sent.
REQUEST_OUTCOMES = {
    "received": "The AI response was received.",
    "watch_exclusions_unverified": "No request was sent. Some watched titles could not be identified locally, so "
                                   "Curata could not guarantee that their names stay private.",
    "licensed_evidence_unavailable": "No request was sent. Not enough licensed story evidence matched this shelf.",
    "local_validation_unavailable": "No request was sent. Local validation is unavailable on this server.",
    "unsupported_constraints": "No request was sent. This shelf's instruction or filters need Standard Discovery.",
    "provider_not_configured": "No request was sent. Experimental AI Discovery is not set up in Integrations › "
                               "OpenRouter.",
    "no_budget_or_evidence": "No request was sent. There is no monthly AI budget or no usable evidence.",
    "private_evidence": "No request was sent. The evidence mentioned a private title.",
    "input_bound": "No request was sent. The request would have exceeded its size limit.",
    "budget_exhausted": "No request was sent. This request could exceed your remaining monthly AI budget.",
    "route_unverified": "No request was sent. Curata could not verify the zero-data-retention route or that the key "
                        "belongs to the verified OpenRouter workspace.",
    "budget_or_existing_attempt": "No request was sent. An earlier AI request this month is still unsettled, or "
                                  "the budget is reached.",
    "provider_unavailable": "The AI provider did not return a usable response.",
    "invalid_usage": "The provider's usage report was invalid, so the response was not used.",
    "unverified_billing": "The provider's billing could not be verified, so the response was not used.",
    "response_incomplete": "The AI response was incomplete, so it was not used.",
    "response_shape": "The AI response was not in the expected form, so it was not used.",
}


def outcome_text(code):
    return REQUEST_OUTCOMES.get(code) or (str(code or "").replace("_", " ").capitalize() + ".")


STORY_SHA256 ="aeacc0ae470ad91f5115f08985e9eaa44770cbcfc3225e52a421ebdc88881fb1"


def supported_configuration(slot, settings):
    filters = slot.filters or Filters()
    return not (settings.get("instruction") or slot.fixed_theme or slot.source_params or filters.keywords
                or filters.keywords_none or filters.people or filters.companies
                or filters.runtime_min is not None or filters.runtime_max is not None)


def eligible_item(item, filters, hidden, signals, medium, today, include_anime=True):
    return (item and item.key not in hidden and item.original_language not in signals.avoid_languages
            and not set(item.genre_ids) & signals.avoided_genres(medium) and not signals.avoid_keywords
            and (not filters.countries or item.countries) and filters.matches(item, today)
            and (include_anime or not media_mix.candidate_is_anime(item)))


def hidden_items(signals, slot, settings):
    hidden = signals.hard_exclusions(True) | signals.watched | (slot.filters or Filters()).exclude
    if settings["exclude_started_series"] and slot.media_type.value == "series":
        hidden |= signals.started_series | signals.in_progress
    if settings["exclude_in_progress_movies"] and slot.media_type.value == "movie":
        hidden |= signals.in_progress
    return hidden


@lru_cache(maxsize=4)
def verified_archive(path, size, modified):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest() == STORY_SHA256


def curated_packet(catalog, signals, slot, settings, today, occupied, private):
    from discovery.local_retrieval import retrieve

    filters = slot.filters or Filters()
    hidden = hidden_items(signals, slot, settings)
    kind = slot.media_type.value
    taste = signals if settings["source"] in {"adaptive", "tracker"} else PreferenceSignals()
    ranking = retrieve(catalog, taste, kind)
    order = dict.fromkeys([*ranking.fused, *ranking.direct])
    if not order:
        order = sorted(catalog.keys[kind], key=lambda key: (-catalog.items[key].popularity, key))
    if slot.media_balance != "personalized" and not (filters.languages or filters.countries):
        order = media_mix.arrange(list(order), lambda key: media_mix.of_candidate(catalog.items[key]),
                                  slot.media_balance, 40)
    packet = {}
    for key in order:
        item = catalog.items[key]
        if (catalog.imdb.get(key) in occupied or not eligible_item(item, filters, hidden, signals, slot.media_type, today,
                                                                    slot.include_anime)):
            continue
        licensed = catalog.long_stories.get(key) or catalog.story(key)[0]
        sayings = [s.strip() for s in re.split(r"(?<=[.!?])\s+", licensed) if 45 <= len(s.strip()) <= 210
                   and private.permits(s)]
        if not sayings:
            continue
        ref = f"{kind[0].upper()}{len(packet) + 1:02d}"
        evidence = catalog.evidence.item(key)
        packet[ref] = Story(item.key, {f"{ref}.{n}": text for n, text in enumerate(sayings[:2], 1)},
                            tuple(sorted({label for label in (item.title, item.original_title) if label})),
                            diagnostic_label=(evidence[1].get("label") if evidence else None))
        if len(packet) == 40:
            break
    return packet


def watched_keys(signals):
    return signals.watched | (signals.completed or frozenset()) | signals.started_series | signals.in_progress


def diagnostic_exclusions(signals):
    return watched_keys(signals) | frozenset(item.key for item in (*signals.seeds, *signals.recent))


def watched_names(signals, store, catalog, now, watch_names=None):
    """Every local name of every watched, completed, started or in-progress title, so that none is sent; None when
    any such title has no local name at all (the request is then refused). Sources: the identity cache, the
    discovery library, the story archive and (0.13.1) the local tracker cache."""
    watch_names = watch_names or {}
    watched = watched_keys(signals)
    known = store.identities_get(watched, now, include_expired=True)
    names = set()
    for key in watched:
        evidence = catalog.evidence.item(str(key))
        identity = known.get(key)
        item = catalog.items.get(str(key))
        aliases = {getattr(identity, "title", None), getattr(item, "title", None),
                   getattr(item, "original_title", None), evidence[1].get("label") if evidence else None,
                   *watch_names.get(str(key), ())}
        aliases -= {None, ""}
        if not aliases:
            return None
        names.update(aliases)
    return names


def propose(client, store, clock, slot, settings, signals, now, peers, *, budget, scope, workspace, meter=None,
            watch_names=None, diagnostics=None):
    """Build an opaque request from the authenticated, independent story archive only.

    ``watch_names`` maps media keys ("movie/603") to the names the local tracker cache holds for them. Every watched,
    completed, started or in-progress title must be named by some local source, so that its name can be withheld
    from the request; one unnamed title still blocks the request (watch_exclusions_unverified)."""
    from discovery.local_retrieval import Catalog

    if not supported_configuration(slot, settings) or store.path == ":memory:":
        return (), "unsupported_constraints"
    try:
        archive = Path(os.environ.get("CURATA_LOCAL_RETRIEVAL_STORIES", DEFAULT_STORIES))
        info = archive.stat()
        library = runtime.default()
        session = library.session() if library and verified_archive(archive, info.st_size, info.st_mtime_ns) else None
        if session is None:
            return (), "licensed_evidence_unavailable"
        today = datetime.fromtimestamp(now, timezone.utc).date()
        catalog = Catalog(store, session, now, today, archive, editorial_metadata=True)
        names = watched_names(signals, store, catalog, now, watch_names)
        if names is None:
            return (), "watch_exclusions_unverified"
        private = PrivateTitles(signals, names=names)
        packet = curated_packet(catalog, signals, slot, settings, today, {p["id"] for p in peers}, private)
        if len(packet) < 16:
            return (), "licensed_evidence_unavailable"
        pool = prequalify_pool(packet, catalog.editorial_facts, catalog.evidence, slot.media_type, today)
        encoder = session.encoder_factory() if session.encoder_factory else None
        replies, code = editorial_provider.request(client, store, clock, packet, private, budget, scope, workspace,
                                                   meter, pool=pool)
        if diagnostics is not None:
            diagnostics["packet"] = {"candidates": len(packet), "licensed_passages": sum(len(item.passages) for item in packet.values()),
                                     "story_archive_sha256": STORY_SHA256}
            if pool:
                diagnostics["packet"]["pool"] = {"ref": POOL_REF, "members": len(pool.refs), "claims": pool.theme.claims()}
            diagnostics["proposals"] = []
        if not replies:
            return (), code
        validation = Validator(packet, encoder, private, metadata=catalog.editorial_facts, identities=catalog.imdb,
                               diagnostic_exclusions=diagnostic_exclusions(signals), today=today, pool=pool)
        reviewed, cores = [], []
        for position, row in enumerate(replies, 1):
            audit = {"position": position} if diagnostics is not None else None
            core, reason = validation.review(row, slot.media_type, diagnostics=audit)
            reviewed.append(reason)
            if core:
                if settings["supplement_with_standard"]:
                    core = validation.supplement(core, catalog)
                cores.append(core)
            if audit is not None:
                audit["ready_for_composition"] = core is not None
                diagnostics["proposals"].append(audit)
        return tuple(cores), ", ".join(reviewed)
    except (OSError, sqlite3.DatabaseError, ValueError, TypeError, AttributeError, KeyError, RuntimeError, OverflowError) as error:
        logging.getLogger(__name__).warning("Editorial proposal unavailable (%s)", type(error).__name__)
        return (), "local_validation_unavailable"


def source_counts(status, ai=0, standard=0):
    return {"ai_selected": ai, "standard_supplements": standard, "status": status}


def fallback(row, settings, result, previous, *, unavailable):
    if settings["ai_minimum"] > settings["target"]:
        return "minimum_unreachable"
    if not settings["supplement_with_standard"]:
        return "ai_unavailable" if unavailable else "no_verified_core"
    if result is None or not result.items:
        return "ai_unavailable" if unavailable else "no_verified_core"
    previous_ai = (previous or {}).get("attribution") or ((previous or {}).get("explanation") or {}).get("attribution") or {}
    if row.get("theme") or row.get("name") or previous_ai.get("ai_selected"):
        return "theme_unverified"
    instruction = settings.get("instruction")
    followed = result.provenance.get("instruction") or {}
    preference = str(instruction).strip().casefold()
    soft_preference = bool(re.fullmatch(r"(?:favor|favour|prefer) [a-z -]+", preference)
                           and not re.search(r"\b(?:no|not|never|only|except|avoid|exclude|without|must|under|over|from|before|after)\b",
                                             preference))
    if instruction and followed.get("followed") is not True and not soft_preference:
        return "theme_unverified"
    if len(result.items) < settings["ai_minimum"]:
        return "minimum_unmet"
    return "standard_fallback"


def generate(core, slot, settings, signals, cache, now, standard, peers, recent, *, diagnostics=None):
    """Apply the published constraints before constructing a new preview row.

    Unsupported availability and written constraints go through the established
    Standard paths. Neither the core nor its tail may bypass those checks.
    """
    filters = slot.filters or Filters()
    if core.medium is not slot.media_type or not supported_configuration(slot, settings):
        return None
    private = PrivateTitles(names=[seed.title for seed in (*signals.seeds, *signals.recent)])
    if not core.title.strip() or not private.permits(core.title) or not private.permits(core.connection):
        return None
    library = runtime.default()
    if library is None or cache.path == ":memory:":
        return None
    try:
        from discovery.local_retrieval import Catalog

        session = library.session()
        if not session:
            return None
        today = datetime.fromtimestamp(now, timezone.utc).date()
        catalog = Catalog(cache, session, now, today, os.environ.get("CURATA_LOCAL_RETRIEVAL_STORIES", DEFAULT_STORIES),
                          editorial_metadata=core.metadata is not None)
        hidden = hidden_items(signals, slot, settings)
        taste = signals if settings["source"] in {"tracker", "adaptive"} else PreferenceSignals()
        ranked = rank_supplements(catalog, core, taste, today=today) if settings["supplement_with_standard"] else {}
        verified, franchises = {}, {}
        decisions = {} if diagnostics is not None else None
        for key in set(core.picks) | ranked.keys():
            item = catalog.items.get(str(key))
            imdb = catalog.imdb.get(str(key))
            if not imdb or not item or item.key.media_type is not core.medium:
                if decisions is not None and key in core.picks:
                    decisions[str(key)] = "identity_unverified"
                continue
            if not eligible_item(item, filters, hidden, signals, core.medium, today, slot.include_anime):
                if decisions is not None and key in core.picks:
                    decisions[str(key)] = "hard_constraints"
                continue
            if core.metadata and core.metadata.failures(catalog.editorial_facts.get(str(key)), today):
                if decisions is not None and key in core.picks:
                    decisions[str(key)] = "metadata_no_longer_verified"
                continue
            verified[key] = RowItem(key, imdb, imdb, item.title, item.year, 0, ranked.get(key, 0.0), {},
                                   ("local_story" if core.narrative else "local_metadata",), item.poster_path)
            if franchise := catalog.franchise(str(key)):
                franchises[key] = franchise
        previous = set(recent)
        base = list(standard.items) if standard else []
        by_imdb = {imdb: key for key, imdb in catalog.imdb.items()}
        occupied = [] if settings["duplicates"] == "allow" else peers
        composition = compose_shelf(core, verified, (key for key in ranked if key in verified), target=slot.size,
                                    minimum=settings["ai_minimum"], supplement=settings["supplement_with_standard"],
                                    excluded=hidden, occupied_ids=[c["id"] for c in occupied],
                                    occupied_titles=[c["name"] for c in occupied], franchises=franchises,
                                    occupied_franchises=[catalog.franchise(by_imdb[c["id"]]) for c in occupied
                                                         if c["id"] in by_imdb],
                                    recent_ids=previous, head_repeat_budget=sum(i.stremio_id in previous for i in base[:5]),
                                    repeat_budget=sum(i.stremio_id in previous for i in base), decisions=decisions)
        if diagnostics is not None:
            excluded = {str(key) for key in diagnostic_exclusions(signals)}
            diagnostics.update(status=composition.status, supplement_enabled=settings["supplement_with_standard"],
                               supplement_candidates=sum(key in verified for key in ranked),
                               decisions=[{"key": key, "decision": value} for key, value in list(decisions.items())[:100]
                                          if key not in excluded],
                               final=[{"key": str(item.key), "imdb": item.imdb_id, "source": item.sources[-1]}
                                      for item in composition.items if str(item.key) not in excluded])
        return composition
    except (OSError, sqlite3.DatabaseError, ValueError, TypeError, KeyError, OverflowError) as error:
        logging.getLogger(__name__).warning("Editorial shelf verification failed (%s)", type(error).__name__)
        return None


def to_result(profile, group, generation, slot, now, core, composition, *, explicit_name=None):
    name, reason = final_copy(core, composition.items, name=explicit_name)
    proof = {"name": name, "reason": reason, "ids": [item.stremio_id for item in composition.items]}
    return RowResult(profile, group, slot.key, generation, slot.media_type, "top_picks", 1,
                     {"editorial": name}, name, composition.items, now, "editorial",
                     provenance={"editorial": composition.attribution(), "fill": {"limited_by": "matches"},
                                 "editorial_snapshot": proof,
                                 "theme": {"source": "reviewed_editorial", "reason": reason}})
