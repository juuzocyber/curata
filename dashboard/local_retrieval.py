"""Bridge Standard Discover results to the cache-only candidate-first selector."""

from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import sqlite3

from discovery import media_mix
from discovery.filters import Filters
from discovery.model import MediaKey, RowItem, RowStatus
from discovery.semantic import runtime
from .themes import automatic_shelf, group_intent, predefined_theme_pool

SOURCE = "candidate-first"
DEFAULT_STORIES = Path(__file__).resolve().parents[1] / "discovery" / "evidence" / "stories.sqlite3"


def enabled():
    return os.environ.get("CURATA_LOCAL_RETRIEVAL", "0") == "1"


def allowed_for(purpose, baseline):
    source = (baseline or {}).get("source") or {}
    return enabled() and (purpose == "draft" or source.get("retrieval") == SOURCE)


def _row(slot, title, kind, target, items, *, eligible=False, rule=None):
    return {"slot": slot, "title": title, "media": kind, "target": target,
            "found": len(items), "items": items, "eligible": eligible, "editorial_by": rule}


def _result_row(result):
    items = [{"key": str(item.key), "title": item.title} for item in result.items]
    return _row(result.row_key, result.title, result.media_type.value, len(items), items,
                rule=result.provenance.get("local_retrieval"))


def _card_row(card):
    items = [{"key": "external/" + item["id"], "title": item.get("name", "")}
             for item in card.get("items", ()) if item.get("id")]
    return _row(card["id"], card.get("name", ""), card["type"], card.get("target", len(items)), items)


def _history_pages(history, refs, group, generation):
    by_group = defaultdict(lambda: defaultdict(dict))
    for result in history:
        if result.group == group and result.generation >= generation:
            continue
        by_group[result.group][result.generation][result.row_key] = _result_row(result)
    for key, results in refs.items():
        for result in results:
            if key != group or result.generation < generation:
                by_group[key][result.generation][result.row_key] = _result_row(result)
    # Count prior visits per group, independent of other groups' schedules.
    pages = [[] for _ in range(6)]
    for by_generation in by_group.values():
        for age, number in enumerate(sorted(by_generation, reverse=True)[:len(pages)]):
            pages[-1-age].extend(by_generation[number].values())
    return pages


def _eligible(row, opts, result, slot, ai_rows, objective):
    if (not result or result.status is RowStatus.LAST_GOOD or row["id"] in ai_rows or slot is None
            or opts["source"] not in {"adaptive", "tracker"}
            or row.get("name") or row.get("theme") or row.get("instruction") or opts.get("instruction")
            or slot.fixed_theme or not automatic_shelf(row, opts) or predefined_theme_pool(row)
            or result.recipe_id in objective or not result.items):
        return False
    filters = slot.filters or Filters()
    # These criteria require provider-side verification. The local pool cannot prove them.
    return not (filters.keywords or filters.keywords_none or filters.companies or filters.people
                or filters.runtime_min is not None or filters.runtime_max is not None)


