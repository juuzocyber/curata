"""Studio-only dynamic shelf comparison over an already generated Standard page."""
from copy import copy
from dataclasses import replace
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
from weakref import ref

from discovery import direct_shelves, page_selection
from discovery.dynamic_shelves import Page, Pool, subjects_of
from discovery.filters import Filters
from discovery.model import RowStatus
from discovery.review_policy import variant
from discovery.semantic import runtime
from discovery.shelf_catalog import Catalog
from discovery.shelf_names import idea
from .local_retrieval import DEFAULT_STORIES
from .themes import automatic_shelf, group_intent, predefined_theme_pool


_PROTECTED = {"more_like_these", "top_picks", "actor", "director", "person", "studio", "network",
              "franchise", "collection", "curated_set", "trending", "popular", "upcoming", "new_releases",
              "top_rated_decade", "crowd_pleasers"}
_RANKED = {"top_picks", "top_rated_decade"}


def _stories_version(stories):
    if not stories:
        return None
    path = Path(stories).resolve()
    if not path.is_file():
        return None
    # Reuse only stable, packaged SQLite files. An in-progress update may be in a sidecar.
    if any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-journal")):
        return object()
    stat = path.stat()
    return path, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _same_works(previous, current):
    # Preserve order as well as membership: a repeated library QID can affect which work gets its story.
    return (len(previous.items) == len(current.items)
            and all(a.item == b.item and a.identity == b.identity
                    for a, b in zip(previous.items.values(), current.items.values())))


class ForecastInventory:
    """One read-only inventory for the most recent clock step in one frozen comparison."""

    def __init__(self, store, *, previous=None):
        self.store = store
        self.required_snapshot = None
        self.clear()
        if previous is not None:
            self._last, self._snapshot, self._source = previous

    def detached(self):
        """Carry only checked public works into a new request. Never carry the same-clock shortcut."""
        if self._snapshot is not None:
            return self._last, self._snapshot, self._source

    def clear(self):
        self._last = self._when = self._snapshot = self._source = None

    def catalog(self, now, today):
        library = runtime.default()
        try:
            session = library.session() if library else None
            snapshot = session.snapshot if session is not None else None
            stories = os.environ.get("CURATA_LOCAL_RETRIEVAL_STORIES", DEFAULT_STORIES)
            source = (variant(), _stories_version(stories)) if snapshot is not None else None
        except Exception:
            self.clear()
            return Catalog(self.store, now, today)

        previous = self._last
        if source != self._source or (self._snapshot is not None and self._snapshot() is not snapshot):
            previous = None
        if previous is not None and self._when == (now, today):
            result = copy(previous)
            result.snapshot = snapshot
            return result

        # Ask the store at each new instant. Identity expiry, hard age, future provider pages,
        # release dates, observed IDs and recommendation edges all use the new clock.
        result = Catalog(self.store, now, today, previous=previous)
        self.clear()
        if snapshot is not None:
            if previous is not None and (result.items is previous.items or _same_works(previous, result)):
                result.items, result.text, result.snapshot = previous.items, previous.text, snapshot
            else:
                try:
                    result.enrich(snapshot, stories)
                except Exception:  # Never retain a partial enrichment or a transient failure.
                    return Catalog(self.store, now, today)
            try:
                self._snapshot = ref(snapshot)
            except TypeError:
                return result
        # Keep no library mapping alive after removal. Pools, signals and decisions remain group-local.
        self._last = copy(result)
        self._last.snapshot = None
        self._source, self._when = source, (now, today)
        return result


def watch_depth(group, row, opts, slot, old, ai_rows):
    """Only an unrestricted automatic slot can try another watched title."""
    return (old.recipe_id in {"more_like", "more_like_these"}
            and old.status in {RowStatus.FRESH, RowStatus.FALLBACK}
            and row["recipe"] == "composed" and not (set(row.get("overrides") or ()) - {"target"})
            and slot.size >= 20 and 0 < len(old.items) < slot.size
            and not group.get("standalone") and group_intent(group["settings"]).kind == "for_you"
            and opts.get("source") in {"tracker", "adaptive"}
            and opts.get("duplicates") == slot.duplicates == "avoid"
            and not (slot.filters or opts.get("fixed_interests") or old.provenance.get("instruction")
                     or old.provenance.get("editorial_snapshot") or _keep(group, row, opts, slot, None, ai_rows)))


