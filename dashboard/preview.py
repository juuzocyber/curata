"""Read existing rotation snapshots and build isolated discovery previews."""

from contextlib import closing, contextmanager
from time import perf_counter
from dataclasses import replace
from hashlib import sha256
import re
import json
from pathlib import Path
import sqlite3
import time

from discovery import vocab
from discovery.ai.handoff import AIRuntime
from discovery.ai.openrouter import OpenRouterClient, UrllibPostTransport
from discovery.engine import CONTROLLED, DiscoveryEngine, EngineConfig, GroupSpec, RecipeChoice, SlotSpec, WarmPlan, standalone_group
from discovery.filters import Filters, any_of, year_end, year_start
from discovery.model import IdPolicy, MediaKey, MediaType, RowResult
from discovery.net import RetryPolicy, SystemClock
from discovery.recipes import LIBRARY
from discovery.signals import NoSignals, PreferenceSignals
from discovery.storage import DiscoveryStore
from discovery.strategist import theme_identity
from tracker.preferences import TrackerSignals

from .draft import InputError, MEDIA_ID, RECIPE_NAMES, blank_group, blank_row, effective_minimum, media_card, normalize
from .integrations import poster_url, simkl_item_url, tmdb_client
from . import editorial_shelf, local_retrieval, questionnaire
from . import kept_themes
from .themes import automatic_choices, automatic_shelf, custom_choices, group_intent, predefined_theme_pool, watched_choices

MOVIE_RECIPES = ("hidden_gems", "world_cinema", "top_rated_decade", "genre_essentials", "theme", "director", "actor")
SERIES_RECIPES = ("hidden_gems", "world_cinema", "genre_essentials", "theme", "anime", "new_releases")

CAPACITY_REFERENCE = 12          # shelf size the per-shelf request budgets were tuned for
EXTRA_REQUESTS_PER_TITLE = 2     # deeper pages and identity checks for each title above it (bounded: 50 at most)


def capacity_cost(options):
    """Extra provider requests a larger shelf may use for one preview (none at the tuned sizes)."""
    return EXTRA_REQUESTS_PER_TITLE * max(0, min(options.get("target", 0), 50) - CAPACITY_REFERENCE)


def distinct_tail(result, peers, options):
    """Prefer additional choices on broad Discover pages without reshuffling the head."""
    if (options["duplicates"] != "avoid" or options["target"] <= 10 or not peers
            or result.status.value == "last_good" or result.recipe_id != "concept"):
        return result
    items = result.items[:5] + tuple(i for i in result.items[5:] if i.key not in peers)
    if len(items) == len(result.items) or len(items) < max(5, effective_minimum(options)):
        return result
    fill = dict(result.provenance.get("fill") or {})
    fill.update(found=len(items), limited_by="shared", peer_duplicates=len(result.items) - len(items))
    return replace(result, items=tuple(replace(i, rank=n) for n, i in enumerate(items, 1)),
                   provenance={**result.provenance, "fill": fill})


def fill_summary(result, target, *, budget_stopped=False):
    """How full a shelf is, and why it has fewer titles than its target (shown in the Studio, never as an error).

    ``limited_by``: "matches" (every matching title was considered), "shared" (the rest are on other shelves of this
    page), "pages" (Curata's bounded search depth), "budget" (this preview's request budget ran out), "metadata"
    (some metadata could not be loaded; another preview may find more), or None when the shelf is full."""
    found = len(result.items)
    fill = (result.provenance or {}).get("fill") or {}
    limited = None if found >= target else fill.get("limited_by") or "matches"
    if result.status.value == "last_good":
        limited = None if found >= target else "metadata"
    if limited in ("cache", "provider"):
        limited = "budget" if budget_stopped else "metadata"
    return {"target": target, "found": found, "limited_by": limited}


WARM = WarmPlan(lookahead=0, identity_margin=1.3, max_alternatives=8, page_boost=False, fill="size",
                share_requests=True)
EDITOR_WARM = replace(WARM, identity_margin=1.125)
RECOVER_WARM = replace(WARM, identity_margin=1.15, max_alternatives=12)


def request_weight(group):
    return sum(52 + capacity_cost(group["settings"] | row["overrides"]) for row in group["rows"]
               if row.get("mode") not in {"manual", "pinned"})


@contextmanager
def fair_share(requests, group, remaining):
    """Reserve opportunities for the other due groups. Return unused allowance, even on failure."""
    weight = request_weight(group)
    share = requests[0] * weight // max(1, weight + sum(map(request_weight, remaining)))
    reserved = requests[0] - share
    requests[0] = share
    try:
        yield
    finally:
        requests[0] += reserved


def needs_details(slot, result):
    if result is None:
        return True
    evidence = result.provenance or {}
    if result.status.value == "last_good":
        return (evidence.get("retained") or {}).get("replacement_limited_by") == "cache"
    coverage = evidence.get("retrieval") or {}
    if coverage.get("priority_missing", 0):
        return True
    if len(result.items) >= slot.size:
        return False
    # A cache-only concept can have a few verified items and still lack most of its evidence.
    # The winning attempt's "matches" only describes the candidates we could actually inspect.
    if (evidence.get("fill") or {}).get("limited_by") == "cache" or coverage.get("identity_missing", 0) > 0:
        return True
    if slot.mode not in ("auto", "dynamic") or len(result.items) * 5 >= slot.size * 4:
        return False
    return any(a.get("result") == "no_pools" for a in evidence.get("attempts", ()))


def empty_message(facts, *, connected, stopped=None, limited=False, failures=False, exhausted=False):
    if not connected:
        return "Connect TMDB or warm the metadata cache."
    if (stopped or "").startswith("AuthError"):
        return "TMDB declined the credential. Validate it again in Integrations."
    if limited:
        return "TMDB asked Curata to slow down. Wait before retrying this shelf."
    if failures or (stopped or "").startswith("CircuitOpen"):
        return "TMDB is temporarily unavailable. Try this shelf again later."
    if exhausted or (stopped or "").startswith("BudgetExhausted"):
        return "This preview reached its request allowance. Retry this shelf to continue with cached results."
    reasons = facts.get("reasons", {})
    shortage = facts.get("shortage", {})
    if shortage.get("identity"):
        return "Curata couldn't verify enough matching titles. Retry this shelf to check more identities."
    if shortage.get("watched"):
        return "Most matching titles are already watched. Check the watched exclusions for this shelf."
    if reasons.get("no_pools") or reasons.get("entity") or shortage.get("metadata"):
        return "Some metadata is still missing. Retry this shelf when TMDB is available."
    if reasons.get("unsatisfiable") or reasons.get("constraints") or reasons.get("avoided"):
        return "The theme and your shelf settings conflict. Check the filters and exclusions."
    if shortage.get("filters"):
        return "No eligible matches in the checked results. Review the filters for this shelf."
    return "This theme has too few eligible titles. Try another theme or check the minimum."
ATTEMPT_NOTES = {
    "insufficient": "An earlier theme did not have enough matching titles.",
    "constraints": "An earlier theme did not match the selected filters.",
    "avoided": "An earlier theme conflicted with excluded interests.",
    "no_pools": "Matching metadata for an earlier theme was unavailable.",
    "unavailable": "An earlier theme could not be verified.",
    "entity": "Curata could not verify a subject for an earlier theme.",
    "generic theme": "An earlier theme was too broad to be useful.",
}


def decorate(card):
    if not card["poster"] and card["id"].startswith("tt") and MEDIA_ID.fullmatch(card["id"]):
        card["poster"] = f"https://images.metahub.space/poster/small/{card['id']}/img"
    return card


def retained_message(result):
    """Why a shelf kept its last verified titles (P11.7), and that it is retried."""
    info = (result.provenance or {}).get("retained") or {}
    if not info:
        return "Keeping the last verified shelf"
    reason = info.get("reason", "")
    if reason.startswith("the new shelf ") and info.get("replacement_title"):
        reason = f"the new theme “{info['replacement_title']}” {reason.removeprefix('the new shelf ')}"
    streak = int(info.get("streak") or 1)
    repeated = f" This shelf has been kept {streak} rotations in a row." if streak > 1 else ""
    return f"Keeping the last verified shelf: {reason}.{repeated} It is tried again at the next rotation."


def snapshot_row(identity, kind, data, mode, default):
    cards = [decorate(media_card(item, kind, strict=False)) for item in data.get("metas", [])]
    return {"id": identity, "type": kind, "name": data.get("name") or default, "items": cards,
            "mode": mode, "status": "snapshot" if cards else "empty"}


class Snapshots:
    def __init__(self, path=None, profile=None):
        self.path = Path(path).resolve() if path else None
        self.profile = profile

    def read(self):
        if self.path is None:
            return {"groups": [], "prepared": [], "synced": False}
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            settings = db.execute("SELECT synced FROM profiles WHERE key=?", (self.profile,)).fetchone()
            groups = db.execute("""
                SELECT g.id,g.key,s.generation,s.payload,
                    r.policy,r.interval_seconds,r.next_due_at,n.payload AS next_payload
                FROM catalog_groups g
                JOIN rotation_schedules r ON r.group_id=g.id
                JOIN group_publication p ON p.group_id=g.id
                JOIN snapshots s ON s.group_id=g.id AND s.id=p.active_snapshot
                LEFT JOIN prepared_snapshots n ON n.group_id=g.id AND n.previous_snapshot=s.id
                WHERE g.profile=? ORDER BY g.id
            """, (self.profile,)).fetchall()
            rows = db.execute("""
                SELECT group_id,key,media_type FROM catalog_rows WHERE profile=? ORDER BY group_id,position
            """, (self.profile,)).fetchall()
        active, prepared, payloads = {}, {}, {}
        for group in groups:
            group_id, key = group["id"], group["key"]
            active[group_id] = {"id": key, "name": key.replace("-", " ").title(), "policy": group["policy"],
                                "hours": (group["interval_seconds"] or 0) / 3600, "due": group["next_due_at"],
                                "generation": group["generation"], "rows": []}
            following = json.loads(group["next_payload"]) if group["next_payload"] else None
            payloads[group_id] = (json.loads(group["payload"]), following)
            if following is not None:
                prepared[group_id] = {**active[group_id], "generation": group["generation"] + 1, "rows": []}
        for item in rows:
            group_id, row, kind = item["group_id"], item["key"], item["media_type"]
            if group_id not in active:
                continue
            current, following = payloads[group_id]
            mode = "fixed" if active[group_id]["policy"] == "static" else "dynamic"
            active[group_id]["rows"].append(snapshot_row(row, kind, current.get(row, {}), mode, row))
            if following is not None:
                prepared[group_id]["rows"].append(snapshot_row(row, kind, following.get(row, {}), mode, row))
        return {"groups": list(active.values()), "prepared": list(prepared.values()), "synced": bool(settings and settings[0])}

    def import_draft(self):
        groups = []
        for group in self.read()["groups"]:
            rows = []
            for row in group["rows"]:
                items = [item for item in row["items"] if MEDIA_ID.fullmatch(item["id"])]
                new = blank_row(row["type"], name=row["name"][:100], mode="pinned", items=items[:100])
                rows.append({**new, "id": row["id"], "theme": row["name"][:160]})
            groups.append({**blank_group(group["name"], rows, policy=group["policy"], hours=group["hours"] or 12),
                           "id": group["id"]})
        if not groups:
            raise InputError("There is no active rotation snapshot to import.")
        return normalize({"schema": 1, "groups": groups})


def filters_for(options, kind):
    known = vocab.genre_names(kind)
    included, excluded = options["genres"], options["exclude_genres"]
    genres = tuple(i for i in included if i in known)
    filters = Filters(
        genres=any_of(*genres) if genres else (), genres_none=frozenset(i for i in excluded if i in known),
        languages=frozenset([options["language"]]) if options["language"] else frozenset(),
        countries=frozenset([options["country"]]) if options["country"] else frozenset(),
        rating_min=options["rating"], rating_max=options["rating_max"],
        runtime_min=options.get("runtime_min"), runtime_max=options.get("runtime_max"),
        keywords=any_of(*(entry["id"] for entry in options.get("keywords", []))),
        date_min=year_start(options["year_from"]) if options["year_from"] else None,
        date_max=year_end(options["year_to"]) if options["year_to"] else None,
    )
    return None if filters == Filters() else filters


def availability(options):
    if not (options["availability"] or options["providers"]):
        return ()
    values = {"watch_region": options["region"]}
    if options["providers"]:
        values["with_watch_providers"] = "|".join(map(str, options["providers"]))
    if options["availability"]:
        values["with_watch_monetization_types"] = options["availability"]
    return tuple(sorted(values.items()))


def recipes_for(row, options, kind, with_tracker, signals=None, snapshot=None):
    recipe = row["recipe"]
    signals = signals or PreferenceSignals()
    if row["mode"] == "seed":
        return watched_choices(kind, signals, row.get("subject")) or [RecipeChoice(key) for key in ("popular", "trending", "hidden_gems")]
    pool = predefined_theme_pool(row)
    if pool:
        return [choice for entry in pool for choice in
                (custom_choices(kind, options, False) if entry == "composed" else [RecipeChoice(entry)])]
    if row.get("subject") and recipe in {"actor", "director", "studio"}:
        target = row["subject"]
        field = "company" if recipe == "studio" else "person"
        return [RecipeChoice(recipe, {field: target["name"], field + "_id": target["id"]})]
    if automatic_shelf(row, options):
        return automatic_choices(kind, options, signals, snapshot)
    if row["mode"] in {"auto", "dynamic"} and recipe == "composed":
        return custom_choices(kind, options, False)
    if recipe == "composed" and row["mode"] in {"fixed", "guided", "ai"}:
        return custom_choices(kind, options, row["mode"] != "fixed")
    if row["mode"] in {"guided", "ai"}:
        return [RecipeChoice(recipe)]
    if row["mode"] == "tracker":
        return [RecipeChoice(recipe if recipe == "more_like" or LIBRARY[recipe].requires_signals else "top_picks")]
    if row["mode"] == "rules" and recipe == "composed":
        # Fixed rules keep their qualification thresholds at either end of both sliders.
        return [RecipeChoice(recipe, {"mode": row.get("rule_mode", "acclaimed"), "discovery": 0.5})]
    if row["mode"] in ("rules", "fixed", "pinned") or not options["rotate_names"]:
        return [RecipeChoice(recipe)]
    pool = MOVIE_RECIPES if kind is MediaType.MOVIE else SERIES_RECIPES
    if with_tracker:
        pool = ("top_picks", *pool)
    pinned = [RecipeChoice("genre_essentials", {"genre": g})
              for g in options["fixed_interests"] if g in vocab.genre_names(kind)]
    return [*pinned, *(RecipeChoice(key) for key in dict.fromkeys((recipe, *pool)))]