def improve(group, rows, cards, generated, slots, options, ai_rows, signals, cache, history, refs, generation, now,
            *, peer_cards=(), next_cards=(), choice_models=None):
    if signals.empty or group.get("standalone") or group_intent(group["settings"]).kind != "discover":
        return generated
    from discovery import local_retrieval as ranking
    results = {result.row_key: result for result in generated}
    standard = []
    candidates = {}
    for row in rows:
        key = row["id"]
        result = results.get(key)
        slot = slots.get(key, (None,))[0]
        page_row = _result_row(result) if result else _card_row(cards[key])
        page_row["title"] = cards[key]["name"]
        page_row["target"] = cards[key].get("target", page_row["target"])
        page_row["eligible"] = _eligible(row, options[key], result, slot, ai_rows, ranking.OBJECTIVE)
        if page_row["eligible"]:
            candidates[key] = slot
            page_row["minimum"] = slot.min_items or 0
            page_row["repetition"] = options[key]["repetition"]
        standard.append(page_row)
    if not candidates:
        return generated
    # Preserve every already-rendered sibling in the whole-page allocation context.
    visible_peer_keys = set()
    for key, values in refs.items():
        if key != group["id"]:
            standard.extend(_result_row(result) for result in values)
            visible_peer_keys.update(result.row_key for result in values)
    standard.extend(_card_row(card) for card in peer_cards if card["id"] not in visible_peer_keys)
    runtime_library = runtime.default()
    if runtime_library is None or cache.path == ":memory:":
        return generated
    try:
        session = runtime_library.session()
        if session is None:
            return generated
        today = datetime.fromtimestamp(now, timezone.utc).date()
        catalog = ranking.Catalog(cache, session, now, today, os.environ.get("CURATA_LOCAL_RETRIEVAL_STORIES", DEFAULT_STORIES))
        by_imdb = {imdb: key for key, imdb in catalog.imdb.items()}
        for base in standard:
            for item in base["items"]:
                if item["key"].startswith("external/"):
                    item["key"] = by_imdb.get(item["key"].removeprefix("external/"), item["key"])
        previous = _history_pages(history, refs, group["id"], generation)
        options_by_medium, chosen_cards = {}, {}
        for kind, index in ranking.indexes(standard).items():
            if index is None:
                continue
            base = standard[index]
            slot = candidates[base["slot"]]
            filters = slot.filters or Filters()
            found = ranking.retrieve(catalog, signals, kind)
            pool = ranking.supply(catalog, signals, found, kind, standard, base["target"], previous)
            allowed = [key for key in pool["keys"] if
                       (not filters.countries or catalog.items[key].countries) and filters.matches(catalog.items[key], today)
                       and (slot.include_anime or catalog.items[key].genre_ids or
                            (catalog.items[key].original_language != "ja" and "JP" not in catalog.items[key].countries))
                       and (slot.include_anime or not media_mix.candidate_is_anime(catalog.items[key]))]
            if model := (choice_models or {}).get(base["slot"]):
                # The candidate-first lane has an ordinal ranking. Limit movement
                # to close neighbours, before enforcing the configured origin mix.
                from discovery.choice_model import TITLE_LIMIT
                order = {key: i for i, key in enumerate(allowed)}
                allowed.sort(key=lambda k: order[k] / 30 - TITLE_LIMIT * model.score(
                    model.features(catalog.items[k], session)))
            if slot.media_balance != "personalized" and not (filters.languages or filters.countries):
                # P13: the same bounded re-ranking as Standard rows (a broad, unconstrained Discover shelf)
                allowed = media_mix.arrange(allowed, lambda key: media_mix.of_candidate(catalog.items[key]),
                                            slot.media_balance, base["target"])
            options_by_medium[kind] = ranking.local_options(catalog, allowed, base["target"])
            chosen_cards.update({key: catalog.card(key, found) for key in allowed})
        future = [_card_row(card) for card in next_cards]
        for base in future:
            for item in base["items"]:
                item["key"] = by_imdb.get(item["key"].removeprefix("external/"), item["key"])
        selected = ranking.choose(standard, options_by_medium, chosen_cards, catalog, previous, previous,
                                  policy="balanced", next_standard=future)
    except (OSError, sqlite3.DatabaseError, ValueError, TypeError, OverflowError, KeyError) as error:
        logging.getLogger(__name__).warning("Candidate-first fallback (%s)", type(error).__name__)
        return generated

    replacements = {}
    for before, after in zip(standard, selected):
        if before is after or not before["eligible"]:
            continue
        key = before["slot"]
        old = results[key]
        items = []
        for rank, card in enumerate(after["items"], 1):
            candidate = catalog.items[card["key"]]
            imdb = catalog.imdb[card["key"]]
            items.append(RowItem(MediaKey.parse(card["key"]), imdb, imdb, card["title"], card["year"], rank,
                                 card["affinity"], {"local_affinity": card["affinity"]},
                                 tuple(card["sources"]), candidate.poster_path))
        rule = after["editorial_by"]
        provenance = {"local_retrieval": rule, "fill": {"limited_by": "matches"},
                      "theme": {"mode": "auto", "source": "local_retrieval",
                                "reason": "Verified titles selected from your interests on this server."}}
        replacements[key] = replace(old, title=after["title"], items=tuple(items), recipe_id="top_picks",
                                    recipe_version=1, params={"local_retrieval": rule, "theme": after["title"]},
                                    status=RowStatus.FRESH, provenance=provenance)
    return [replacements.get(row.row_key, row) for row in generated]