def _keep(group, row, opts, slot, old, ai_rows):
    settings = group["settings"]
    if (row["id"] in ai_rows or row["mode"] == "ai" or opts.get("ai_editorial")
            or opts.get("engine") == "ai"):
        return "Only Standard Discovery participates."
    if (settings.get("policy") == "static" or not automatic_shelf(row, opts) or predefined_theme_pool(row)
            or row.get("name") or row.get("theme") or row.get("instruction") or opts.get("instruction")
            or settings.get("instruction") or row.get("items")):
        return "Kept your fixed, labeled or configured shelf."
    # Only a spontaneous ranking in an automatic slot can reach the
    # synthetic audience check below. Owner-selected rankings stay fixed.
    automatic_top = (old and old.recipe_id in _RANKED and row.get("recipe") == "composed"
                     and not opts.get("fixed_interests") and not old.provenance.get("instruction")
                     and not old.provenance.get("editorial_snapshot"))
    if (group_intent(settings).kind == "trending" or opts.get("intent") == "trending"
            or old and old.recipe_id in _PROTECTED and not automatic_top):
        return "Kept the chart, direct recommendation or spotlight."
    if slot and (slot.fixed_theme or slot.theme_pool or slot.instruction or slot.constraints or slot.mode != "auto"):
        return "Kept the configured theme."
    if slot:
        f = slot.filters
        if (slot.source_params or opts.get("availability") or opts.get("providers")
                or f and (f.keywords or f.keywords_none or f.companies or f.people)):
            return "These restrictions require provider verification."
    if old and old.status is RowStatus.LAST_GOOD:
        return "Kept the previously verified shelf."
    return ""


def _matches_peer(card, result):
    """A held row can be older than this group. Check the actual displayed selection."""
    items = card.get("items", ())
    return (card.get("mode") not in {"manual", "pinned"}
            and card.get("type") == result.media_type.value
            and card.get("group_id", result.group) == result.group
            and card.get("generation", result.generation) == result.generation
            and card.get("name") == (result.provenance.get("display_title") or result.title)
            and len(items) == len(result.items) > 0
            and all(i.get("id") == r.stremio_id and i.get("name", r.title) == r.title
                    and str(i.get("year", i.get("releaseInfo", r.year)) or "") == str(r.year or "")
                    for i, r in zip(items, result.items)))


def _page(group, key, cards, results, history, refs, generation, depth, peers, upcoming):
    page = Page()
    visible = {c["id"]: c for c in (*peers, *cards.values())}
    # Later reservations still block collisions, but only current cards can
    # establish redundancy. Earlier replacements supersede their old cards.
    for row_id, card in visible.items():
        if row_id == key:
            continue
        result = results.get(row_id)
        if result:
            page.visible.update((result.media_type.value, i.stremio_id) for i in result.items)
        else:
            page.visible.update((card.get("type"), i["id"]) for i in card.get("items", ()) if i.get("id"))
    previous = {}
    peer_tags = {}
    for group_id, batch in refs.items():
        for result in batch:
            if group_id != group["id"]:
                tags = result.provenance.get("dynamic_shelf", {}).get("requires", ())
                row_id = result.row_key
                if row_id not in visible:
                    page.add(result.title, (i.stremio_id for i in result.items), (i.title for i in result.items), tags)
                elif (row_id not in cards and row_id not in results and result.group == group_id
                      and (key not in results or result.profile == results[key].profile)
                      and _matches_peer(visible[row_id], result)):
                    # Count a visible peer once. Conflicting references cannot establish its theme.
                    peer_tags[row_id] = tags if peer_tags.get(row_id, tags) == tags else ()
            previous[result.row_key, result.generation] = result
    for card in (*visible.values(), *upcoming):
        if card["id"] == key and card not in upcoming:
            continue
        items = card.get("items", ())
        # Count matched peers once without importing extra themes into the visible page.
        if tags := peer_tags.pop(card["id"], ()):
            page.count_language_pair(tags)
        page.add(card.get("name", ""), (i["id"] for i in items if i.get("id")), (i.get("name") for i in items))
    for result in results.values():
        if result.row_key != key:
            tags = result.provenance.get("dynamic_shelf", {}).get("requires", ())
            page.add(result.title, (i.stremio_id for i in result.items), (i.title for i in result.items), tags)
    if depth:
        previous.update({(r.row_key, r.generation): r for r in history})
        latest = {group["id"]: generation - 1}
        for result in previous.values():
            if result.group != group["id"]:
                latest[result.group] = max(latest.get(result.group, -1), result.generation)
        for result in previous.values():
            if result.generation <= latest[result.group]:
                page.displayed.update(i.stremio_id for i in result.items)
            if 0 <= latest[result.group] - result.generation < depth:
                page.recent.update(i.stremio_id for i in result.items)
                page.recent_names.add(idea(result.provenance.get("display_title") or result.title))
                tags = result.provenance.get("dynamic_shelf", {}).get("requires", ())
                page.recent_subjects.update(subjects_of(result.title, tags))
    return page