def create_slot(group, row, with_tracker, cache, signals=None, snapshot=None):
    options = group["settings"] | row["overrides"]
    kind = MediaType(row["type"])
    allowed = vocab.genre_names(kind)
    theme_pool = bool(predefined_theme_pool(row)) and options["rotate_names"]
    auto = automatic_shelf(row, options) or theme_pool
    intent = group_intent(options if group.get("standalone") else group["settings"]) if auto else None
    if options["genres"] and not any(genre in allowed for genre in options["genres"]):
        return None, "These genres are unavailable for this media type."
    if row["mode"] == "tracker" and not with_tracker:
        return None, "Connect a tracker and sync your preferences."
    if not options["include_anime"] and explicit_anime(row, options, kind):
        return None, ANIME_CONFLICT
    if LIBRARY[row["recipe"]].requires_signals and not with_tracker and row["mode"] in ("fixed", "rules", "pinned"):
        return None, "This recipe needs synced viewing preferences."
    choices = ([RecipeChoice(recipe) for recipe in ("trending", "popular", "new_releases", "upcoming")]
               if intent and intent.kind == "trending" and not theme_pool
               else recipes_for(row, options, kind, with_tracker, signals, snapshot))
    filters = filters_for(options, kind)
    if intent and intent.kind == "themed":
        if group["settings"]["genres"] and not any(genre in allowed for genre in group["settings"]["genres"]):
            return None, "The group’s genres are unavailable for this media type."
        umbrella = filters_for(group["settings"], kind)
        if umbrella is not None:
            filters = (filters or Filters()) & umbrella
    reserved_imdb = frozenset()
    if options["duplicates"] != "allow" and any(r["mode"] in {"manual", "pinned"} for r in group["rows"]):
        siblings = _Reservations()
        siblings.reserve_draft([group], {}, set(), cache)
        reserved_imdb = frozenset(siblings.imdb.get(kind, ()))
        if siblings.held_selections:
            filters = (filters or Filters()).excluding(siblings.held_selections)
    fixed = (row["mode"] in ("fixed", "pinned", "rules") or (not theme_pool and bool(row.get("subject")))
             or (row["mode"] == "tracker" and choices[0].recipe_id == "top_picks")
             or (not options["rotate_names"] and (bool(predefined_theme_pool(row)) or row["mode"] not in {"guided", "ai", "seed"})))
    instruction = shelf_instruction(row, fixed)
    return SlotSpec(
        row["id"], kind, tuple(choices), size=options["target"], min_items=effective_minimum(options),
        # P12.3: a shelf's own written instruction is followed in Standard Discovery too (read on the host, no AI)
        mode="dynamic" if instruction else "auto" if auto else "fixed",
        instruction=instruction,
        theme_pool=theme_pool,
        discovery=options["balance"] / 100, variation=options["variation"] / 100,
        title_popularity=options.get("title_popularity", 50) / 100,
        fixed_theme=fixed and not instruction,
        filters=filters, source_params=availability(options), reserved_imdb=reserved_imdb,
        exclude_watched=options["exclude_watched"], duplicates=options["duplicates"],
        prefer_affinity_themes=not auto and with_tracker and row["mode"] == "dynamic" and options["balance"] < 65,
        diverse_themes=not auto and row["mode"] == "dynamic" and options["rotate_names"],
        media_balance=options["media_balance"], include_anime=options["include_anime"],
    ), ""


ANIME_CONFLICT = ("This shelf is set up for anime, but Include anime is off for it. Turn Include anime on for this "
                  "shelf, or choose a different theme.")
ANIME_WORDS = re.compile(r"\b(?:anime|animes|japanimation)\b", re.I)


def explicit_anime(row, options, kind):
    """P13: a shelf whose own configuration asks for anime (theme, filters, pool, instruction or name)."""
    if row["mode"] in ("manual", "pinned") and row.get("items"):
        return False        # a hand-picked collection is the user's own, not a recommendation
    pool = predefined_theme_pool(row)
    if pool and all(entry == "anime" for entry in pool):
        return True
    configured = row["mode"] in ("fixed", "rules", "guided", "pinned", "tracker") or not options["rotate_names"]
    if row.get("recipe") == "anime" and (configured or not automatic_shelf(row, options)) and not pool:
        return True
    if options["language"] == "ja" and 16 in options["genres"] and 16 in vocab.genre_names(kind):
        return True
    text = " ".join(str(value or "") for value in (row.get("name"), row.get("theme"), options.get("instruction")))
    for match in ANIME_WORDS.finditer(text):
        before = text[max(0, match.start() - 24):match.start()].casefold()
        if not NEGATION.search(before):
            return True
    return False


NEGATION = re.compile(r"(?:\bno|\bnot|\bwithout|\bexclud\w*|\bexcept|\bavoid\w*|\bskip|\bless|\bfewer|\bnon|\bminus)"
                      r"[\s-]+(?:\w+[\s-]+){0,2}$")


# P12.3: shelves whose theme may come from guidance. Fixed, rule-based, pool, seed, tracker and manual shelves keep
# their configured theme.
INSTRUCTION_MODES = frozenset({"dynamic", "auto", "inherit", "guided", "ai"})


def shelf_instruction(row, fixed=False):
    """P12.3: the shelf's own written instruction, when its theme may follow one. A group instruction is guidance
    for the AI planner only: in Standard Discovery it would give every shelf of the group the same theme."""
    from discovery import curation
    text = " ".join(str((row.get("overrides") or {}).get("instruction") or "").split())
    if not text or not curation.on("instructions") or row.get("mode") not in INSTRUCTION_MODES:
        return None
    return text


def instruction_note(result):
    """Card note for a shelf with a written instruction (P12.3)."""
    record = result.provenance.get("instruction")
    if not record:
        return ""
    if record.get("followed"):
        text = "Follows your instruction · read on Curata's server, no AI"
    elif record.get("applied"):
        text = "Your instruction's theme could not fill this shelf; showing standard discovery"
    else:
        text = "Instruction not applied: " + str(record.get("reason") or "it could not be read")
    notes = [n for n in record.get("notes", ()) if n]
    return text + (" · " + " ".join(notes[:2]) if notes else "")


def event_targets(groups, published, now):
    active = {g["id"]: g for g in published}
    timings = {}
    for g in groups:
        if g["settings"]["policy"] != "interval":
            continue
        live = active.get(g["id"], {})
        hours = g["settings"]["hours"]
        timings[g["id"]] = (max(now, live["due"]) if live.get("due") and live.get("hours") == hours
                            else now + round(hours * 3600))
    if timings:
        due = min(timings.values())
        return {key for key, at in timings.items() if at == due}, due
    return {g["id"] for g in groups if g["settings"]["policy"] == "manual"}, now


def ai_note(status, result):
    """Row note for an AI shelf: whether this theme came from the planner, and why not."""
    theme = result.provenance.get("theme") or {}
    source = theme.get("source")
    if source in {"injected", "mock"}:
        return "Simulated AI theme"
    if source not in (None, "fallback", "pinned", "strategist"):
        return "AI theme" + (" · " + theme["model"] if theme.get("model") else "")
    if status["state"] == "standard":
        return "Standard discovery · AI-Enhanced Discovery is off"
    if status["active"]:
        return "Standard discovery · no usable AI theme for this catalog"
    return "Standard discovery · " + (status["reason"].split(";")[0].rstrip(".") or "AI planning is unavailable")


def shelf_explanation(result, options, *, pool, fallback, fixed, snapshot=None):
    theme = result.provenance.get("theme", {})
    reason = theme.get("reason") if theme.get("source") == "strategist" or theme.get("fallback") == "strategist" else None
    if pool:
        reason = ("Rotates through the themes you selected." if options["rotate_names"] else
                  "Keeps one of the themes you selected while matching titles refresh.")
    elif fallback:
        reason = "Curata used general discovery because no eligible watched title could fill this shelf."
    elif result.recipe_id == "more_like" and result.params.get("seed_title"):
        if result.params.get("reason") == "selected":
            reason = f"Based on {result.params['seed_title']}, the title you selected."
        elif result.provenance.get("signals") in ("trakt", "mdblist", "pmdb", "simkl"):
            origin = {"rated": "your ratings", "related": "your ratings", "favorite": "your matched favorites",
                      "watched": "your viewing history"}.get(result.params.get("reason"))
            if origin:
                reason = f"Based on {result.params['seed_title']} from {origin}."
    if theme.get("source") in {"ai", "openrouter"}:
        reason = "AI suggested the theme. Curata selected titles that match the theme and your filters."
    elif theme.get("source") in {"injected", "mock"}:
        reason = "The AI simulation suggested this theme."
    if not reason and fixed:
        reason = "This theme stays the same when the shelf refreshes."
    details = list(dict.fromkeys(note for attempt in result.provenance.get("attempts", [])
                                 if (note := ATTEMPT_NOTES.get(str(attempt.get("result", "")).split(":", 1)[0]))))
    if result.recipe_id == "trending":
        window = "day" if result.params.get("window") == "day" else "week"
        reason = f"Trending on TMDB over the past {window}, filtered and ranked by Curata."
        details.append("This chart measures interest on TMDB. A release date does not confirm local streaming availability.")
    if result.provenance.get("local_retrieval"):
        details.append("Curata chose this alternative from verified titles already available on this server.")
    elif result.provenance.get("retrieval"):
        from discovery.engine import retrieval_summary
        summary = retrieval_summary(result)
        count = summary["first_five"].get("semantic", 0)
        if count:
            details.append(f"Discovery Library matches contributed to {count} of the first {min(5, len(result.items))} titles.")
        if result.provenance.get("fill", {}).get("peer_duplicates"):
            details.append("Titles already on other shelves were left out after the first five.")
        retrieval = result.provenance["retrieval"]
        if result.recipe_id in ("more_like", "more_like_these") or len(result.items) < options.get("target", 0):
            eligible = result.provenance.get("eligible")
            verified = retrieval.get("verified")
            if eligible is not None and verified is not None:
                details.append(f"{eligible} candidates passed the initial filters. "
                               f"{verified} passed identity checks before final selection.")
            missing = retrieval.get("identity_missing", 0)
            if missing:
                details.append(f"{missing} lacked usable identity records in this preview.")
        if result.recipe_id in ("more_like", "more_like_these"):
            labels = {"recommendations": "TMDB recommendations", "similar": "similar titles",
                      "semantic": "Discovery Library", "discover": "filtered discovery"}
            for item in result.items[:5]:
                paths = {s.partition(":")[0] for s in item.sources}
                sources = [name for source, name in labels.items() if source in paths]
                if (item.components or {}).get("seed_relationship", 0) > 0:
                    sources.append("story similarity backed by shared metadata")
                if (item.components or {}).get("shared_device", 0) > 0:
                    sources.append("a shared story device or subgenre")
                if (item.components or {}).get("story_link", 0) > 0:
                    sources.append("an experimental story match")
                if sources:
                    details.append(f"{item.title} · " + " + ".join(sources))
    explanation = {"reason": reason, "details": details}
    if (snapshot and result.provenance.get("signals") == "simkl" and result.params.get("reason") != "selected"
            and result.recipe_id in ("more_like", "more_like_these")):
        params = result.params
        pairs = ([(params.get("seed"), params.get("seed_title"))] if result.recipe_id == "more_like" else
                 zip(params.get("seeds") or (), params.get("seed_titles") or ()))
        seeds = {s["key"]: s["title"] for s in snapshot["signals"].get("seeds", ())}
        links = [{"title": title, "url": url} for key, title in pairs
                 if title and seeds.get(key) == title and (url := simkl_item_url(snapshot, key))]
        if links:
            explanation["simkl_links"] = links
    return explanation if reason or details or "simkl_links" in explanation else None


def discovery_source(library=True, *, candidate_first=None):
    """What generates shelves now (P11.9): the release and the discovery library package and version, or built-in
    discovery. Recorded on every generated group; a fresh draft preview regenerates a published group made by
    another source instead of showing it again (switching Essential/Expanded, or an upgrade, must take effect)."""
    from . import RELEASE
    from discovery.semantic import runtime as semantic_runtime
    source = {"release": RELEASE, "library": "built-in"}
    runtime = semantic_runtime.default() if library else None
    snapshot = runtime.snapshot() if runtime is not None else None
    if snapshot is not None:
        summary = snapshot.summary()
        source |= {"library": summary.get("package"), "library_version": summary.get("version"),
                   "library_titles": summary.get("titles")}
        if (local_retrieval.enabled() if candidate_first is None else candidate_first):
            source["retrieval"] = local_retrieval.SOURCE
    return source


def same_source(published, current):
    """A published group can stand in for a fresh preview only when the same release and library package made
    it (a daily library delta of the same package does not force regeneration)."""
    mine = (published or {}).get("source") or {}
    return all(mine.get(key) == current.get(key)
               for key in ("release", "library", "retrieval", "page_selection", "tracker_revision"))


def experimental_exclusion(row, options):
    """Why a shelf with Experimental AI Discovery turned on cannot be curated by it, or None when it can.

    ``row`` has its inherited mode resolved. The rules are those of the 0.13 experimental preview (automatic,
    unnamed Discover shelves only); 0.13.1 only puts them into words."""
    if row["mode"] in {"manual", "pinned"}:
        return "Manual collections keep the titles you chose."
    if predefined_theme_pool(row):
        return "Shelves that rotate through a predefined theme pool stay Standard."
    if row.get("subject"):
        return "Shelves built around a chosen title, person or studio stay Standard."
    if row["mode"] not in {"auto", "dynamic", "ai"}:
        return "Only shelves with automatic themes can use Experimental AI."
    if not options.get("rotate_names", True):
        return "Shelves that keep a fixed display name stay Standard."
    if options.get("intent") in {"for_you", "trending"}:
        return "For You and Trending shelves stay Standard."
    if row.get("name") or row.get("theme"):
        return "Shelves with a name or theme you set stay Standard."
    return None


def experimental_shelves(group):
    """{row id: exclusion reason or None} for the shelves in ``group`` that have Experimental AI turned on,
    directly or through the group."""
    settings = group["settings"]
    default = settings.get("behavior", "dynamic")
    shelves = {}
    for row in group["rows"]:
        options = settings | row["overrides"]
        if options.get("ai_editorial"):
            resolved = row if row["mode"] != "inherit" else row | {"mode": "fixed" if default == "keep" else default}
            shelves[row["id"]] = experimental_exclusion(resolved, options)
    return shelves


def ai_card(row):
    """A preview card that an experimental AI preview produced (AI-selected titles or an AI request)."""
    return bool(row.get("ai_request") or (row.get("attribution") or {}).get("ai_selected")
                or ((row.get("explanation") or {}).get("attribution") or {}).get("ai_selected"))


ONE_SHELF = "Only one shelf per homepage is curated by Experimental AI; another shelf was used."


def shelf_outcome(card, reason=None):
    """How an explicit Experimental AI preview treated one shelf that has Experimental AI turned on:
    ai_enhanced, standard_fallback, held (no titles), standard (eligible, but another shelf used the one request)
    or not_eligible, with the reason in the owner's words."""
    attribution = card.get("attribution") or {}
    usage = card.get("ai_request")
    if attribution.get("ai_selected"):
        return {"role": "ai_enhanced", "reason": editorial_shelf.MESSAGES.get(attribution.get("status"))}
    if usage is None:
        return {"role": "standard" if reason == ONE_SHELF else "not_eligible",
                "reason": reason or "Experimental AI did not run for this shelf."}
    code = usage.get("outcome")
    if code == "received":
        composition = attribution.get("composition") or attribution.get("status")
        diagnostics = (attribution.get("diagnostic") or "").split(", ")
        if composition in editorial_shelf.MESSAGES and composition != "standard_fallback":
            text = "The AI response was received. " + editorial_shelf.MESSAGES[composition]
        elif any(reason in {"metadata_support_insufficient", "unsupported_metadata_claim", "unsupported_metadata_pool", "unverified_factual_claim"}
                 for reason in diagnostics):
            text = "The AI response included catalog claims that Curata could not verify for a collection."
        elif diagnostics == ["copy_invalid_or_private"]:
            text = "The AI response did not pass the shelf copy or privacy checks."
        else:
            text = "The AI response was received, but none of its selections could be verified against the story evidence."
    else:
        text = editorial_shelf.outcome_text(code)
    role = "standard_fallback" if attribution.get("status") == "standard_fallback" else "held"
    return {"role": role, "reason": text}


def experimental_summary(groups, now):
    """What an explicit Experimental AI preview did, for the banner above Proposed (0.13.1)."""
    shelves = [(group, row) for group in groups for row in group["rows"] if row.get("ai_outcome")]
    summary = {"requested": True, "at": now, "outcome": "not_eligible" if shelves else "no_shelf"}
    chosen = next(((g, r) for g, r in shelves if r["ai_outcome"]["role"] not in {"not_eligible", "standard"}), None)
    if chosen:
        group, row = chosen
        summary.update(outcome=row["ai_outcome"]["role"], group=group["name"], row=row["id"], shelf=row["name"],
                       reason=row["ai_outcome"].get("reason"))
        usage = row.get("ai_request") or {}
        summary["request"] = {key: usage.get(key) for key in ("label", "attempted", "outcome", "cost_usd")}
        summary["attribution"] = row.get("attribution")
        summary["count"] = len(row.get("items") or ())
    elif shelves:
        summary["reasons"] = sorted({r["ai_outcome"]["reason"] for _, r in shelves if r["ai_outcome"].get("reason")})
    summary["not_eligible"] = sum(r["ai_outcome"]["role"] == "not_eligible" for _, r in shelves)
    return summary


def group_preview(group, rows, generation, due, ai=None, source=None):
    settings = group["settings"]
    result = {"id": group["id"], "name": group["name"], "policy": settings["policy"], "hours": settings["hours"],
              "due": due, "generation": generation, "rows": rows}
    if source:
        result["source"] = source
    if group.get("standalone"):
        result["standalone"] = True
    if ai:
        result["ai"] = ai
    return result


def page_references(configs, displayed, histories):
    """Find the generated rows actually present in the displayed homepage."""
    refs = {}
    for config in configs:
        key = config["id"]
        if key not in displayed:
            continue
        group = displayed[key]
        expected = {(row["id"], row["type"]) for row in config["rows"] if row["mode"] not in {"manual", "pinned"}}
        cards = {(row["id"], row["type"]): tuple(item["id"] for item in row["items"])
                 for row in group["rows"] if row["items"] and row.get("mode") not in {"manual", "pinned"}}
        visible = {}
        for row in histories.get(key, ()):
            shelf = row.row_key, row.media_type.value
            if shelf in expected and shelf in cards and row.generation <= group["generation"]:
                previous = visible.get(shelf)
                if ((previous is None or previous.generation <= row.generation)
                        and cards[shelf] == tuple(item.stremio_id for item in row.items)):
                    visible[shelf] = row
        refs[key] = list(visible.values())
    return refs


def page_history(configs, *histories, excluded=()):
    archived = {}
    for group in configs:
        key = group["id"]
        expected = {(row["id"], row["type"]) for row in group["rows"] if row["id"] not in excluded}
        archived[key] = [row for history in histories for row in history.get(key, ())
                         if (row.row_key, row.media_type.value) in expected]
    return archived


def _plain_headings(generated, cards, automatic):
    """Change only the display label after all automatic choices have settled."""
    from discovery.model import RowStatus
    from discovery.shelf_names import plain_heading

    for index, result in enumerate(generated):
        key = result.row_key
        if (key not in automatic or result.status is RowStatus.LAST_GOOD
                or result.provenance.get("instruction") or result.provenance.get("editorial_snapshot")):
            continue
        name = result.provenance.get("display_title") or result.title
        label = plain_heading(name)
        if label == name or cards[key].get("name") != name:
            continue
        if any(k != key and (card.get("name") or "").casefold() == label.casefold() for k, card in cards.items()):
            continue
        cards[key]["name"] = label
        generated[index] = replace(result, provenance={**result.provenance, "display_title": label})
    for result in generated:
        if result.row_key in automatic:
            kept_themes.offer(result, cards[result.row_key])


class _Reservations:
    """Manual and pinned rows have no generated history. Keep both ID forms for the current page."""

    def __init__(self):
        self.held = []
        self.held_selections = set()
        self.imdb = {}

    def reserve_draft(self, groups, shown, targets, cache):
        """Reserve later selections before the first group generates its native fallback."""
        for group in groups:
            previous = shown.get(group["id"])
            if previous and group["id"] not in targets:
                self.reserve_selections([previous], cache)
                continue
            rows = []
            for row in group["rows"]:
                if row["mode"] == "manual":
                    limit = (group["settings"] | row["overrides"])["target"]
                    rows.append(row | {"items": row["items"][:limit]})
                elif row["mode"] == "pinned":
                    rows.append(row)
            self.reserve_selections([{"rows": rows}], cache)

    def reserve_selections(self, peers, cache):
        """A manual or pinned peer has no generated RowResult in rotation history."""
        for peer in peers:
            self.held.append(peer)
            for card in peer["rows"]:
                if card.get("mode") not in {"manual", "pinned"}:
                    continue
                kind = MediaType(card["type"])
                for item in card.get("items", card.get("metas", [])):
                    identity = item["id"]
                    if identity.startswith("tmdb:"):
                        self.held_selections.add(MediaKey(kind, int(identity[5:])))
                    else:
                        self.imdb.setdefault(kind, set()).add(identity)
                        self.held_selections.update(match.key for match in cache.identities_by_imdb(identity, kind))

    def reserved_for(self, group, row, opts, slot, ai_rows):
        from .dynamic_shelves import _keep
        if not self.held_selections and not self.imdb:
            return frozenset(), frozenset()
        if opts["duplicates"] != "strict" and (
                opts["duplicates"] == "allow" or group.get("standalone") or row["recipe"] != "composed"
                or opts.get("fixed_interests") or group_intent(group["settings"]).kind not in {"for_you", "discover"}
                or _keep(group, row, opts, slot, None, ai_rows)):
            return frozenset(), frozenset()
        return (frozenset(key for key in self.held_selections if key.media_type is slot.media_type),
                frozenset(self.imdb.get(slot.media_type, ())))