def _composed(old, best, items):
    proof = {"premise": best.title, "requires": list(best.tags), "proofs": [best.members[i.key] for i in items]}
    provenance = {"dynamic_shelf": proof, "fill": {"limited_by": "matches"},
                  "theme": {"mode": "auto", "source": "dynamic_shelf", "reason": best.why}}
    return replace(old, title=best.title, items=items, recipe_id="composed", recipe_version=1,
                   params={"title": best.title}, status=RowStatus.FRESH, provenance=provenance)


def improve(group, rows, cards, generated, slots, options, ai_rows, signals, cache, history, refs, generation, now,
            *, peer_cards=(), next_cards=(), diagnostics=None, defer_direct=None, missing=None, choice_models=None,
            depth=()):
    """Return new RowResults for supported slots only. Never alter the control or its history."""
    reports = {} if diagnostics is None else diagnostics
    results = {result.row_key: result for result in generated}
    editable = {}
    series = set()
    for row in rows:
        key = row["id"]
        opts = options[key]
        slot, tracked = slots[key][:2] if key in slots else (None, False)
        old = results.get(key)
        report = reports[key] = {"target": opts["target"], "decision": "fallback", "eligible": 0, "retrieved": 0,
                                 "semantic": False, "proposals": []}
        if (reason := _keep(group, row, opts, slot, old, ai_rows)) and not (
                key in depth and old and slot and watch_depth(group, row, opts, slot, old, ai_rows)):
            report.update(decision="protected", reason=reason)
        elif old and old.recipe_id in _RANKED and (
                not getattr(cache, "editor", None) or not page_selection.IDEAS or not tracked
                or opts["source"] not in {"tracker", "adaptive"} or cards[key]["name"] != old.title):
            report.update(decision="protected", reason="Kept the ranked shelf.")
        elif old and old.recipe_id == "more_like" and (
                not tracked or opts["source"] not in {"tracker", "adaptive"} or row.get("recipe") == "more_like"
                or cards[key]["name"] != old.title or not direct_shelves.automatic(old, signals)):
            report.update(decision="protected", reason="Kept the direct recommendation.")
        elif not slot or not old or not old.items and not (
                page_selection.RECOVER_UNAVAILABLE and getattr(cache, "editor", None)
                and missing and missing.get(key) is old):
            report.update(reason="No Standard result available to compare.")
        elif (old.media_type != slot.media_type or old.group != group["id"] or old.generation != generation
              or slot.size != opts["target"] or len(old.items) > slot.size):
            report.update(reason="The saved shelf belongs to a different configuration.")
        elif signals.avoid_keywords:
            report.update(reason="Keyword exclusions require provider verification.")
        else:
            editable[key] = (slot, tracked and opts["source"] in {"tracker", "adaptive"})
            if (tracked and slot.media_type.value == "series" and row.get("recipe") == "composed"
                    and old.recipe_id != "more_like"
                    and cards[key]["name"] == (old.provenance.get("display_title") or old.title)):
                series.add(key)
    if not editable:
        return generated
    today = datetime.fromtimestamp(now, timezone.utc).date()
    try:
        inventory = cache if isinstance(cache, ForecastInventory) else ForecastInventory(cache)
        editor = getattr(inventory, "editor", None)
        catalog = inventory.catalog(now, today)
        if (inventory.required_snapshot is not None
                and inventory.required_snapshot is not catalog.snapshot):
            return generated
        pools = {}
        ballots = {}
        # Keep the Standard direct rows reserved while allocating ordinary shelves.
        direct = []
        configured = {row["id"]: row for row in rows}
        for key, (slot, tracked) in editable.items():
            row = configured[key]
            model = (choice_models or {}).get(key)
            pair = slot.media_type, tracked, model
            if pair not in pools:
                taste = signals if tracked else replace(signals.exclusions_only(), avoid_genres=signals.avoid_genres,
                                                        avoid_languages=signals.avoid_languages)
                pools[pair] = Pool(catalog, slot.media_type, taste, use_tracker=tracked, model=model,
                                   stories=editor is not None and page_selection.IDEAS)
            old, opts, report = results[key], options[key], reports[key]
            if (editor and hasattr(editor, "automatic") and tracked and pools[pair].stories
                    and not group.get("standalone") and group_intent(group["settings"]).kind in {"for_you", "discover"}
                    and row["recipe"] == "composed" and not opts.get("fixed_interests")
                    and opts["duplicates"] == slot.duplicates == "avoid" and not cards[key].get("mix_genre")
                    and not old.provenance.get("instruction") and not old.provenance.get("editorial_snapshot")
                    and not (slot.filters and slot.filters.genres)):
                from .standard_choices import Automatic
                editor.automatic[key] = Automatic(group, pools[pair], slot, opts, history, refs, today, next_cards,
                                                  watch=key in depth)
            if old.recipe_id == "more_like_these":
                # Only the final watch comparison applies. Never enter the general theme editor.
                continue
            if (key in series and editor and page_selection.IDEAS and not missing and tracked
                    and pools[pair].family and hasattr(editor, "series_checks")):
                held = _page(group, key, cards, results, history, refs, generation, opts["repetition"],
                             peer_cards, next_cards)
                editor.series_checks[key] = page_selection.Ballot(old, pools[pair], slot, opts, held, [], today)
            # The cache-only Discover fallback uses the top_picks storage
            # format. It is not an owner-selected ranking. Keep its original
            # titles unless a full, verified story wins a page comparison.
            fallback = (old.recipe_id == "top_picks" and old.provenance.get("local_retrieval") == "local-direct"
                        and row.get("recipe") == "composed" and group_intent(group["settings"]).kind == "discover"
                        and not missing and not pools[pair].family and not pools[pair].audiences)
            if old.recipe_id in _RANKED:
                from discovery import family_options
                if (not (fallback or family_options.needs_alternative(pools[pair], slot, opts, old))
                        or not all(direct_shelves._verified(i, pools[pair]) for i in old.items)):
                    report.update(decision="protected", reason="Kept the ranked shelf.")
                    continue
            if old.recipe_id == "more_like":
                report.update(decision="protected", reason="Kept Standard until all reservations could be checked.")
                direct.append((key, pools[pair], slot, opts, old, report))
                continue
            page = _page(group, key, cards, results, history, refs, generation, opts["repetition"], peer_cards, next_cards)
            choices = []
            kwargs = {"collect": choices, "ideas": page_selection.IDEAS} if editor else {}
            selection = pools[pair].choose(slot, opts, today, page, old, report, **kwargs)
            # Two watches do not unlock the general page optimizer. Retain
            # the chronology and future holds for one narrower comparison
            # after the other automatic rows have settled.
            pool = pools[pair]
            if (editor and hasattr(editor, "focused") and pool.stories and tracked
                    and len(pool.anchors) == 2 and not pool.family and not pool.audiences
                    and not missing and not generation and not group.get("standalone")
                    and row["recipe"] == "composed" and not (set(row.get("overrides") or ()) - {"target"})
                    and group_intent(group["settings"]).kind in {"for_you", "discover"}
                    and not opts.get("fixed_interests")
                    and (not slot.filters or slot.filters == Filters(exclude=slot.filters.exclude))
                    and opts["duplicates"] == slot.duplicates == "avoid"
                    and not old.provenance.get("editorial_snapshot") and not old.provenance.get("instruction")):
                held = _page(group, key, {}, {}, history, refs, generation, opts["repetition"], (), next_cards)
                editor.focused[key] = page_selection.Ballot(old, pool, slot, opts, held, choices, today)
            if fallback:
                if any("story" in proposal.tags for _, proposal, _ in choices):
                    ballots[key] = page_selection.Ballot(old, pools[pair], slot, opts, page, choices, today)
                continue
            if editor and not selection and not missing:
                from discovery import shelf_repairs
                selection = shelf_repairs.dispersed(pools[pair], slot, opts, today, page, old)
            if missing and not selection and choices:
                _, best, items = min(choices, key=lambda c: (-c[0], c[1].title))
                selection = best, items
            if editor and missing and missing.get(key) is old and not selection:
                from discovery import factual_recovery
                selection = factual_recovery.choose(pools[pair], slot, opts, today, page, old)
            if editor and choices and not missing:
                ballots[key] = page_selection.Ballot(old, pools[pair], slot, opts, page, choices, today)
            if (editor and hasattr(editor, "partial_concepts") and not missing and not selection
                    and generation > 0 and tracked and old.recipe_id == "concept" and old.items
                    and len(old.items) < slot.size and row["recipe"] == "composed" and not slot.filters
                    and not opts.get("fixed_interests") and not old.provenance.get("editorial_snapshot")
                    and not old.provenance.get("instruction")):
                editor.partial_concepts[key] = page_selection.Ballot(
                    old, pools[pair], slot, opts, page, choices, today)
            # A lower automatic shelf may already reserve the only relevant
            # heading. Keep the opening even when its own menu was empty.
            if (editor and hasattr(editor, "openings") and not missing and tracked
                    and slot.media_type.value == "movie" and row["recipe"] == "composed"
                    and not group.get("standalone") and not row.get("overrides")
                    and group_intent(group["settings"]).kind in {"for_you", "discover"}
                    and not opts.get("fixed_interests") and not slot.filters
                    and opts["duplicates"] == "avoid" and slot.duplicates == "avoid"
                    and not pools[pair].family and not pools[pair].audiences
                    and (0 < len(pool.anchors) < 3 or (not generation and pool.concentrated))):
                opening_page = page
                if not generation and refs:
                    # Earlier batches of this very draft appear in refs. They
                    # remain visible reservations, not prior displays. Never
                    # clear an older result merely because its ID matches.
                    prior = {g: [r for r in batch if r.row_key not in editor.openings
                                 or r is not editor.openings[r.row_key].old] for g, batch in refs.items()}
                    opening_page = _page(group, key, cards, results, history, prior, generation,
                                         opts["repetition"], peer_cards, next_cards)
                editor.openings[key] = page_selection.Ballot(old, pools[pair], slot, opts, opening_page, choices, today)
            if not selection:
                reason = ("No verified titles in this format." if not report["retrieved"] else
                          "Too few eligible titles after filters and earlier displays." if report["eligible"] < slot.size else
                          "No distinct, supported idea filled the requested length.")
                report.update(reason=report.get("kept", reason) if report["retrieved"] else reason)
                continue
            best, items = selection
            results[key] = _composed(old, best, items)
            report.update(decision="created", reason=best.why)

        def finish(peers):
            # Rebuild reservations from the completed ordinary results and current
            # peer cards. Keep all future holds and previously allocated direct rows.
            changed = {}
            if editor:
                results.update({key: r for key, r in editor.chosen.items() if key in results})
            for key, pool, slot, opts, old, report in direct:
                page = _page(group, key, cards, results, history, refs, generation, opts["repetition"], peers, next_cards)
                try:
                    # Only the synthetic editor may refine the final ranked direct
                    # shelf. Other rows and all effective reservations are settled.
                    kwargs = {"consider_page": True, "reserve_blend": True} if editor else {}
                    revised = direct_shelves.choose(pool, slot, opts, today, page, old, report, **kwargs)
                    stats = report.get("direct", {})
                    if editor and revised is old and stats.get("mode") == "wider":
                        # Only automatic, unconfigured seeds can reach this branch.
                        # Require a full, independently verified ordinary choice.
                        alternative = None
                        if stats.get("family_context") and page_selection.REPLACE_MIXED_FAMILY_DIRECT:
                            alternative = direct_shelves.family_alternative(
                                pool, slot, opts, today, page, old, ideas=page_selection.IDEAS)
                        elif (stats.get("visible_collision") or page_selection.REPLACE_DISCONNECTED_DIRECT
                              and direct_shelves.disconnected(pool, old, stats)):
                            alternative = pool.choose(slot, opts, today, page, old, {})
                        else:
                            from discovery import shelf_repairs
                            alternative = shelf_repairs.documentary(pool, slot, opts, today, page, old, stats)
                        if alternative:
                            revised = _composed(old, *alternative)
                except Exception as error:
                    logging.getLogger(__name__).warning("Direct shelf unavailable (%s)", type(error).__name__)
                    report.update(decision="fallback", reason="Could not verify the direct recommendation.")
                    if "direct" in report:
                        report["direct"].update(action="kept", added=0)
                    continue
                if revised is not old:
                    results[key] = changed[key] = revised
            return changed

        if editor:
            editor.ballots.update(ballots)
        if direct:
            if defer_direct is None:
                finish(peer_cards)
            else:
                defer_direct.append(finish)
    except Exception as error:
        logging.getLogger(__name__).warning("Dynamic shelves unavailable (%s)", type(error).__name__)
        for key in editable:
            reports[key].update(decision="fallback", reason="Local inventory could not be verified.")
            if "direct" in reports[key]:
                reports[key]["direct"].update(action="kept", added=0)
        return generated
    return [results[r.row_key] for r in generated]