class _StandardPass(_Reservations):
    """One request-local edit of real Standard cards, after every group is visible."""

    def __init__(self, cache, *, library=True, previous=None, rotating=False):
        super().__init__()
        from .dynamic_shelves import ForecastInventory, Catalog

        class Inventory(ForecastInventory):
            def catalog(self, now, today):
                result = super().catalog(now, today) if library else Catalog(self.store, now, today)
                self.for_order = now, result
                return result

        self.inventory = Inventory(cache, previous=previous if library else None)
        self.rotating = rotating
        self.pending = {}
        self.recovery = {}
        self.ordering = {}
        self.outlooks = {}
        self.allocations = {}
        self.mixes = []
        self.review = None

    def personalize(self, profile, group, rows, cards, slots, ai_rows, preferences, history, generation, now):
        """Attach request-only exposure and interest scores before either ranker runs."""
        from discovery import page_selection
        from .dynamic_shelves import _keep

        # Only eligible, unassigned Standard slots see private exposure data.
        if profile and page_selection.ENABLED and not self.review:
            from discovery.freshness import Outlook
            by_kind = {}
            for row in rows:
                key = row["id"]
                if key not in slots or row["recipe"] != "composed":
                    continue
                slot, tracked, opts = slots[key]
                if (not tracked or not opts["repetition"] or opts.get("fixed_interests")
                        or opts["source"] not in {"adaptive", "tracker"} or opts["engine"] != "standard"
                        or group_intent(opts).kind not in {"for_you", "discover"}
                        or cards[key].get("mix_genre") or _keep(group, row, opts, slot, None, ai_rows)):
                    continue
                if self.rotating and (opts["behavior"] != "dynamic" or opts["variation"] == 0
                                      or opts["duplicates"] == "allow" or preferences.avoid_keywords
                                      or not slot.include_anime or slot.media_balance != "personalized"
                                      or slot.filters and slot.filters != Filters(exclude=slot.filters.exclude)):
                    continue
                kind = slot.media_type
                if kind not in by_kind:
                    by_kind[kind] = Outlook.build(profile, group["id"], generation, now, kind, history, preferences)
                self.outlooks[key] = by_kind[kind]
                slots[key] = replace(slot, freshness=by_kind[kind]), tracked, opts

    def stage(self, group, rows, cards, generated, slots, choices, ai_rows, preferences,
              history, refs, generation, now, next_cards, *, profile=None, choice_models=None):
        from functools import partial
        from discovery import page_selection
        from discovery.model import RowResult
        from .dynamic_shelves import _keep, improve, watch_depth
        results = {r.row_key: r for r in generated}
        if self.rotating:
            rows = [row for row in rows if (k := row["id"]) in self.outlooks and k in results
                    and self.outlooks[k].revisit(results[k], cards[k]["name"], slots[k][0].size)]
        depth = {k for row in rows if (k := row["id"]) in slots and k in results
                 and slots[k][1] and not self.review and page_selection.ENABLED and page_selection.IDEAS
                 and not preferences.avoid_keywords and not cards[k].get("mix_genre")
                 and cards[k]["name"] == results[k].title
                 and watch_depth(group, row, choices[k], slots[k][0], results[k], ai_rows)}
        editable = [row for row in rows if (k := row["id"]) in slots and k in results
                    and (k in depth or not _keep(group, row, choices[k], slots[k][0], results[k], ai_rows))]
        missing = {}
        if self.review and profile and page_selection.ENABLED:
            self.review.stage(group, rows, slots, choices, preferences, history, refs, generation,
                              now, choice_models or {}, ai_rows)
        if (profile and page_selection.ENABLED and page_selection.RECOVER_UNAVAILABLE
                and not group.get("standalone") and group_intent(group["settings"]).kind in {"for_you", "discover"}):
            for row in rows:
                key = row["id"]
                if (key in results or key not in slots or cards[key].get("status") != "unavailable"
                        or cards[key]["items"] or row["recipe"] != "composed"):
                    continue
                slot, tracked = slots[key][:2]
                opts = choices[key]
                requested = self.review and self.review.explicit(key)
                if ((not tracked and not requested) or opts["source"] not in {"tracker", "adaptive"}
                        or opts.get("fixed_interests") or _keep(group, row, opts, slot, None, ai_rows)):
                    continue
                # Only the comparison needs an empty reference. Never append it
                # to the saved results, even on a shortage or inventory failure.
                seed = sha256(f"{profile}|{profile}|{group['id']}|{generation}|{key}".encode()).hexdigest()[:16]
                missing[key] = RowResult(profile, group["id"], key, generation, slot.media_type, "composed",
                                         1, {}, "", (), now, seed)
        review_only = set()
        if self.review and profile and page_selection.ENABLED:
            review_only = self.review.additional(results)
        if not editable and not missing and not review_only:
            if self.rotating:
                self._remember(generated)
            return
        adjustments = {"choice_models": choice_models} if choice_models else {}
        apply = partial(improve, group, editable, cards, generated, slots, choices, ai_rows, preferences,
                        self.inventory, history, refs, generation, now, next_cards=next_cards, depth=depth, **adjustments)
        self.pending[group["id"]] = apply, generated, next_cards, {r["id"] for r in editable} | missing.keys() | review_only
        self.allocations.update({r["id"]: (slots[r["id"]][0], generation) for r in editable
                                 if r["recipe"] == "composed" and choices[r["id"]]["duplicates"] == "avoid"
                                 and not choices[r["id"]].get("fixed_interests")})
        # Revisit the actual settled choices, including recovered and direct claims.
        self.ordering[group["id"]] = partial(
            _order_shelves, group, editable + [r for r in rows if r["id"] in missing],
            generated, slots, choices, ai_rows, preferences, history, refs, generation, **adjustments)
        if missing:
            unresolved = [row for row in rows if row["id"] in missing]
            self.recovery[group["id"]] = missing, partial(
                improve, group, unresolved, cards, slots=slots, options=choices, ai_rows=ai_rows, signals=preferences,
                cache=self.inventory, history=history, refs=refs, generation=generation, now=now, next_cards=next_cards,
                missing=missing, **adjustments)

    def finish(self, summaries):
        if self.rotating and not self.pending:
            return
        from discovery import page_selection
        editor = self.inventory.editor = page_selection.Editor() if page_selection.ENABLED else None
        if editor:
            editor.series_checks = {}
        try:
            self._edit(summaries, editor)
            for check_mix in self.mixes:
                check_mix([card for summary in summaries for card in summary["rows"]])
        finally:
            self.inventory.editor = None

    def _edit(self, summaries, editor):
        from .comparison import _candidate, _conflicts
        visible = {g["id"]: g["rows"] for g in summaries}
        cards = {c["id"]: c for rows in visible.values() for c in rows}
        original = {row.row_key: (row, cards[row.row_key].copy())
                    for _, generated, _, editable in self.pending.values() for row in generated
                    if row.row_key in editable}
        deferred = {}

        def peers(key):
            return [card for other, rows in visible.items() if key != other for card in rows]

        def accept(batches):
            changes = {}
            reservations = []
            for key, batch in batches.items():
                _, _, future, editable = self.pending[key]
                if not batch.keys() <= editable or any(row.group != key for row in batch.values()):
                    raise InputError("A protected shelf cannot be changed.")
                changes.update(batch)
                reservations.extend(future)
            if not changes:
                return True
            reservations.extend(c for k, c in cards.items() if k not in changes)
            if _conflicts(changes, reservations):
                return False
            revised = {}
            for row_id, result in changes.items():
                previous, standard = original[row_id]
                if result is previous:
                    revised[row_id] = standard
                    continue
                if self.rotating and not self.outlooks[row_id].distinct(previous, result):
                    return False
                if (result.profile, result.group, result.row_key, result.media_type, result.generation) != (
                        previous.profile, previous.group, row_id, previous.media_type, previous.generation):
                    raise InputError("The generated shelf changed identity.")
                if any(i.key.media_type != result.media_type or not i.imdb_id or i.stremio_id != i.imdb_id
                       for i in result.items):
                    raise InputError("The generated titles need verified identities.")
                card = _candidate(standard, result)
                why = result.provenance["theme"]["reason"]
                card.update(why=why, fill=fill_summary(result, card["target"]), message="",
                            explanation={"reason": why, "details": []},
                            items=[decorate(i) for i in card["items"]])
                # Direct reranking replaces provenance. Keep the original private link only
                # when the verified seed and heading survived this exact replacement.
                links = (standard.get("explanation") or {}).get("simkl_links")
                if (links and previous.provenance.get("signals") == "simkl"
                        and result.provenance["dynamic_shelf"].get("direct")
                        and previous.recipe_id == result.recipe_id == "more_like"
                        and previous.params == result.params and previous.title == result.title):
                    card["explanation"]["simkl_links"] = links
                revised[row_id] = card
            # Commit the entire set together. The caller builds saved history from the same list.
            for row_id, card in revised.items():
                cards[row_id].clear()
                cards[row_id].update(card)
            for key, batch in batches.items():
                generated = self.pending[key][1]
                if key in self.recovery and batch.keys() & self.recovery[key][0].keys():
                    updated = {r.row_key: r for r in generated} | batch
                    generated[:] = [updated[c["id"]] for c in visible[key] if c["id"] in updated]
                else:
                    generated[:] = [batch.get(r.row_key, r) for r in generated]
            return True

        for key in visible:
            if key not in self.pending:
                continue
            apply, generated, _, _ = self.pending[key]
            callbacks = []
            kwargs = {"defer_direct": callbacks} if any(r.recipe_id == "more_like" for r in generated) else {}
            results = apply(peer_cards=peers(key), diagnostics={}, **kwargs)
            changes = {new.row_key: new for new, old in zip(results, generated, strict=True)
                       if new is not old and "dynamic_shelf" in new.provenance}
            if accept({key: changes}) and callbacks:
                deferred[key] = callbacks[0]
        if editor:
            from .dynamic_shelves import _composed
            current = {r.row_key: r for _, generated, _, _ in self.pending.values() for r in generated}
            batches = {}
            for row_id, result in editor.select(cards, current, _composed).items():
                if current[row_id] is not result:
                    batches.setdefault(result.group, {})[row_id] = result
            if accept(batches):
                editor.chosen = {row_id: r for batch in batches.values() for row_id, r in batch.items()}
        for key, finish in deferred.items():
            accept({key: finish(peers(key))})
        if editor:
            # Wait for every actual shelf, including all direct choices, before
            # asking whether a full unclaimed collection remains for an empty slot.
            for key, (missing, fill) in self.recovery.items():
                original.update({k: (r, cards[k].copy()) for k, r in missing.items()})
                results = fill(generated=[*self.pending[key][1], *missing.values()], peer_cards=peers(key))
                changes = {r.row_key: r for r in results if r.row_key in missing and r.items
                           and "dynamic_shelf" in r.provenance}
                accept({key: changes})
            # Keep all prior decisions, including the final direct choices, reserved.
            from discovery import audience_rescue
            current = {r.row_key: r for _, generated, _, _ in self.pending.values() for r in generated}
            for row_id, ballot in editor.series_checks.items():
                if current.get(row_id) is not ballot.old:
                    continue
                if revised := audience_rescue.choose(ballot, cards):
                    accept({ballot.old.group: {row_id: _composed(ballot.old, *revised)}})
            # Only revisit an unchanged, short automatic concept when the
            # same heading is still displayed after every other decision.
            from discovery import shelf_repairs
            for row_id, ballot in sorted(getattr(editor, "partial_concepts", {}).items(),
                                         key=lambda entry: len(entry[1].old.items)):
                if current.get(row_id) is ballot.old:
                    for revised in shelf_repairs.distinct(ballot, cards):
                        if accept({ballot.old.group: {row_id: _composed(ballot.old, *revised)}}):
                            break

        # Disabled comparisons retain the native membership and order.
        if editor is None:
            return

        from .capacity import settle
        settle(cards, self.pending, self.allocations, fill_summary)
        if self.review:
            self.review.settle(self, cards, accept)
        elif getattr(editor, "automatic", None):
            from .standard_choices import finish
            finish(editor.automatic, self, cards, accept)

        # Use the verified inventory read by improve at this clock. No extra
        # cache reads, provider work, or new membership decisions at this point.
        for key in visible:
            if key in self.ordering:
                self.ordering[key](cards, self.inventory)
        for _, generated, _, editable in self.pending.values():
            _plain_headings(generated, cards, editable)
            self._remember(generated)

    def _remember(self, generated):
        for i, result in enumerate(generated):
            if result.row_key in self.outlooks:
                generated[i] = self.outlooks[result.row_key].remember(result)


def _order_shelves(group, rows, generated, slots, choices, ai_rows, preferences,
                   history, refs, generation, cards, inventory, *, choice_models=None):
    from discovery.shelf_order import strongest_first
    from .dynamic_shelves import _keep

    configured = {r["id"]: r for r in rows}
    for index, result in enumerate(generated):
        key = result.row_key
        if key not in configured or configured[key]["recipe"] != "composed":
            continue
        slot, tracked = slots[key][:2]
        opts, card = choices[key], cards[key]
        if (_keep(group, configured[key], opts, slot, result, ai_rows)
                or result.group != group["id"] or result.generation != generation
                or result.media_type != slot.media_type or opts.get("fixed_interests")
                or card.get("name") != (result.provenance.get("display_title") or result.title)
                or [i["id"] for i in card["items"]] != [i.stremio_id for i in result.items]):
            continue
        when, catalog = getattr(inventory, "for_order", (None, None))
        if not catalog or when != result.generated_at or (inventory.required_snapshot is not None and catalog.snapshot is not inventory.required_snapshot):
            continue
        seen = set()
        if opts["repetition"]:
            for batch in (history, *refs.values()):
                for old in batch:
                    if old.group != group["id"] or old.generation < generation:
                        seen.update(i.stremio_id for i in old.items)
        signals = preferences if tracked and opts["source"] in {"tracker", "adaptive"} else None
        ordered = strongest_first(result, slot, catalog, signals, seen, model=(choice_models or {}).get(key))
        if ordered is result:
            continue
        # Keep every display field (including each explanation) on its title.
        by_id = {i["id"]: i for i in card["items"]}
        card["items"] = [by_id[i.stremio_id] for i in ordered.items]
        generated[index] = ordered


# Keep existing offline comparisons on the same selection code.
_SyntheticPass = _StandardPass
PAGE_SELECTION = "standard-v3"
BUILTIN_ROTATION = "built-in-rotation-v1"


def _builtin_rotation(source, has_tracker, config, history):
    """Share eligibility between a reviewed Next rotation and the scheduler."""
    return (source.get("page_selection") == BUILTIN_ROTATION and has_tracker and bool(history)
            and not config.get("standalone") and "theme_mix" not in config
            and group_intent(config["settings"]).kind in {"for_you", "discover"})


class Preview:
    # Only the isolated Studio comparison observes the completed Standard pass.
    capture_standard = None

    def __init__(self, state, connections, snapshots, cache_source=None, homepage=None, *, ai_operator=None,
                 ai_transport=None, editorial_cores=None, editorial_operator=None, editorial_transport=None):
        self.state, self.connections, self.snapshots = state, connections, snapshots
        self.cache_source = Path(cache_source).resolve() if cache_source else None
        self.homepage = homepage
        # Deployment-only AI settings (transport, tmdb_permission_confirmed, timeout_seconds), never from a form.
        # Without them every saved preset stays configured but inactive. ai_transport: tests and demos only.
        self.ai_operator, self.ai_transport = dict(ai_operator or {}), ai_transport
        # Trusted local reviews keyed by (profile, group, generation, shelf).
        self.editorial_cores = editorial_cores
        self.editorial_operator = dict(editorial_operator or {})
        self.editorial_transport = editorial_transport
        # P11.6: () -> bool, whether scheduled rotations may use the discovery library (set by the server)
        self.semantic_rotations = None
        self.selection_library = None
        self._synthetic_owner = None
        # Only this isolated Preview's validated synthetic owner may reuse public evidence.
        self._synthetic_inventory = None

    def _tracker_source(self, profile, source):
        # A new account must not silently reuse a published group made for another one.
        # Frozen comparisons have no live connection. Never expose a provider account ID.
        revision = getattr(self.connections, "tracker_revision", None)
        active = revision(profile) if revision and profile else None
        return source | {"tracker_revision": active} if active else source

    def selection_source(self, profile, source):
        """Use only this owner's reviewed Standard source. Built-in rotations never request a library."""
        source = self._tracker_source(profile, source)
        library = self.selection_library
        if library is None or source.get("library") not in {"built-in", "essential", "expanded"}:
            return source
        from discovery.semantic import runtime
        if (runtime.default() is not library.runtime or self.state.completed_owners() != [profile]
                or self.state.recovery_pending() or self.capture_standard is not None):
            return source
        selected = library.store.state().get("selected")
        if source["library"] == "built-in":
            if selected or library.runtime.snapshot() is not None or not self.connections.has_synced_tracker(profile):
                return source
            return source | {"page_selection": BUILTIN_ROTATION}
        if selected != source["library"]:
            return source
        return source | {"page_selection": PAGE_SELECTION}

    def _selection_pass(self, cache, source):
        if self._synthetic_owner is not None:
            return _StandardPass(cache, library=source["library"] != "built-in",
                                 previous=self._synthetic_inventory)
        if source.get("page_selection") != PAGE_SELECTION or self.selection_library is None:
            return None
        snapshot = self.selection_library.runtime.snapshot()
        if snapshot is None or snapshot.summary().get("package") != source["library"]:
            raise InputError("Discovery changed during generation. Generate a new preview.")
        selection = _StandardPass(cache)
        selection.inventory.required_snapshot = snapshot
        return selection

    def enable_synthetic_discovery(self, app, profile):
        """Trusted in-process QA only. There is no persisted or HTTP switch."""
        from weakref import ref
        if (type(self) is not Preview or getattr(app, "preview", None) is not self
                or app.state is not self.state or self._synthetic_owner is not None):
            raise InputError("Expected an isolated synthetic dashboard.")
        self._synthetic_owner = ref(app), profile
        try:
            self._synthetic_enabled(profile)
        except Exception:
            self._synthetic_owner = None
            raise

    def _synthetic_enabled(self, profile):
        if self._synthetic_owner is None:
            return False
        owner, expected = self._synthetic_owner
        app = owner()
        if (type(self) is not Preview or getattr(app, "evaluation", None) != "synthetic"
                or app.preview is not self or app.state is not self.state or app.homepage is not self.homepage
                or profile != expected or self.state.completed_owners() != [profile]
                or self.capture_standard is not None or self.homepage is None
                or self.homepage.read(profile).get("release") is not None
                or self.snapshots.path is not None or self.state.secret(profile, "tmdb")
                or self.ai_operator or self.editorial_operator or self.editorial_cores is not None):
            raise InputError("Synthetic discovery needs one offline owner and an unpublished homepage.")
        return True

    def editorial_allowed(self, profile, purpose):
        return (self.editorial_operator.get("enabled") is True and profile in self.state.completed_owners()
                and (purpose != "rotation" or self.editorial_operator.get("rotations") is True))

    def editorial_month_spend(self, profile, cache=None):
        """Settled experimental AI spend plus open reservations this calendar month (USD)."""
        from discovery.ai.store import AIStore
        own = cache is None
        cache = cache or self._cache(profile)
        try:
            return round(AIStore(cache).spend(time.time(), period="month").usd, 6)
        finally:
            if own:
                cache.close()

    def editorial_status(self, profile):
        """What Studio shows before an explicit experimental AI preview (no provider call)."""
        from discovery.ai import editorial_provider
        options = self.connections.status(profile)["openrouter"]
        client, budget = self._editorial_client(profile)
        return {"model": editorial_provider.MODEL, "label": editorial_provider.MODEL_LABEL,
                "typical_usd": editorial_provider.TYPICAL_USD, "max_usd": editorial_provider.MAX_USD,
                "ready": client is not None, "budget_usd": budget or options.get("budget"),
                "month_spent_usd": self.editorial_month_spend(profile) if options.get("mode") == "editorial" else 0.0,
                "publish": self.editorial_operator.get("publish") is True,
                "rotations": self.editorial_operator.get("rotations") is True}

    def _watch_names(self, profile):
        """Local tracker names keyed by media key, for the editorial privacy check (nothing is fetched)."""
        if not self.connections.has_synced_tracker(profile):
            return {}
        try:
            return self.connections.tracker_store(profile).titles_by_key(profile)
        except (OSError, sqlite3.DatabaseError, ValueError):
            return {}           # the privacy check then fails closed on any unnamed watched title

    def _editorial_client(self, profile):
        options = self.connections.status(profile)["openrouter"]
        if (options.get("mode") != "editorial" or not options.get("connected") or not options.get("budget")
                or self.editorial_operator.get("workspace_verified") is not True or not self.editorial_operator.get("workspace")):
            return None, 0
        credential = (self.state.secret(profile, "openrouter") or {}).get("credential")
        if not credential and self.editorial_transport is None:
            return None, 0
        clock = SystemClock()
        return OpenRouterClient(self.editorial_transport or UrllibPostTransport(), credential or "mock-editorial",
                                clock, timeout=40, retry=RetryPolicy(max_attempts=1)), options["budget"]

    def ai_runtime(self, profile, *, for_planning=False):
        if self._synthetic_owner is not None:
            return AIRuntime.resolve(None)
        secret = (self.state.secret(profile, "openrouter") or {}).get("credential") if for_planning else None
        runtime = AIRuntime.resolve(self.connections.status(profile)["openrouter"], operator=self.ai_operator,
                                    secret=secret, transport=self.ai_transport)
        if runtime.configured and runtime.ai.transport == "mock" and self.ai_transport is None:
            runtime.status.code = "mock-disabled"
            runtime.status.reason = "Live AI calls are disabled. Shelves use standard discovery."
        return runtime

    def configuration_runtime(self, profile):
        """Resolve the optional provider pass separately from recurring theme planning."""
        options = self.connections.status(profile)["openrouter"]
        if options.get("mode") != "ai":
            return None, "Select an AI preset in Integrations to configure AI-assisted discovery."
        secret = None
        if self.ai_transport is None and self.ai_operator.get("transport") == "openrouter" and options.get("connected"):
            secret = (self.state.secret(profile, "openrouter") or {}).get("credential")
        runtime = AIRuntime.resolve(options, operator=self.ai_operator, secret=secret, transport=self.ai_transport)
        if not runtime.configured:
            return None, runtime.status.reason
        if not runtime.ai.privacy.send_instructions:
            return None, "Privacy settings prevent sending your description to OpenRouter."
        if self.ai_transport is not None:
            return runtime, "Uses a test response."
        if not runtime.ai.live_allowed():
            return None, "Live AI transport is disabled for this workspace."
        if not options.get("connected") or not secret:
            return None, "Connect and validate an OpenRouter key in Integrations."
        return runtime, "OpenRouter can propose settings within the configured budget."

    def _cache(self, profile):
        path = self.state.private_dir(profile) / "discovery.sqlite3"
        cache = DiscoveryStore(path)
        if self.cache_source and self.cache_source != path:
            with closing(sqlite3.connect(path, uri=True)) as db, db:
                seeded = db.execute("SELECT 1 FROM meta WHERE key='dashboard_seeded'").fetchone()
                if not seeded:
                    db.execute("ATTACH DATABASE ? AS source", (self.cache_source.as_uri() + "?mode=ro",))
                    for table in ("http_cache", "identities", "entities"):
                        db.execute(f"INSERT OR IGNORE INTO main.{table} SELECT * FROM source.{table}")
                    db.execute("INSERT OR IGNORE INTO meta VALUES('dashboard_seeded','1')")
        return cache

    def _providers(self, profile):
        if self._synthetic_enabled(profile):
            return None, self.connections.has_synced_tracker(profile)
        return self.state.secret(profile, "tmdb"), self.connections.has_synced_tracker(profile)

    def open_cache(self, profile):
        return closing(self._cache(profile))

    def run(self, profile, draft, action, section, row_id, report, *, now=None):
        # 0.13: "experimental" is the only action that may call the AI provider. It is a draft preview in which the
        # owner's experimental shelf is curated with AI; every other preview, the shelf editor and rotations are
        # Standard. The result is a private preview job: the published homepage is never read for writing.
        experimental_request = None
        research = self.editorial_allowed(profile, "draft")
        if action == "experimental":
            if not research:
                raise InputError("Experimental AI Discovery is coming soon.")
            from uuid import uuid4
            experimental_request, action = uuid4().hex, "draft"
        revision, groups = draft["revision"], draft["draft"]["groups"]
        active = self.homepage.read(profile) if self.homepage else {}
        published = active.get("groups") or self.snapshots.read()["groups"]
        current = {g["id"]: g for g in published}
        active_history = (self.homepage.history(active["release"]) if active.get("release") is not None else {})
        live_history = {key: [RowResult.from_json(row) for row in values] for key, values in active_history.items()}
        now = time.time() if now is None else now
        latest = self.state.latest(profile, "preview", revision, status="done", standard_only=not research)
        if action == "draft" and latest is None:
            latest = self.state.latest(profile, "preview", status="done", standard_only=not research)
        previous = latest["payload"] if latest else {}
        baseline = previous.get("draft") or {}
        next_groups = previous.get("next") or {}
        prior_version = self.state.draft_at(profile, latest["revision"]) if latest else {"groups": []}
        prior_configs = {g["id"]: g for g in prior_version["groups"]}
        saved_rows = {}
        for item in previous.get("history", []):
            record = RowResult.from_json(item)
            saved_rows.setdefault(record.group, []).append(record)
        base_index = {g["id"]: g for g in baseline.get("groups", [])}
        next_index = {g["id"]: g for g in next_groups.get("groups", [])}
        if action == "simulate" and not baseline:
            raise InputError("Generate the draft preview before simulating its next rotation.")
        if action == "simulate":
            targets, forecast = event_targets(groups, published, now)
        else:
            targets, forecast = ({section} if section else {g["id"] for g in groups}), now
        if action == "draft" and latest and latest["revision"] != revision:
            targets = {g["id"] for g in groups if g != prior_configs.get(g["id"])}
            targets.update(g["id"] for g in groups if g["id"] not in base_index)
        source = self.selection_source(profile, discovery_source())
        choice_model = questionnaire.active_model(self.state, profile)
        # Preserve the published homepage and its exposure history. A new tracker's fallback
        # shelves must never be generated from a previous tracker's personalized rows.
        live_history = {key: rows for key, rows in live_history.items()
                        if (current.get(key, {}).get("source") or {}).get("tracker_revision")
                        == source.get("tracker_revision")}
        if (section or action == "simulate") and any(not same_source(g, source) for g in base_index.values()):
            raise InputError("Discovery changed. Generate the full homepage preview first.")
        if action == "draft" and section is None:
            targets.update(g["id"] for g in groups if not same_source(base_index.get(g["id"]), source))
        if action == "draft" and active.get("release") is not None:
            published_config = {g["id"]: g for g in self.state.draft_at(profile, active["revision"])["groups"]}
            for group in groups:
                key = group["id"]
                # P11.9: an unchanged group shows its published shelves only if the current release and library
                # made them; otherwise "Generate preview" really generates (with the selected library)
                if key in current and group == published_config.get(key) and same_source(current[key], source):
                    base_index[key] = current[key]
                    saved_rows[key] = live_history.get(key, [])
                    targets.discard(key)
        if experimental_request:
            # the groups that hold an experimental shelf are always generated for an explicit AI preview
            targets.update(g["id"] for g in groups if any((g["settings"] | r["overrides"]).get("ai_editorial")
                                                          for r in g["rows"]))
        if action == "draft":
            # 0.13.1: a preview never carries over a shelf (or its AI label) from an earlier experimental AI preview
            targets.update(g["id"] for g in groups if any(ai_card(r) or r.get("ai_outcome")
                                                          for r in base_index.get(g["id"], {}).get("rows", ())))
        shown = base_index | next_index if action == "regenerate" else base_index
        displayed = current | shown
        ai_preview = None
        if experimental_request:
            # One experimental AI shelf per homepage: the first eligible shelf of this request is the only attempt.
            # Only a shelf that stays on the page (a group this preview does not regenerate) can already hold it.
            ai_preview = {"request": experimental_request, "diagnostics": {}, "used": any(
                ai_card(r) for key, g in displayed.items() if key not in targets for r in g.get("rows", ()))}
        prepared = {g["id"]: g for g in active.get("prepared", ())}
        archives = page_history(groups, live_history, saved_rows)
        history = [row for rows in archives.values() for row in rows]
        visible_refs = page_references(groups, displayed, archives)
        page_refs = {key: rows for key, rows in visible_refs.items() if key not in targets}
        summaries = [None] * len(groups)
        private_results = {}
        credential, has_tracker = self._providers(profile)
        extra = sum(capacity_cost(g["settings"] | r["overrides"]) for g in groups for r in g["rows"])
        requests = [max(180, min(520 + extra, 52 * sum(len(g["rows"]) for g in groups) + extra))]
        diagnostics = []
        started = perf_counter()
        with self.open_cache(profile) as cache:
            selection = self._selection_pass(cache, source)
            rotating = set()
            if selection is None and action == "simulate" and section is None and row_id is None:
                rotating = {g["id"] for g in groups if g["id"] in targets
                            and _builtin_rotation(source, has_tracker, g, archives[g["id"]])}
                if rotating:
                    selection = _StandardPass(cache, library=False, rotating=True)
            reservations = selection or _Reservations()
            reservations.reserve_draft(groups, shown, targets, cache)
            # Evaluate explicit seed shelves before automatic ones without changing the homepage order.
            ordered = sorted(enumerate(groups), key=lambda item: not any(
                row["mode"] == "seed" or (row["mode"] in {"fixed", "rules", "tracker", "guided"}
                                          and row["recipe"] == "more_like") for row in item[1]["rows"]))
            for progress, (index, group) in enumerate(ordered):
                identity = group["id"]
                settings = group["settings"]
                latest_group = shown.get(identity)
                generation_base = current.get(identity, {}).get("generation", 0)
                generates = identity in targets
                if latest_group and not generates:
                    summaries[index] = latest_group | ({"standalone": True} if group.get("standalone") else {})
                    continue
                generation = max(generation_base, latest_group["generation"]) if latest_group else generation_base
                advance = action in {"simulate", "regenerate"} and generates
                if advance:
                    generation += 1
                if settings["policy"] == "static" and action == "simulate":
                    generation = generation_base
                live = current.get(identity, {})
                due = None
                if settings["policy"] == "interval":
                    due = (live.get("due") if live.get("hours") == settings["hours"] else None)
                    due = due or now + round(settings["hours"] * 3600)
                report(5 + int(progress / max(1, len(groups)) * 87), f"Preparing {group['name']}")
                refs = {**page_refs, identity: visible_refs.get(identity, [])}
                peer_cards = [row for key, peer in displayed.items() if key != identity for row in peer["rows"]]
                next_cards = [row for key, peer in prepared.items() if key != identity
                              and (peer.get("source") or {}).get("retrieval") != local_retrieval.SOURCE
                              for row in peer["rows"]] if action == "draft" else ()
                later = [g for _, g in ordered[progress+1:] if g["id"] in targets]
                with fair_share(requests, group, later):
                    rendered, generated, ai = self._group(
                        profile, group, generation, row_id if identity == section else None, latest_group,
                        history, refs, cache, credential, has_tracker, forecast, generates, requests, purpose="draft",
                        peer_cards=peer_cards, next_cards=next_cards, ai_preview=ai_preview, trace=diagnostics,
                        selection=selection if not rotating or identity in rotating else None,
                        choice_model=choice_model, reservations=reservations)
                summary = group_preview(group, rendered, generation, due, ai,
                                        source if generates else (latest_group or {}).get("source"))
                summaries[index] = summary
                page_refs.update(page_references([group], {identity: summary}, {identity: [*archives[identity], *generated]}))
                private_results[identity] = generated
            if selection and row_id is None:
                selection.finish(summaries)
                if self._synthetic_owner is not None:
                    self._synthetic_inventory = selection.inventory.detached()
        if not same_source({"source": source}, self.selection_source(profile, discovery_source())):
            raise InputError("Discovery changed during generation. Generate a new preview.")
        snapshot = {"groups": summaries, "at": forecast}
        if diagnostics:
            snapshot["diagnostics"] = {"groups": diagnostics, "seconds": round(perf_counter()-started, 2)}
        from discovery.freshness import retained
        for key, results in private_results.items():
            keep = {(r.row_key, r.generation): r for r in [*saved_rows.get(key, []), *results]}
            # At most twelve generations for each row (P11.10 long memory). Only this profile can read the job.
            floor = max((r.generation for r in keep.values()), default=0) - 11
            saved_rows[key] = retained(r for r in keep.values() if r.generation >= floor)
        history = [r.to_json() for group in groups for r in saved_rows.get(group["id"], ())]
        snapshot["source"] = source            # diagnostics: the library this preview generated with
        if experimental_request:
            snapshot["experimental"] = experimental_summary(summaries, now)
        if action == "draft":
            payload = {"draft": snapshot, "next": None, "history": history, "release": active.get("release")}
            if experimental_request:
                summary = snapshot["experimental"]
                payload["_editorial_diagnostics"] = ai_preview["diagnostics"] | {"outcome": summary["outcome"],
                    "shelf": summary.get("row"), "count": summary.get("count", 0), "attribution": summary.get("attribution")}
            return payload
        return {"draft": baseline or None, "next": snapshot, "history": history, "release": previous.get("release")}

    def editor(self, profile, draft, group, row_id, action, previous, report, cancel=None):
        """Test an unsaved configuration with private history, separate from release previews."""
        if cancel:
            cancel.raise_if_cancelled()
        now = time.time()
        source = self.state.latest(profile, "preview", draft["revision"], status="done")
        active = self.homepage.read(profile) if self.homepage else {}
        connections = self.connections.status(profile)
        revision = self._tracker_source(profile, {})
        marker = sha256(json.dumps([draft["revision"], group, row_id, (source or {}).get("id"),
                                   active.get("release"), connections | revision], sort_keys=True).encode()).hexdigest()
        previous = previous if previous and previous.get("_editor") == marker else {}
        baseline = previous.get("draft")
        recent = 0 <= now - previous.get("_cached_at", 0) < 120
        complete = bool(baseline and all(row["items"] and row["status"] in {"fresh", "fallback", "manual", "snapshot"}
                                         for card in baseline["groups"] for row in card["rows"]))
        if action == "draft" and recent and complete:
            report(95, "Using your verified preview")
            return previous | {"next": None}
        choice_model = questionnaire.active_model(self.state, profile)
        history = [RowResult.from_json(row) for row in previous.get("history", [])]
        identity = group["id"]
        settings = group["settings"]
        interval = round(settings["hours"] * 3600) if settings["policy"] == "interval" else None
        proposed = source["payload"] if source else {}
        saved = self.homepage.history(active["release"]) if active.get("release") is not None else {}
        live_history = {key: [RowResult.from_json(row) for row in values] for key, values in saved.items()}
        draft_history = {}
        for item in proposed.get("history", []):
            row = RowResult.from_json(item)
            draft_history.setdefault(row.group, []).append(row)
        displayed = {g["id"]: g for g in active.get("groups", ())}
        displayed.update({g["id"]: g for g in (proposed.get("draft") or {}).get("groups", ())})
        peers = [item for item in draft["draft"]["groups"] if item["id"] != identity]
        moving = {row["id"] for row in group["rows"]}
        archives = page_history(peers, live_history, draft_history, excluded=moving)
        peer_history = [row for rows in archives.values() for row in rows]
        refs = page_references(peers, displayed, archives)
        credential, has_tracker = self._providers(profile)
        extra = sum(capacity_cost(group["settings"] | r["overrides"]) for r in group["rows"])
        requests = [max(120, min(320 + extra, 52 * len(group["rows"]) + extra))]

        def render(generation, when, retained):
            due = when + interval if interval is not None else None
            context = {**refs, identity: [row for row in history if row.generation == generation - 1]}
            ready = {}
            total = len(group["rows"])

            def progress(message, card=None):
                if card:
                    ready[card["id"]] = card
                cards = [ready[row["id"]] for row in group["rows"] if row["id"] in ready]
                data = {"partial": {"groups": [group_preview(group, cards, generation, due)], "ready": len(cards),
                                    "total": total, "generation": generation}} if cards else None
                report(15 + round(74 * len(cards) / max(total, 1)), message, data)

            # A shelf inside a group is planned alongside its siblings, even when the editor focuses on that shelf.
            rows, generated, ai = self._group(profile, group, generation, None, retained, [*peer_history, *history], context,
                                               cache, credential, has_tracker, when, True, requests,
                                               purpose="draft", cancel=cancel, progress=progress, choice_model=choice_model,
                                               reservations=reservations)
            history.extend(generated)
            return {"groups": [group_preview(group, rows, generation, due, ai)], "at": when}

        with closing(self._cache(profile)) as cache:
            reservations = _Reservations()
            reservations.reserve_draft([g | {"rows": [r for r in g["rows"] if r["id"] not in moving]}
                                        for g in peers], {}, set(), cache)
            if action == "draft" or baseline is None:
                report(12, f"Preparing {group['name']}")
                history.clear()
                baseline = render(0, now, None)
            elif action == "regenerate":
                report(12, f"Preparing another preview for {group['name']}")
                latest = (previous.get("next") or baseline)["groups"][0]
                baseline = render(latest["generation"] + 1, now, latest)
            next_snapshot = None
            if action == "simulate":
                report(55, "Simulating the next rotation")
                latest = previous.get("next") or baseline
                retained = latest["groups"][0]
                if settings["policy"] == "static":
                    next_snapshot = baseline
                else:
                    next_snapshot = render(retained["generation"] + 1, latest["at"] + interval if interval else now, retained)
        if revision != self._tracker_source(profile, {}):
            raise InputError("Discovery changed during generation. Generate a new preview.")
        keep = {(row.row_key, row.generation): row for row in history}
        floor = max((row.generation for row in keep.values()), default=0) - 11
        return {"draft": baseline, "next": next_snapshot, "_editor": marker, "_cached_at": now,
                "history": [row.to_json() for row in keep.values() if row.generation >= floor]}

    def _rotation_library(self, baseline):
        if self.semantic_rotations is None:
            return True
        reviewed = ((baseline or {}).get("source") or {}).get("library", "built-in")
        return self.semantic_rotations() and reviewed != "built-in" and reviewed == discovery_source()["library"]

    def _rotation_source(self, baseline, profile=None):
        source = discovery_source(library=self._rotation_library(baseline),
                                  candidate_first=local_retrieval.allowed_for("rotation", baseline))
        reviewed = (baseline or {}).get("source") or {}
        versions = (BUILTIN_ROTATION,) if source["library"] == "built-in" else ("standard-v1", "standard-v2", PAGE_SELECTION)
        if (reviewed.get("page_selection") in versions and self.semantic_rotations is not None
                and source["library"] == reviewed.get("library")):
            return self.selection_source(profile, source)
        return self._tracker_source(profile, source)

    def prepare_group(self, profile, config, baseline, histories, requests, now, *, visible_groups=None):
        source = self._rotation_source(baseline, profile)
        choice_model = questionnaire.active_model(self.state, profile)
        credential, has_tracker = self._providers(profile)
        key = config["id"]
        if (baseline.get("source") or {}).get("tracker_revision") != source.get("tracker_revision"):
            histories = {peer: rows for peer, rows in histories.items() if peer != key}
        history = histories.get(key, [])
        references = {}
        for group, rows in histories.items():
            if rows:
                latest = max(row.generation for row in rows)
                references[group] = [row for row in rows if row.generation == latest]
        page = [row for rows in histories.values() for row in rows]
        generation = baseline["generation"] + 1
        with self.open_cache(profile) as cache:
            selection = self._selection_pass(cache, source)
            if selection is None and _builtin_rotation(source, has_tracker, config, history):
                selection = _StandardPass(cache, library=False, rotating=True)
            reservations = selection or _Reservations()
            if selection or any((config["settings"] | r["overrides"])["duplicates"] == "strict" for r in config["rows"]):
                if visible_groups is None:
                    visible_groups = ((self.homepage.read(profile)["groups"] if self.homepage else [])
                                      or self.state.draft(profile)["draft"]["groups"])
                    visible_groups = [dict(id=g["id"], rows=[row for row in g["rows"]
                                      if row["mode"] in {"manual", "pinned"}]) for g in visible_groups]
                peers = [g for g in visible_groups if g["id"] != key]
                reservations.reserve_selections(peers, cache)
            rows, generated, ai = self._group(profile, config, generation, None, baseline, page, references, cache,
                                              credential, has_tracker, now, True, requests, purpose="rotation",
                                              selection=selection, choice_model=choice_model, reservations=reservations)
            if selection:
                selection.finish([*peers, {"id": key, "rows": rows}])
                if self._synthetic_owner is not None:
                    self._synthetic_inventory = selection.inventory.detached()
        if not same_source({"source": source}, self._rotation_source(baseline, profile)):
            raise InputError("Discovery changed during rotation. Prepare it again.")
        prepared = {key: value for key, value in baseline.items() if key != "ai"} | {
            "rows": rows, "generation": generation, "source": source}
        if config.get("standalone"):
            prepared["standalone"] = True
        if ai:
            prepared["ai"] = ai
        from discovery.freshness import retained
        return prepared, retained(row for row in [*history, *generated] if row.generation >= generation - 11)

    def _group(self, profile, group, generation, row_id, baseline, history, refs, cache, credential,
               has_tracker, now, should_run, requests, *, purpose, cancel=None, progress=None,
               peer_cards=(), next_cards=(), ai_preview=None, trace=None, selection=None, choice_model=None,
               reservations=None):
        """``ai_preview``: the state of an explicit Experimental AI preview request ({"request", "used"}), else None."""
        if cancel:
            cancel.raise_if_cancelled()
        started = perf_counter()
        usage = {}
        from .theme_mix import project
        group, mix = project(group)
        retained = {row["id"]: row for row in (baseline or {}).get("rows", [])}
        settings = group["settings"]
        default = settings.get("behavior", "dynamic")
        rows = [row if row["mode"] != "inherit" else row | {"mode": "fixed" if default == "keep" else default}
                for row in group["rows"]]
        choices = {row["id"]: settings | row["overrides"] for row in rows}
        ai_rows = {row["id"] for row in rows if (row["mode"] == "ai" and row["overrides"].get("engine") != "standard")
                   or (choices[row["id"]].get("engine") == "ai" and
                       (row["mode"] in {"guided", "pool"} or automatic_shelf(row, choices[row["id"]])))}
        pool_rows = {row["id"] for row in rows if predefined_theme_pool(row)}
        ai_eligible = ai_rows - pool_rows
        configured = experimental_shelves(group) if self.editorial_allowed(profile, "draft") else {}
        experimental = {key for key, reason in configured.items() if reason is None}
        skipped = {}                                    # why an eligible shelf still stayed Standard
        if (experimental and ai_preview is not None and purpose == "draft" and self.editorial_allowed(profile, purpose)
                and self.connections.status(profile)["openrouter"].get("mode") == "editorial"):
            ai_eligible -= experimental
            ai_rows -= experimental
        else:
            skipped.update(dict.fromkeys(experimental, "Experimental AI Discovery is not available for this preview."))
            experimental.clear()
        legacy_rows = {key for key in ai_eligible if choices[key]["supplement_with_standard"]
                       and not choices[key]["ai_minimum"]} if self.editorial_cores is None else set()
        planning = should_run and bool(legacy_rows)
        runtime = self.ai_runtime(profile, for_planning=planning) if ai_rows else AIRuntime.resolve(None)
        slots, deterministic, cards = {}, {}, {}
        peer_titles = set()
        if not group.get("standalone") and group_intent(settings).kind == "discover":
            peer_titles = {i.key for key, results in refs.items() if key != group["id"]
                           for result in results for i in result.items}
        flexible = {r["id"] for r in rows if automatic_shelf(r, choices[r["id"]])
                    and not (r.get("name") or r.get("theme") or r.get("instruction") or predefined_theme_pool(r)
                             or choices[r["id"]].get("instruction") or r["id"] in ai_rows
                             or r["id"] in experimental)}
        tracker = self.connections.tracker_store(profile) if has_tracker else None
        raw_preferences = tracker.snapshot(profile) if tracker else None
        signal_source = TrackerSignals(tracker) if tracker else NoSignals()
        preferences = signal_source.load(profile)
        from .title_feedback import preferences as title_preferences
        feedback = title_preferences(self.state, profile)
        if progress:
            progress("Finding recommendations…")
        for stored, row in zip(group["rows"], rows):
            inherited = stored["mode"] == "inherit"
            options = choices[row["id"]]
            name = row["name"] or row["theme"] or RECIPE_NAMES[row["recipe"]]
            card = {"id": row["id"], "type": row["type"], "mode": row["mode"], "name": name, "items": [],
                    "status": "pending", "message": "Generate a preview for this catalog."}
            if row["mode"] not in ("manual", "pinned"):
                card["target"] = options["target"]
            if row["id"] in mix:
                card["mix_genre"] = mix[row["id"]]
            cards[row["id"]] = card
            if row_id and row_id != row["id"] and row["id"] in retained:
                cards[row["id"]] = retained[row["id"]]
                continue
            if inherited and default == "keep" and row["id"] in retained and baseline["generation"] < generation:
                cards[row["id"]] = retained[row["id"]]
                continue
            if row["mode"] == "pinned" and not row["items"] and row["id"] in retained and baseline["generation"] < generation:
                cards[row["id"]] = retained[row["id"]]
                continue
            if row["mode"] == "manual" or row["mode"] == "pinned":
                items = row["items"] if row["mode"] == "pinned" else row["items"][:options["target"]]
                card.update(items=items, status="manual" if items else "empty",
                            message="" if items else "Select titles in catalog settings.")
                if items:
                    card["explanation"] = {"reason": "This collection contains titles you selected or pinned."}
                    if progress:
                        progress("Preparing your collection…", card.copy())
            elif should_run and (row_id is None or row_id == row["id"]):
                if options["source"] == "tracker" and not has_tracker:
                    card.update(status="unavailable", message="Connect a tracker and sync your preferences.")
                    continue
                use_tracker = has_tracker and not preferences.empty and (options["source"] in {"tracker", "adaptive"}
                                                                          or row["mode"] in {"tracker", "seed"})
                picked = preferences if use_tracker else PreferenceSignals()
                slot, reason = create_slot(group, row, use_tracker, cache, picked, raw_preferences if use_tracker else None)
                if slot is not None:
                    # Standard shelves enforce cached exclusions as local filters without receiving taste signals.
                    exclusions = preferences.hard_exclusions(options["exclude_watched"]) if not use_tracker else frozenset()
                    if slot.media_type is MediaType.SERIES and options["exclude_started_series"]:
                        exclusions |= preferences.started_series | preferences.in_progress
                    if slot.media_type is MediaType.MOVIE and options["exclude_in_progress_movies"]:
                        exclusions |= preferences.in_progress
                    if feedback:
                        exclusions |= feedback.exclusions(slot)
                        if (feedback.votes.get(slot.media_type) and row["id"] in flexible
                                and options["source"] in {"adaptive", "tracker"} and options["engine"] == "standard"
                                and group_intent(options).kind in {"for_you", "discover"} and slot.mode == "auto"
                                and not (slot.instruction or slot.fixed_theme or slot.theme_pool
                                         or slot.constraints or options.get("fixed_interests"))):
                            slot = replace(slot, reactions=feedback)
                    claims = reservations or selection
                    if (claims and (selection and not selection.rotating or options["duplicates"] == "strict")
                            and purpose in {"draft", "rotation"}):
                        # Filter the native fallback too, before any optional page edit.
                        held, imdb = claims.reserved_for(group, row, options, slot, ai_rows)
                        exclusions |= held
                        if imdb:
                            slot = replace(slot, reserved_imdb=slot.reserved_imdb | imdb)
                    if exclusions:
                        slot = replace(slot, filters=(slot.filters or Filters()).excluding(
                            key for key in exclusions if key.media_type is slot.media_type))
                    deterministic[row["id"]] = (slot, use_tracker, options)
                    if row["id"] in legacy_rows:
                        slot = runtime.shelf(slot, options, row_mode="ai", group_instruction=settings.get("instruction"))
                    slots[row["id"]] = (slot, use_tracker, options)
                else:
                    card.update(status="unavailable", message=reason)
        if not slots:
            return list(cards.values()), [], runtime.status.to_json() if ai_rows else None
        # Plan the whole group once before batching, so AI shelves in every batch read the same plan.
        intent = group_intent(choices[group["rows"][0]["id"]] if group.get("standalone") else settings)
        # An automatic shelf can share a batch with General discovery. Keep its
        # answer model separate, including when the tracker has no history yet.
        choice_models = {}
        if (choice_model and intent.kind in {"for_you", "discover"} and not intent.interests
                and not settings.get("instruction") and settings["policy"] != "static"):
            for key in flexible & slots.keys():
                slot, _, opts = slots[key]
                if (opts["source"] in {"adaptive", "tracker"} and opts["engine"] == "standard"
                        and not opts.get("ai_editorial") and not opts["fixed_interests"]
                        and group_intent(opts).kind in {"for_you", "discover"}
                        and slot.mode == "auto" and not (slot.fixed_theme or slot.theme_pool or slot.instruction)):
                    choice_models[key] = choice_model
        if selection and row_id is None and should_run and ai_preview is None:
            selection.personalize(profile, group, rows, cards, slots, ai_rows, preferences, history, generation, now)
        group_slots = tuple(slot for slot, _, _ in slots.values())
        spec = (replace(standalone_group(group_slots[0], intent), name=group["id"])
                if group.get("standalone") else GroupSpec(group["id"], group_slots, intent=intent))
        spec = runtime.group(spec, settings)
        client = tmdb_client(cache, credential) if credential else None
        before = client.metrics.snapshot() if client and trace is not None else None
        if before:
            prior_wait, prior_delay = client.metrics.waited, client.metrics.retry_delay
        outcome = {}
        planned_slots = [use for slot, use, _ in slots.values() if slot.mode in CONTROLLED] if planning else []
        if planned_slots:
            # The plan has one shared preference context. A metadata-only shelf keeps it general.
            outcome = runtime.plan(EngineConfig(profile=profile, seed=profile, groups={group["id"]: spec},
                                             region=settings["region"], id_policy=IdPolicy.IMDB_PREFERRED,
                                             history_depth=settings["repetition"], lookahead=0, max_alternatives=12),
                                cache, group["id"], generation, online_client=client,
                                signals=signal_source if all(planned_slots) else NoSignals(), simulated=refs,
                                purpose=purpose, cancel=cancel)
            if outcome.get("status") not in {"planned", "cached", "stored"}:
                slots = deterministic
                spec = replace(spec, slots=tuple(slot for slot, _, _ in slots.values()))
                planned_slots = []
        elif runtime.status.active and planning:
            runtime.status.reason = "No shelves in this group are eligible for AI planning."
        # Run compatible settings together, keeping already rendered siblings in the engine's
        # duplicate and theme context for rows with different tracker/availability preferences.
        batches = {}
        kept = {r["id"] for r in rows if r.get("kept_theme")}
        if kept or mix:
            # An unapproved or changed library must not participate in a scheduled refresh.
            inventory = selection.inventory if selection else _StandardPass(
                cache, library=purpose != "rotation" or self._rotation_library(baseline)).inventory
        generated = []
        if kept:
            refreshed = kept_themes.refresh(profile, group, slots, cards, preferences, inventory, history, refs,
                                             generation, now, peer_cards, next_cards)
            for key, result in refreshed.items():
                card = cards[key]
                count = len(result.items)
                note = ("Fixed theme · Titles refresh with this shelf" if count == card["target"] else
                        f"Only {count} fresh matches for this theme. Check the filters or shorten the repeat window.")
                card.update(status=result.status.value, why=result.provenance["theme"]["reason"],
                            message=note,
                            explanation={"reason": result.provenance["theme"]["reason"]},
                            fill=fill_summary(result, card["target"]),
                            items=[decorate(media_card(item.to_meta() | {"poster": poster_url(item.poster_path)},
                                                       card["type"])) for item in result.items])
                generated.append(result)
        for slot, use_tracker, options in slots.values():
            if slot.key in kept:
                continue
            if generated and options["duplicates"] != "allow":
                slot = replace(slot, filters=(slot.filters or Filters()).excluding(
                    item.key for r in generated if r.media_type == slot.media_type for item in r.items))
                slots[slot.key] = slot, use_tracker, options
            batches.setdefault((use_tracker, options["region"], options["repetition"]), []).append(slot)
        reported = set()

        def provisional(result):
            if not progress or result is None or result.row_key in reported:
                return
            if result.row_key in ai_eligible or result.row_key in experimental:
                return
            reported.add(result.row_key)
            card = cards[result.row_key]
            progress("Verifying titles…", {"id": result.row_key, "type": card["type"], "mode": card["mode"],
                     "name": result.title, "status": "provisional", "items": [decorate(media_card(
                         item.to_meta() | {"poster": poster_url(item.poster_path)}, card["type"])) for item in result.items]})
        # Resolve batches containing an explicit seed first, so automatic shelves know it is on the page.
        ordered_batches = sorted(batches.items(), key=lambda entry: not any(
            slot.mode != "auto" and slot.recipes and all(choice.recipe_id == "more_like" for choice in slot.recipes)
            for slot in entry[1]))
        for batch_index, ((use_tracker, region, repetition), batch) in enumerate(ordered_batches):
            if cancel:
                cancel.raise_if_cancelled()
            signals = signal_source if use_tracker else NoSignals()
            config = EngineConfig(profile=profile, seed=profile, groups={group["id"]: replace(spec, slots=tuple(batch))},
                                  region=region, id_policy=IdPolicy.IMDB_PREFERRED, history_depth=repetition,
                                  lookahead=0, max_alternatives=12)
            engine = (runtime.engine(config, cache, online_client=client, signals=signals, purpose=purpose) if planned_slots
                      else DiscoveryEngine(config, cache, online_client=client, signals=signals))
            if self.state is not None:  # Frozen review branches use their own scoped policy.
                engine.choice_models = choice_models
            if selection and not selection.rotating and not planned_slots:
                engine.page_selection = True
                # Only a watched title chosen by Standard may change.
                if use_tracker and not group.get("standalone") and not preferences.avoid_keywords:
                    from .dynamic_shelves import _keep
                    by_key = {r["id"]: r for r in rows}
                    engine.automatic_seeds = {s.key for s in batch
                        if by_key[s.key]["recipe"] == "composed" and not by_key[s.key]["overrides"]
                        and not choices[s.key].get("fixed_interests") and s.key not in mix
                        and not _keep(group, by_key[s.key], choices[s.key], s, None, ai_rows)}
            if purpose == "rotation" and not self._rotation_library(baseline):
                engine.semantic = None       # P11.6: unreviewed library results never publish on a schedule
            siblings = {row.row_key: row for row in (*refs.get(group["id"], ()), *generated)}
            reference = {**refs, group["id"]: list(siblings.values())}
            preview = engine.preview(group["id"], generation, now, reference=reference, history=history)
            for result in preview:
                provisional(result)
            # A kept heading or display edit can hide a repeated recipe. Give
            # that rotation the same chance to fetch alternatives as a name match.
            recent = [r for r in history if r.group == group["id"] and generation - repetition <= r.generation < generation]
            prior = {(r.row_key, r.title) for r in recent}
            prior_ideas = {(r.row_key, theme_identity(r.recipe_id, r.params, r.media_type)) for r in recent}

            def repeated(slot, result):
                return (not slot.fixed_theme and result is not None and
                        ((slot.key, result.title) in prior or
                         (slot.key, theme_identity(result.recipe_id, result.params, result.media_type)) in prior_ideas))

            def ai_unfetched(result):        # an AI-planned shelf that fell back only because its themes are not cached
                theme = (result.provenance or {}).get("theme") or {}
                return (theme.get("selection") == "deterministic-fallback"
                        and str(theme.get("selection_reason", "")).startswith("the AI themes did not fill"))
            needs_warm = any(needs_details(slot, result) or ai_unfetched(result) or
                             repeated(slot, result)
                             for slot, result in zip(batch, preview))
            stopped = None
            reserve = sum(52 + max(0, s.size - CAPACITY_REFERENCE) * EXTRA_REQUESTS_PER_TITLE
                          for _, following in ordered_batches[batch_index+1:] for s in following)
            weight = sum(52 + max(0, s.size - CAPACITY_REFERENCE) * EXTRA_REQUESTS_PER_TITLE for s in batch)
            left = requests[0] * weight // (weight + reserve)
            remaining = left
            blocked = set()
            if client is not None and requests[0] and needs_warm:
                if progress:
                    progress("Verifying titles…")
                for attempt, plan in enumerate((EDITOR_WARM if progress else WARM, RECOVER_WARM)):
                    larger = sum(EXTRA_REQUESTS_PER_TITLE * max(0, slot.size - CAPACITY_REFERENCE) for slot in batch)
                    budget = min(max(100, 52 * len(batch)) + larger, 260 + larger, remaining)
                    if not budget:
                        break
                    warming, warming_refs = engine, reference
                    if attempt and not planned_slots:
                        missing = tuple(slot for slot, result in zip(batch, preview) if needs_details(slot, result))
                        known = [result for slot, result in zip(batch, preview) if slot not in missing]
                        if missing and known:
                            # Recover only incomplete shelves. The finished siblings still shape the page.
                            recovery = replace(config, groups={group["id"]: replace(spec, slots=missing)})
                            warming = DiscoveryEngine(recovery, cache, online_client=client, signals=signals)
                            warming.choice_models = engine.choice_models
                            if purpose == "rotation" and not self._rotation_library(baseline):
                                warming.semantic = None
                            visible = {record.row_key: record for record in (*reference.get(group["id"], ()), *known)}
                            warming_refs = {**reference, group["id"]: list(visible.values())}
                    report = warming.refresh(generations={group["id"]: generation}, budget=budget, plan=plan,
                                             reference=warming_refs, history=history, now=now, plan_themes=False, cancel=cancel,
                                             **({"on_row": provisional} if progress else {}))
                    if cancel:
                        cancel.raise_if_cancelled()
                    requests[0] -= report.metrics["budget_used"]
                    remaining -= report.metrics["budget_used"]
                    for detail in report.groups.get(group["id"], {}).get(str(generation), []):
                        key = detail["row"]
                        usage[key] = usage.get(key, 0) + detail.get("requests", 0)
                        if detail.get("shortage", {}).get("budget"):
                            blocked.add(key)
                    stopped = report.stopped or stopped
                    preview = engine.preview(group["id"], generation, now, reference=reference, history=history)
                    if (not any(needs_details(s, r) for s, r in zip(batch, preview)) or
                            (stopped or "").startswith(("AuthError", "CircuitOpen", "RateLimited"))):
                        break
            info = {row["row"]: row for row in getattr(engine, "preview_diagnostics", [])}
            for slot, result in zip(batch, preview):
                card = cards[slot.key]
                if result is None:
                    card.update(status="unavailable", message=empty_message(
                        info.get(slot.key, {}), connected=credential is not None,
                        stopped="AuthError" if client and getattr(client, "_auth_failed", False) else stopped,
                        limited=client and client.metrics.rate_limited, failures=client and client.metrics.failures,
                        exhausted=remaining <= 0 or slot.key in blocked))
                    continue
                source = next(row for row in group["rows"] if row["id"] == slot.key)
                options = choices[slot.key]
                if slot.key in flexible and not slot.fixed_theme:
                    result = distinct_tail(result, peer_titles, options)
                generated.append(result)
                fallback = source["mode"] == "seed" and result.recipe_id != "more_like"
                stable_name = retained.get(slot.key, {}).get("name", "") if not options["rotate_names"] else ""
                theme = result.provenance.get("theme", {})
                if (theme.get("mode") == "auto" or theme.get("fallback") == "strategist") and theme.get("reason"):
                    card["why"] = theme["reason"]
                explanation = shelf_explanation(result, options, pool=slot.key in pool_rows, fallback=fallback,
                                                fixed=slot.fixed_theme,
                                                snapshot=raw_preferences if purpose == "draft" and use_tracker else None)
                if explanation:
                    card["explanation"] = explanation
                    pending = (raw_preferences or {}).get("coverage", {}).get("pending", 0)
                    if pending and use_tracker and slot.key not in pool_rows:
                        explanation["details"].append("Some titles in your profile still need metadata. "
                                                      "Check coverage in Taste Profile.")
                note = ("General discovery · no eligible watched titles" if fallback else
                        "Standard discovery · uses your predefined theme pool" if slot.key in ai_rows and slot.key in pool_rows else
                        ai_note(runtime.status.to_json(), result) if slot.key in ai_rows and not (
                            result.provenance.get("theme") or {}).get("source") == "instruction" else
                        instruction_note(result) if result.provenance.get("instruction") else
                        retained_message(result) if result.status.value == "last_good" else
                        "Uses your Taste Profile and synced viewing preferences" if slot.key in choice_models and use_tracker else
                        "Uses your Taste Profile preferences" if slot.key in choice_models and choice_model.adjustments else
                        "Uses your Taste Profile answers" if slot.key in choice_models else
                        "Uses your synced viewing preferences" if use_tracker else
                        "General discovery · no synced viewing preferences" if options["source"] == "adaptive" else "")
                card["fill"] = fill_summary(result, slot.size, budget_stopped=bool(
                    needs_warm and stopped and stopped.startswith("BudgetExhausted")))
                card.update(name=("" if fallback else source["name"] or source["theme"] or stable_name) or result.title,
                            items=[decorate(media_card(item.to_meta() | {"poster": poster_url(item.poster_path)},
                                                       card["type"])) for item in result.items],
                            status=result.status.value, message=note)
        if ai_eligible:
            generated = self._apply_editorial(profile, group, rows, generation, now, row_id, cards, choices, slots,
                                              ai_eligible, generated, retained, preferences, cache, history, refs,
                                              peer_cards, runtime.status.active)
        if row_id is None and local_retrieval.allowed_for(purpose, baseline) and (
            purpose != "rotation" or self._rotation_library(baseline)
        ):
            previous_results = {result.row_key: result for result in generated}
            generated = local_retrieval.improve(group, rows, cards, generated, slots, choices, ai_rows, preferences,
                                                cache, history, refs, generation, now, peer_cards=peer_cards,
                                                next_cards=next_cards, choice_models=choice_models)
            for result in generated:
                if result is previous_results[result.row_key]:
                    continue
                card = cards[result.row_key]
                card.update(name=result.title, status=result.status.value, message="",
                            why=result.provenance["theme"]["reason"],
                            explanation=shelf_explanation(result, choices[result.row_key], pool=False, fallback=False, fixed=False),
                            fill=fill_summary(result, card["target"]),
                            items=[decorate(media_card(item.to_meta() | {"poster": poster_url(item.poster_path)},
                                                       card["type"])) for item in result.items])
        if row_id is None and generated and not group.get("standalone"):
            from discovery.shelf_names import select
            automatic = {key for key in flexible if key in slots and not slots[key][0].fixed_theme}
            eligible = [r for r in generated if r.row_key in automatic and cards[r.row_key]["name"] == r.title]
            neighbors = [c.get("name") for c in (*peer_cards, *next_cards, *cards.values())]
            neighbors.extend(r.provenance.get("display_title") or r.title for group_rows in refs.values()
                             for r in group_rows)
            neighbors.extend((r.provenance.get("display_title") or r.title) for r in history
                             if r.group == group["id"] and 0 < generation - r.generation <= 2)
            names = dict(select(eligible, neighbors))
            for key, title in names.items():
                cards[key]["name"] = title
            # Preserve the original recipe title for future planner repetition checks.
            generated = [replace(r, provenance={**r.provenance, "display_title": names[r.row_key]})
                         if r.row_key in names else r for r in generated]
        if self.capture_standard is not None and row_id is None and should_run:
            self.capture_standard(group, rows, cards, generated, slots, choices, ai_rows, preferences,
                                  history, refs, generation, now)
        if should_run and ai_preview is None and (not selection or selection.rotating):
            automatic = {k for k in flexible if k in slots and not slots[k][0].fixed_theme}
            _plain_headings(generated, cards, automatic)
        if selection and row_id is None and should_run and ai_preview is None:
            selection.stage(group, rows, cards, generated, slots, choices, ai_rows, preferences,
                            history, refs, generation, now, next_cards, profile=profile, choice_models=choice_models)
        if experimental and should_run:
            candidates = set()
            for key in experimental:
                if key not in slots:
                    skipped[key] = "Standard Discovery could not build this shelf, so there was nothing to curate."
                elif not editorial_shelf.supported_configuration(slots[key][0], choices[key]):
                    skipped[key] = ("This shelf's instruction or filters (keywords, people, studios or length) need "
                                    "Standard Discovery.")
                elif row_id is None or row_id == key:
                    candidates.add(key)
            generated = self._apply_editorial(profile, group, rows, generation, now, row_id, cards, choices, slots,
                                              candidates, generated, retained, preferences, cache, history, refs,
                                              peer_cards, False, experimental=True, ai_preview=ai_preview,
                                              skipped=skipped)
        if ai_preview is not None and purpose == "draft":
            for key, reason in configured.items():
                if key in cards:
                    cards[key]["ai_outcome"] = shelf_outcome(cards[key], reason or skipped.get(key))
        if cancel:
            cancel.raise_if_cancelled()
        ai = runtime.status.to_json() | {"plan": outcome.get("status", "none")} if ai_rows else None
        if trace is not None and client is not None:
            counts = client.metrics.snapshot()
            delta = {k: counts[k]-before[k] for k in ("requests", "cache_hits", "retries", "failures", "rate_limited")}
            endpoints = {k: v-before["by_endpoint"].get(k, 0) for k,v in counts["by_endpoint"].items()}
            trace.append({"group": group["id"], **delta, "shelves": usage,
                          "reverse": sum(v for k,v in endpoints.items() if k.startswith("find/")),
                          "details": sum(endpoints.get(k, 0) for k in ("tv/{id}", "movie/{id}")),
                          "wait": round(client.metrics.waited-prior_wait, 2),
                          "retry_delay": round(client.metrics.retry_delay-prior_delay, 2),
                          "seconds": round(perf_counter()-started, 2)})
        if mix and should_run:
            from .theme_mix import settle
            def check_mix(visible):
                peers = [c for c in visible if c["id"] not in cards]
                settle(group, mix, generated, cards, slots, preferences, history, refs, generation, now,
                       inventory, profile, peers, next_cards, choice_models)
            if selection and row_id is None:
                selection.mixes.append(check_mix)
            else:
                check_mix(peer_cards)
        return list(cards.values()), generated, ai

    def _apply_editorial(self, profile, group, rows, generation, now, row_id, cards, choices, slots, eligible,
                         generated, retained, preferences, cache, history, refs, peer_cards, ai_active, *,
                         experimental=False, ai_preview=None, skipped=None):
        skipped = {} if skipped is None else skipped
        results = {record.row_key: record for record in generated}
        recent = {i.stremio_id for record in history if record.group == group["id"]
                  and generation - 2 <= record.generation < generation for i in record.items}
        known_peers = [card for row in peer_cards for card in row.get("items", ())]
        known_peers.extend({"id": item.stremio_id, "name": item.title} for key, records in refs.items()
                           if key != group["id"] for record in records for item in record.items)
        for row in rows:
            key = row["id"]
            options = choices[key]
            if key not in eligible or key not in slots or (row_id and key != row_id):
                continue
            card = cards[key]
            prior = retained.get(key)
            result = results.get(key)
            if result and (result.recipe_id in {"more_like", "more_like_these"}
                           or experimental and result.recipe_id in {"trending", "new_releases", "upcoming"}):
                # Preserve history-seeded shelves and date-driven editorial lanes.
                skipped[key] = ("This preview's theme is based on your watch history, which stays Standard."
                                if result.recipe_id.startswith("more_like") else
                                "This preview's theme is Trending, New or Upcoming, which stays Standard.")
                continue
            if experimental and ai_preview["used"]:
                skipped[key] = ONE_SHELF
                continue
            theme_source = ((result.provenance.get("theme") or {}).get("source") if result else None)
            if (self.editorial_cores is None and ai_active and options["supplement_with_standard"]
                    and not options["ai_minimum"]
                    and theme_source not in {None, "fallback", "pinned", "strategist", "instruction"}):
                continue  # The legacy planner supplies a theme without attributing any selections to AI.
            core = (self.editorial_cores or {}).get((profile, group["id"], generation, key))
            explicit_name = row.get("theme") or row.get("name") or None
            if not options["rotate_names"]:
                explicit_name = explicit_name or (prior or {}).get("name") or None
            composition = None
            occupied = [*known_peers, *(item for other, peer in cards.items() if other != key for item in peer["items"])]
            cores = (core,) if core else ()
            diagnostic = None
            meter = None
            standard_view = None
            audit = None
            if experimental:
                ai_preview["used"] = True
                audit = ai_preview["diagnostics"]
                if result is not None:      # what Standard Discovery shows for this shelf, for comparison
                    standard_view = {"name": card.get("name") or result.title, "count": len(result.items),
                                     "titles": [item.title for item in result.items[:12]]}
                client, budget = self._editorial_client(profile)
                meter = {"model": "openai/gpt-6.2-sol", "label": "GPT-6.2 Sol", "attempted": False,
                         "outcome": "provider_not_configured"}
                if client and not cores:
                    # one attempt per explicit request (the owner asked); the monthly budget still bounds every attempt
                    scope = f"{profile}/{group['id']}/{generation}/{ai_preview['request']}"
                    meter = {"model": "openai/gpt-6.2-sol", "label": "GPT-6.2 Sol", "attempted": False}
                    cores, diagnostic = editorial_shelf.propose(client, cache, client.clock, slots[key][0], options,
                                                                preferences, now, occupied, budget=budget, scope=scope,
                                                                workspace=self.editorial_operator["workspace"],
                                                                meter=meter, watch_names=self._watch_names(profile),
                                                                diagnostics=audit)
                    meter.setdefault("outcome", diagnostic or "not_requested")
                    meter["budget_usd"] = budget
                    meter["month_spent_usd"] = self.editorial_month_spend(profile, cache)
                audit["provider"] = {name: meter.get(name) for name in ("attempted", "outcome", "finish_reason", "route",
                                     "prompt_tokens", "completion_tokens", "cost_usd", "estimated_max_usd", "billing_verified")}
                audit["compositions"] = []
            proposal_positions = [proposal["position"] for proposal in (audit or {}).get("proposals", ())
                                  if proposal["ready_for_composition"]]
            for index, candidate in enumerate(cores):
                if explicit_name and explicit_name.casefold() != candidate.title.casefold():
                    continue
                core = candidate
                args = (core, slots[key][0], options, preferences, cache, now, result, occupied, recent)
                if audit is not None:
                    attempt = {"proposal": proposal_positions[index] if index < len(proposal_positions) else None,
                               "status": "composition_unavailable"}
                    audit["compositions"].append(attempt)
                    composition = editorial_shelf.generate(*args, diagnostics=attempt)
                else:
                    composition = editorial_shelf.generate(*args)
                if composition and composition.items:
                    break
            if composition is not None and composition.items:
                result = editorial_shelf.to_result(profile, group["id"], generation, slots[key][0], now, core, composition,
                                                   explicit_name=explicit_name)
                results[key] = result
                counts = composition.attribution()
                proof = result.provenance["editorial_snapshot"]
                card.update(name=result.title, status="fresh", message=editorial_shelf.MESSAGES.get(composition.status, ""),
                            items=[decorate(media_card(item.to_meta() | {"poster": poster_url(item.poster_path)},
                                                       card["type"])) for item in result.items],
                            fill=fill_summary(result, slots[key][0].size),
                            explanation={"reason": proof["reason"], "attribution": counts}, attribution=counts,
                            **({"ai_request": meter} if meter else {}),
                            **({"standard_comparison": standard_view} if standard_view else {}))
                card.pop("why", None)
                continue
            # 0.13.1: an AI shelf from an earlier private preview is not an existing theme to protect; a failed
            # attempt after it shows the Standard fallback, not an empty held shelf (published shelves are unaffected)
            continuity = None if experimental and ai_card(prior or {}) else prior
            status = editorial_shelf.fallback(row, options, result, continuity, unavailable=core is None)
            if composition is not None and status != "standard_fallback":
                # The verified Standard shelf remains the fallback whenever the hard requirements allow it; only
                # otherwise does the composition's own reason (minimum, missing core) explain the held shelf.
                status = composition.status
            counts = editorial_shelf.source_counts(status)
            if diagnostic:
                counts["diagnostic"] = diagnostic
            if composition is not None:
                counts["composition"] = composition.status
            if meter:
                card["ai_request"] = meter
            if status == "standard_fallback":
                counts["standard_fallback"] = len(result.items)
                explanation = card.get("explanation") or {}
                message = editorial_shelf.MESSAGES[status]
                if card["message"].startswith("Standard discovery · "):
                    message = f"{card['message'].rstrip('.')}. {message}"
                if options.get("instruction") and not result.provenance.get("instruction", {}).get("followed"):
                    message += " Curata could not verify the written preference."
                card.update(message=message, attribution=counts,
                            explanation=explanation | {"attribution": counts})
                results[key] = replace(result, provenance=result.provenance | {"editorial": counts})
            else:
                results.pop(key, None)
                card.update(items=[], status="unavailable", message=editorial_shelf.MESSAGES[status],
                            attribution=counts, explanation={"attribution": counts})
                card.pop("why", None)
                card.pop("fill", None)
        return list(results.values())
