"""Discovery engine: plan, refresh (background, network) and generate (offline).

Two phases keep TMDB off every latency-sensitive path:

``refresh()`` (background job, network allowed)
    For each group, simulates the current and the next ``lookahead`` generations with
    an *online* provider. This warms exactly the source pages, entity lookups and IMDb
    identities those generations will need. Bounded by a request budget, cancellable,
    and failure-tolerant: on any provider error the previous cache stays intact.

``generate()`` (called by Agent 1's publisher at rotation time; never networks)
    Re-runs the same deterministic pipeline against an *offline* provider that reads
    only the cache. Results are persisted per (profile, group, row, generation), so a
    repeated call for the same generation returns the identical rows (idempotent for
    publication retries/reconciliation).

Determinism: output is a pure function of (config, seed, generation, generation date,
cached provider data, signals, stored exposure history). All randomness is derived from
SHA-256 of seed strings; no global RNG, dict-order or set-order dependence.
"""
from __future__ import annotations

from . import review_policy
from .seed_facts import with_genres

import hashlib
import json
import math
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from .filters import Filters
from .model import (
    Candidate, IdentityStatus, IdPolicy, MediaKey, MediaType, RowItem, RowResult, RowStatus, SourceHit, variant_key,
)
from .net import (
    AuthError, BudgetExhausted, CacheMiss, Cancelled, CancelToken, CircuitOpen, Clock, ProviderError,
    RequestBudget, SystemClock,
)
from .ranking import order_by_popularity, score, seed_relationships, select
from . import coherence as _coherence, curation as _curation
from .recipes import CatalogRecipe, RecipeContext, VariantPlan, get_recipe, relaxations
from .signals import NoSignals, PreferenceSignals, SignalSource, parse_signals
from .ai.config import AIConfig, AIConfigError, parse_ai_config
from .ai.themes import Constraints, ThemeContext, ThemeRejected, parse_constraints, validate_theme
from .storage import DiscoveryStore
from . import media_mix as _media
from .media_mix import MediaMix
from .strategist import (GroupIntent, Idea, ShelfRequest, Taste, explain, family_of, generic_title as _generic_theme,
                         diversity_alternative, identity_subject, informative, liked_keys, mandated_keys, order_planned, plan_group, same_subject, strategy_angle, subject, theme_identity,
                         theme_strategy)
from .tmdb import CompileError, EntityNeed, IdentityResolver, Pool, TMDBClient, TMDBProvider, compile_discover
from .semantic import hybrid as _hybrid


MAX_POOL_PAGES = 8
PRIMARY_TRIES = 3


class DiscoveryUnavailable(RuntimeError):
    """No faithful row could be produced (nor a previous one reused). Keep the old snapshot."""


class ConfigurationError(ValueError):
    pass


# ------------------------------------------------------------------ configuration

@dataclass(frozen=True, slots=True)
class RecipeChoice:
    recipe_id: str
    params: Mapping[str, Any] | None = None   # fixed variant; None rotates through the variant space


ROW_MODES = ("fixed", "pinned", "guided", "dynamic", "auto")   # auto: the strategist chooses (P7.1)
CONTROLLED = ("guided", "dynamic")    # rows whose theme the planner chooses
DEFAULT_FALLBACK = {
    MediaType.MOVIE: ("hidden_gems", "genre_essentials", "world_cinema", "theme", "top_rated_decade", "composed"),
    MediaType.SERIES: ("hidden_gems", "genre_essentials", "world_cinema", "theme", "composed"),
}


@dataclass(frozen=True, slots=True)
class SlotSpec:
    key: str                     # must equal Agent 1's Row.key
    media_type: MediaType        # fixed: AIOMetadata catalog ids embed the type
    recipes: tuple[RecipeChoice, ...]
    size: int = 30
    min_items: int | None = None  # overrides the recipe minimum
    # Theme control (P4.1). fixed: configured recipes rotate; pinned: one exact theme forever;
    # guided: the planner chooses within ``constraints``; dynamic: the planner chooses freely.
    # For guided/dynamic rows ``recipes`` is the deterministic fallback.
    mode: str = "fixed"
    instruction: str | None = None
    constraints: Constraints | None = None
    discovery: float | None = None
    filters: Filters | None = None
    source_params: tuple[tuple[str, str], ...] = ()
    fixed_theme: bool = False
    variation: float | None = None
    duplicates: str = "avoid"
    exclude_watched: bool | None = None
    prefer_affinity_themes: bool = False
    diverse_themes: bool = False
    # P7.2: an auto shelf that rotates only through its own ``recipes`` (a predefined theme pool), still
    # planned with the page rules. False: the strategist may propose any supported theme.
    theme_pool: bool = False
    # P13 media preferences (discovery/media_mix.py). Defaults reproduce the earlier behaviour exactly.
    media_balance: str = "personalized"
    include_anime: bool = True
    # A ranking preference only. Missing and midpoint settings are equivalent.
    title_popularity: float | None = None
    # Ephemeral ranker. Never serialize a reaction into the slot or a published row.
    reactions: object = field(default=None, repr=False, compare=False)
    freshness: object = field(default=None, repr=False, compare=False)
    # Manual selections can precede the first TMDB lookup. Recheck after
    # resolving identities, without writing the owner's selections to history.
    reserved_imdb: frozenset[str] = field(default=frozenset(), repr=False, compare=False)

    def __post_init__(self):
        value = self.title_popularity
        if value is not None and (type(value) not in (int, float) or not 0 <= value <= 1):
            raise ConfigurationError(f"Row {self.key!r}: title_popularity must be a number in 0..1")

    @property
    def mix(self) -> MediaMix:
        return MediaMix(self.media_balance, self.include_anime)

    def fingerprint(self) -> str:
        data = {"k": self.key, "t": self.media_type.value, "s": self.size, "m": self.min_items,
                "r": [[c.recipe_id, dict(sorted((c.params or {}).items())) if c.params is not None else None]
                      for c in self.recipes]}
        if self.mode != "fixed":   # added only when used, so existing fingerprints are unchanged
            data["p"] = [self.mode, self.instruction, repr(self.constraints), self.discovery]
        if any((self.filters is not None, self.source_params, self.fixed_theme, self.variation is not None,
                self.duplicates != "avoid", self.exclude_watched is not None)):
            data["controls"] = [repr(self.filters), self.source_params, self.fixed_theme,
                                self.variation, self.duplicates, self.exclude_watched, self.discovery]
        if self.prefer_affinity_themes:
            data["prefer_affinity_themes"] = True
        if self.diverse_themes:
            data["diverse_themes"] = True
        if self.theme_pool:
            data["theme_pool"] = True
        if self.media_balance != "personalized":
            data["media_balance"] = self.media_balance
        if not self.include_anime:
            data["include_anime"] = False
        if self.title_popularity not in (None, 0.5):
            data["title_popularity"] = float(self.title_popularity)
        return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class GroupSpec:
    name: str
    slots: tuple[SlotSpec, ...]
    instruction: str | None = None
    discovery: float | None = None
    intent: GroupIntent | None = None   # P7.1: for_you | discover | themed | trending (strategist.py)


@dataclass(frozen=True, slots=True)
class EngineConfig:
    profile: str
    seed: str
    groups: Mapping[str, GroupSpec]
    region: str = "US"
    language: str = "en-US"
    id_policy: IdPolicy = IdPolicy.IMDB_REQUIRED
    exclude_watched: bool = True
    lookahead: int = 2
    max_alternatives: int = 14
    identity_margin: float = 2.0      # resolve identities for size * margin best candidates
    lookahead_margin: float = 1.3     # cheaper margin for generations after the next one
    history_depth: int = 3
    cross_group_penalty: float = 0.5
    refresh_budget: int = 2500        # max TMDB requests per refresh run
    min_movie_runtime: int = 40       # minutes; shorts are excluded from movie rows (live finding)
    ai: AIConfig | None = None        # optional theme planner (P4.1); None = never consulted
    preferences: PreferenceSignals = PreferenceSignals()   # static likes/avoids from the profile JSON
    discovery: float = 0.5            # default discovery-vs-familiarity for planner rows
    preferences_file: str | None = None   # catalogdiscovery.preferences/1 JSON written by Agent 1's profile job
    # P11: at most two titles of one franchise per shelf before other titles come first (ranking, not a filter;
    # person, studio and curated-set shelves are exempt). False restores the accepted P7.12 selection exactly.
    franchise_diversity: bool = True
    # P11: beyond the first CORE titles, keep only titles with corroborating evidence (several independent sources
    # or a high semantic rank); a long shelf then stops where the evidence stops instead of padding.
    tail_evidence: bool = False

    def __post_init__(self) -> None:
        seen: set[str] = set()
        for group in self.groups.values():
            if not group.slots:
                raise ConfigurationError(f"Group {group.name!r} has no slots")
            for slot in group.slots:
                if slot.key in seen:
                    raise ConfigurationError(f"Row key {slot.key!r} is used twice")
                seen.add(slot.key)
                if slot.mode not in ROW_MODES:
                    raise ConfigurationError(f"Row {slot.key!r} mode must be one of {ROW_MODES}")
                if slot.mode == "pinned" and (len(slot.recipes) != 1 or slot.recipes[0].params is None):
                    raise ConfigurationError(f"Pinned row {slot.key!r} needs exactly one theme or fixed recipe")
                if not slot.recipes:
                    raise ConfigurationError(f"Row {slot.key!r} has no recipes")
                if not 1 <= slot.size <= 100:
                    raise ConfigurationError(f"Row {slot.key!r} size must be 1..100")
                for choice in slot.recipes:
                    recipe = get_recipe(choice.recipe_id)
                    if slot.media_type not in recipe.media_types:
                        raise ConfigurationError(
                            f"Recipe {recipe.id!r} does not support {slot.media_type.value} (row {slot.key!r})")


def _discovery(value: Any, where: str) -> float | None:
    if value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ConfigurationError(f"{where}: discovery must be a number in 0..1") from None
    if not 0.0 <= value <= 1.0:
        raise ConfigurationError(f"{where}: discovery must be in 0..1")
    return value


def _slot(s: Mapping[str, Any], group: Mapping[str, Any], preferences: PreferenceSignals, today: date) -> SlotSpec:
    key, media_type = s["key"], MediaType.parse(s["type"])
    mode = s.get("mode") or ("pinned" if "theme" in s else group.get("mode") or "fixed")
    recipes = tuple(RecipeChoice(r["recipe"], r.get("params")) if isinstance(r, Mapping) else RecipeChoice(str(r))
                    for r in s.get("recipes", ()))
    if "theme" in s:
        if mode != "pinned":
            raise ConfigurationError(f"Row {key!r}: a 'theme' makes the row pinned")
        try:
            theme = validate_theme(s["theme"], ThemeContext(media_type, today, signals=preferences,
                                                            discovery=_discovery(s.get("discovery"), key) or 0.5))
        except ThemeRejected as error:
            raise ConfigurationError(f"Row {key!r}: pinned theme rejected: {error}") from None
        if theme.title_source == "generated" and s["theme"].get("title"):
            raise ConfigurationError(f"Row {key!r}: pinned title rejected: {'; '.join(theme.notes)}")
        recipes = (RecipeChoice(theme.recipe_id, theme.params),)
    if (mode in CONTROLLED or mode == "auto") and not recipes:
        recipes = tuple(RecipeChoice(r) for r in DEFAULT_FALLBACK[media_type])
    try:
        constraints = parse_constraints(s.get("constraints"), media_type, today) if mode == "guided" else None
    except ValueError as error:
        raise ConfigurationError(f"Row {key!r}: {error}") from None
    if s.get("constraints") and mode != "guided":
        raise ConfigurationError(f"Row {key!r}: constraints apply to guided rows only")
    try:
        mix = _media_mix(s, group)
    except ValueError as error:
        raise ConfigurationError(f"Row {key!r}: {error}") from None
    popularity = s.get("title_popularity")
    if popularity in (None, "inherit"):
        popularity = group.get("title_popularity")
    return SlotSpec(key=key, media_type=media_type, recipes=recipes, size=int(s.get("size", 30)),
                    min_items=s.get("min_items"), mode=mode,
                    instruction=str(s["instruction"]) if s.get("instruction") else None,
                    constraints=constraints, discovery=_discovery(s.get("discovery"), key),
                    theme_pool=bool(s.get("theme_pool", False)),
                    media_balance=mix.balance, include_anime=mix.include_anime, title_popularity=popularity)


def _media_mix(shelf: Mapping[str, Any], group: Mapping[str, Any]) -> MediaMix:
    """A shelf's own setting wins; "inherit" (or nothing) takes the group's; the group defaults to the earlier
    behaviour (personalized, anime included)."""
    balance = shelf.get("media_balance")
    if balance in (None, "inherit"):
        balance = group.get("media_balance") or "personalized"
    anime = shelf.get("include_anime")
    if anime in (None, "inherit"):
        anime = group.get("include_anime", True)
    if type(anime) is not bool:
        raise ValueError("include_anime must be true, false or inherit")
    return MediaMix(str(balance), anime)


def standalone_group(slot: SlotSpec, intent: GroupIntent | None = None, *, instruction: str | None = None,
                     discovery: float | None = None) -> GroupSpec:
    """A standalone shelf (P7.2): a one-shelf group named after the shelf, with every shelf capability.

    Homepage-wide rules still apply through the other groups' live rows and recent history (one Because-You-
    Watched shelf in total, no repeated themes), so standalone shelves behave like shelves of one page."""
    return GroupSpec(slot.key, (slot,), instruction, discovery, intent or GroupIntent())


def load_config(source: str | Path | Mapping[str, Any]) -> EngineConfig:
    data = json.loads(Path(source).read_text(encoding="utf-8")) if not isinstance(source, Mapping) else source
    try:
        ai = parse_ai_config(data.get("ai"))
    except AIConfigError as error:
        raise ConfigurationError(str(error)) from None
    preferences = parse_signals(data.get("preferences") or {}, source="config", explicit=True) if data.get("preferences") \
        else PreferenceSignals()
    today = date.today()
    groups = {}
    for name, group in data["groups"].items():
        slots = tuple(_slot(s, group, preferences, today) for s in group["rows"])
        try:
            intent = GroupIntent.parse(group.get("intent"))
        except (TypeError, ValueError) as error:
            raise ConfigurationError(f"Group {name!r}: {error}") from None
        groups[name] = GroupSpec(name, slots, str(group["instruction"]) if group.get("instruction") else None,
                                 _discovery(group.get("discovery"), name), intent)
    options = {k: data[k] for k in ("region", "language", "exclude_watched", "lookahead", "max_alternatives",
                                    "identity_margin", "lookahead_margin", "history_depth", "cross_group_penalty", "refresh_budget", "min_movie_runtime")
               if k in data}
    if "id_policy" in data:
        options["id_policy"] = IdPolicy(data["id_policy"])
    if "discovery" in data:
        options["discovery"] = _discovery(data["discovery"], "profile")
    if data.get("preferences_file"):
        options["preferences_file"] = str(data["preferences_file"])
    return EngineConfig(profile=data["profile"], seed=str(data.get("seed", data["profile"])), groups=groups,
                        ai=ai, preferences=preferences, **options)


# ------------------------------------------------------------------ results

@dataclass(frozen=True, slots=True)
class GroupResult:
    profile: str
    group: str
    generation: int
    rows: tuple[RowResult, ...]
    reused: bool = False

    def payload(self) -> dict[str, dict[str, Any]]:
        return {row.row_key: row.catalog_payload() for row in self.rows}


@dataclass(slots=True)
class RefreshReport:
    started_at: float
    finished_at: float = 0.0
    groups: dict[str, dict[str, Any]] = field(default_factory=dict)
    stopped: str | None = None
    metrics: dict[str, Any] = field(default_factory=dict)
    pruned: dict[str, int] = field(default_factory=dict)
    timeline: list[dict[str, Any]] = field(default_factory=list)   # when each (group, generation) finished
    repairs: list[dict[str, Any]] = field(default_factory=list)
    ai: list[dict[str, Any]] = field(default_factory=list)         # planner outcome per (group, generation)

    @property
    def ok(self) -> bool:
        return self.stopped is None and all(
            row["status"] != "insufficient" for g in self.groups.values() for gen in g.values() for row in gen)

    def to_json(self) -> dict[str, Any]:
        return {"started_at": self.started_at, "finished_at": self.finished_at, "stopped": self.stopped,
                "groups": self.groups, "metrics": self.metrics, "pruned": self.pruned,
                "timeline": self.timeline, "repairs": self.repairs, "ai": self.ai}


@dataclass(frozen=True, slots=True)
class WarmPlan:
    """How hard one refresh pass works. ``None`` fields fall back to the engine config.

    ``QUICK`` is the progressive first pass: only the next generation, identities for
    ~1.15x the row size, no page deepening and few alternatives. It produces a usable
    homepage with roughly a third of the requests; a following full pass reuses every
    cached response and widens margins, look-ahead and alternatives.
    """
    identity_margin: float | None = None
    lookahead: int | None = None
    lookahead_margin: float | None = None
    page_boost: bool = True
    max_alternatives: int | None = None
    fill: str = "size"   # "size": verify enough for full rows; "minimum": just each row's min_items
    share_requests: bool = False  # Keep identity checks and later dashboard shelves reachable.


QUICK = WarmPlan(identity_margin=1.15, lookahead=0, page_boost=False, max_alternatives=4)
FIRST_PAINT = WarmPlan(identity_margin=1.2, lookahead=0, page_boost=False, max_alternatives=3, fill="minimum")
FULL = WarmPlan()


def stable_order(items: Sequence[Any], seed: str, key=lambda x: json.dumps(x, sort_keys=True, default=str)) -> list:
    """Seeded permutation that depends only on the seed and each item's own key."""
    return sorted(items, key=lambda x: hashlib.sha256(f"{seed}\x1f{key(x)}".encode()).digest())


def _date_of(now: float) -> date:
    return datetime.fromtimestamp(now, timezone.utc).date()


# ------------------------------------------------------------------ engine

LONG_WINDOW = 10        # P11.10: rotations of page history the planner's soft long memory looks back
TITLE_MEMORY = (1.0, 0.75, 0.5, 0.35, 0.25, 0.15)   # title freshness weight by rotations since shown


class DiscoveryEngine:
    retrieval: str | None = None     # "provider" | "budget" | None: how the last refresh() went (rc.2 retention)

    def __init__(self, config: EngineConfig, store: DiscoveryStore, *, online_client: TMDBClient | None = None,
                 signals: SignalSource | None = None, clock: Clock | None = None,
                 reverse_verify: bool = True, planner=None) -> None:
        self.config = config
        self.store = store
        self.clock = clock or (online_client.clock if online_client else SystemClock())
        self.signal_source = signals or NoSignals()
        self.reverse_verify = reverse_verify
        self.page_selection = False
        self.automatic_seeds = frozenset()
        # Set only on a request's Studio engine. Never put answers in a slot, a
        # fingerprint, the AI configuration or the tracker signal projection.
        self.choice_models = None
        self.online_client = online_client
        self.planner = planner          # discovery.ai.planner.ThemePlanner or None
        # P11: optional discovery-library runtime (discovery.semantic.runtime.LibraryRuntime or anything with
        # ``session() -> SemanticSession | None``). None, or no installed library: deterministic discovery only.
        from .semantic import runtime as _runtime
        self.semantic = _runtime.default()
        offline = TMDBClient(store, transport=None, clock=self.clock, language=config.language, offline=True)
        self.offline_provider = TMDBProvider(offline, region=config.region)
        self.offline_identities = IdentityResolver(offline, reverse_verify=reverse_verify)

    # ---- public API

    def generate(self, group: str, generation: int, row_keys: Iterable[str] | None = None,
                 now: float | None = None) -> GroupResult:
        """Offline, idempotent generation of one group snapshot. Raises DiscoveryUnavailable."""
        spec = self._group(group)
        slots = self._slots(spec, row_keys)
        stored = [self.store.row_get(self.config.profile, group, s.key, generation) for s in slots]
        if all(r is not None and r.provenance.get("slot_fingerprint") == s.fingerprint()
               for r, s in zip(stored, slots)):
            return GroupResult(self.config.profile, group, generation, tuple(stored), reused=True)
        now = self.clock.time() if now is None else now
        rows, _ = self._run_group(spec, slots, generation, now, self.offline_provider, self.offline_identities,
                                  None, persist_history=True)
        missing = [s.key for s, r in zip(slots, rows) if r is None]
        if missing:
            raise DiscoveryUnavailable(f"Group {group!r} generation {generation}: no faithful content for {missing}")
        for row in rows:
            self.store.row_put(row)
        return GroupResult(self.config.profile, group, generation, tuple(rows))

    def preview(self, group: str, generation: int, now: float | None = None, *,
                row_keys: Iterable[str] | None = None,
                reference: Mapping[str, list[RowResult]] | None = None,
                history: Sequence[RowResult] = (), salt: str = "") -> list[RowResult | None]:
        """Offline dry run without persisting anything.

        ``salt`` (P7.2): a preview-only variation key. The same salt always replays the same preview; a new
        salt explores other eligible themes and title orders for the same generation ("regenerate"). Real
        generations never use a salt."""
        spec = self._group(group)
        now = self.clock.time() if now is None else now
        rows, self.preview_diagnostics = self._run_group(spec, self._slots(spec, row_keys), generation, now, self.offline_provider,
                                  self.offline_identities, None, persist_history=False,
                                  simulated=reference, preview_history=history, salt=salt)
        return rows

    def refresh(self, groups: Iterable[str] | None = None, *, generations: Mapping[str, int] | None = None,
                cancel: CancelToken | None = None, budget: int | None = None,
                plan: WarmPlan | None = None, reference: Mapping[str, list[RowResult]] | None = None,
                history: Sequence[RowResult] = (), now: float | None = None, plan_themes: bool = True,
                salt: str = "", on_row: Callable[[RowResult], None] | None = None) -> RefreshReport:
        """Warm up future generations without persisting generated rows.

        ``on_row`` receives each verified online row once per group, shelf and generation, including rows
        recovered during repair. These rows are provisional and may differ from the final offline snapshot.
        """
        plan = plan or FULL
        margin0 = plan.identity_margin or self.config.identity_margin
        margin_ahead = plan.lookahead_margin or self.config.lookahead_margin
        lookahead = self.config.lookahead if plan.lookahead is None else plan.lookahead
        alternatives = plan.max_alternatives or self.config.max_alternatives
        if self.online_client is None:
            raise ConfigurationError("refresh() needs an online TMDB client")
        client = self.online_client
        client.budget = RequestBudget(budget if budget is not None else self.config.refresh_budget)
        client.budget.shared = plan.share_requests
        provider = TMDBProvider(client, region=self.config.region)
        identities = IdentityResolver(client, reverse_verify=self.reverse_verify)
        report = RefreshReport(started_at=self.clock.time())
        names = list(groups) if groups is not None else list(self.config.groups)
        simulated = dict(reference or {})
        forecast = self.clock.time() if now is None else now
        emitted: set[tuple[str, str, int]] = set()

        def emit(row: RowResult) -> None:
            key = (row.group, row.row_key, row.generation)
            if on_row is not None and key not in emitted:
                if cancel is not None:
                    cancel.raise_if_cancelled()
                emitted.add(key)
                on_row(row)
                if cancel is not None:
                    cancel.raise_if_cancelled()

        callback = emit if on_row is not None else None
        if plan_themes and self.planner is not None:
            self.planner.new_run()
        try:
            firsts: dict[str, int] = {}
            for name in names:
                self._group(name)
                if generations and name in generations:
                    firsts[name] = int(generations[name])
                else:
                    latest = self.store.latest_generation(self.config.profile, name)
                    firsts[name] = 0 if latest is None else latest + 1
                report.groups[name] = {}
            # Breadth-first: every group's next generation before any look-ahead, so a budget
            # cut-off degrades look-ahead coverage instead of starving whole groups.
            for step in range(lookahead + 1):
                for name in names:
                    if cancel is not None:
                        cancel.raise_if_cancelled()
                    spec, gen = self.config.groups[name], firsts[name] + step
                    outcome = self.plan(name, gen, simulated=simulated, cancel=cancel) if plan_themes else None
                    if outcome is not None:
                        report.ai.append(outcome.to_json())
                    rows, diagnostics = self._run_group(
                        spec, list(spec.slots), gen, forecast, provider, identities, cancel,
                        persist_history=False, simulated=simulated, margin=margin0 if step == 0 else margin_ahead,
                        max_alternatives=alternatives, page_boost=plan.page_boost, fill=plan.fill, preview_history=history,
                        salt=salt, on_row=callback)
                    report.groups[name][str(gen)] = diagnostics
                    report.timeline.append({"group": name, "generation": gen,
                                            "seconds": round(self.clock.time() - report.started_at, 1),
                                            "requests": client.budget.used,
                                            "rows_ready": sum(r is not None for r in rows), "rows": len(rows)})
                    if step == 0:  # later groups see what this group is about to show
                        simulated[name] = [r for r in rows if r is not None]
                if step == 0:
                    self._repair(names, firsts, provider, identities, cancel, simulated, margin0, alternatives,
                                 plan, report, history, forecast, salt=salt, on_row=callback)
        except (BudgetExhausted, CircuitOpen, AuthError, Cancelled) as error:
            report.stopped = f"{type(error).__name__}: {error}"
        # P11.8 (rc.2): how retrieval went, for the next offline preview's retention decision. Provider trouble
        # (failed requests, an open circuit, rejected credentials) is not the same as a budget that ran out.
        failures = client.metrics.failures
        stopped = report.stopped or ""
        self.retrieval = ("provider" if failures or stopped.startswith(("CircuitOpen", "AuthError")) else
                          "budget" if stopped.startswith("BudgetExhausted") else None)
        report.metrics = client.metrics.snapshot() | {"budget_used": client.budget.used,
                                                      "identity_status": self.store.identity_stats(),
                                                      "cache": self.store.cache_stats()}
        report.pruned = self.store.prune(self.clock.time())
        report.finished_at = self.clock.time()
        return report

    def _repair(self, names, firsts, provider, identities, cancel, simulated, margin, alternatives, plan,
                report, history, forecast, *, salt: str = "", on_row: Callable[[RowResult], None] | None = None) -> None:
        """Offline check of the next generation; top up groups whose rows would not generate.

        The online simulation and offline generation can diverge (offline a row may use identities
        verified for other rows and grow, consuming titles a later row counted on). One targeted
        pass at a wider margin closes the gap.
        """
        for name in names:
            spec, gen = self.config.groups[name], firsts[name]
            rows = self._run_group(spec, list(spec.slots), gen, forecast, self.offline_provider,
                                   self.offline_identities, None, persist_history=False, simulated=simulated,
                                   preview_history=history, salt=salt)[0]
            if all(r is not None for r in rows):
                continue
            missing = [s.key for s, r in zip(spec.slots, rows) if r is None]
            self._run_group(spec, list(spec.slots), gen, forecast, provider, identities, cancel,
                            persist_history=False, simulated=simulated, margin=max(margin * 1.6, 1.6),
                            max_alternatives=alternatives, page_boost=plan.page_boost, fill=plan.fill,
                            preview_history=history, salt=salt, on_row=on_row)
            report.repairs.append({"group": name, "generation": gen, "rows": missing,
                                   "requests": self.online_client.budget.used})

    # ---- internals

    def _group(self, name: str) -> GroupSpec:
        try:
            return self.config.groups[name]
        except KeyError:
            raise DiscoveryUnavailable(f"Group {name!r} is not configured for discovery") from None

    def _slots(self, spec: GroupSpec, row_keys: Iterable[str] | None) -> list[SlotSpec]:
        if row_keys is None:
            return list(spec.slots)
        by_key = {s.key: s for s in spec.slots}
        keys = list(row_keys)
        unknown = [k for k in keys if k not in by_key]
        if unknown:
            raise DiscoveryUnavailable(f"Rows {unknown} are not configured in group {spec.name!r}")
        return [by_key[k] for k in keys]

    def _signals(self) -> PreferenceSignals:
        try:
            loaded = self.signal_source.load(self.config.profile)
        except Exception:  # a broken tracker must never block discovery
            loaded = PreferenceSignals(source="unavailable")
        signals = loaded.merged(self.config.preferences)
        if review_policy.variant() != "legacy" and signals.seeds:
            signals = with_genres(signals, self.offline_provider.client,
                                  ((s.key, s.year) for s in signals.seeds[:100]))
        return signals

    # ---- theme planning (P4.1)

    def private_titles(self, signals: PreferenceSignals, now: float):
        from .ai.privacy import PrivateTitles
        reader = getattr(self.signal_source, "watched_titles", None)
        try:
            names = reader(self.config.profile) if reader is not None else ()
        except Exception:   # when history is unavailable, withhold free text and retain local discovery
            return PrivateTitles(signals, available=False)
        session = _hybrid.current()
        return PrivateTitles(signals, names=names, store=self.store, now=now,
                             snapshot=getattr(session, "snapshot", None))

    def _discovery_level(self, spec: GroupSpec, signals: PreferenceSignals) -> float:
        for value in (spec.discovery, signals.discovery, self.config.discovery):
            if value is not None:
                return float(value)
        return 0.5

    def plan(self, group: str, generation: int, *, simulated: Mapping[str, list[RowResult]] | None = None,
             cancel: CancelToken | None = None):
        """Ensure an AI theme plan for (group, generation). Online only; never raises provider errors."""
        if self.planner is None or self.config.ai is None or not self.config.ai.enabled:
            return None
        from .ai.planner import row_requests
        spec = self._group(group)
        signals = self._signals()
        now = self.clock.time()
        rows = row_requests(spec.slots, self._discovery_level(spec, signals), _date_of(now), spec.instruction,
                            self.config.ai.generic_themes)
        if not rows:
            return None
        context = self.plan_context(spec, generation, signals, simulated or {}, now)
        return self.planner.ensure(group, generation, rows, context, group_instruction=spec.instruction,
                                   group_discovery=self._discovery_level(spec, signals), cancel=cancel)

    def plan_request(self, group: str, generation: int) -> dict[str, Any] | None:
        """The exact AI request body ``plan()`` would send now (no network). None without planner rows."""
        if self.planner is None or self.config.ai is None or not self.config.ai.models:
            return None
        from .ai.planner import row_requests
        spec, signals, now = self._group(group), self._signals(), self.clock.time()
        rows = row_requests(spec.slots, self._discovery_level(spec, signals), _date_of(now), spec.instruction,
                            self.config.ai.generic_themes)
        if not rows:
            return None
        return self.planner.dry_request(group, generation, rows, self.plan_context(spec, generation, signals, {}, now),
                                        group_instruction=spec.instruction,
                                        group_discovery=self._discovery_level(spec, signals))

    def plan_context(self, spec: GroupSpec, generation: int, signals: PreferenceSignals,
                     simulated: Mapping[str, list[RowResult]], now: float):
        """Keep rendered titles for local duplicate checks and rebuild descriptions for AI separately."""
        from .ai.planner import PlanContext, theme_identity
        from .ai.privacy import public_shelf_name
        depth = self.config.ai.history_generations
        today, private = _date_of(now), self.private_titles(signals, now)
        homepage: list[tuple[str, str]] = []
        public_homepage: list[tuple[str, str]] = []
        others = [r for r in self.store.latest_rows(self.config.profile, exclude_group=spec.name)
                  if r.group not in simulated]
        others += [r for g, rows in simulated.items() if g != spec.name for r in rows]
        controlled = [s for s in spec.slots if s.mode in CONTROLLED]
        for slot in spec.slots:
            if slot.mode not in CONTROLLED:
                others += self.store.row_history(self.config.profile, spec.name, slot.key, generation, 1)
        facets = set()
        for row in others:
            if row.status is not RowStatus.LAST_GOOD:
                facets.add((row.media_type.value, get_recipe(row.recipe_id).facets(row.params, row.media_type)))
            homepage.append((row.media_type.value, row.title))
            name = public_shelf_name(row.recipe_id, row.params, row.media_type, today, private,
                                     editorial_title=(row.provenance.get("theme") or {}).get("external_title"))
            if name:
                public_homepage.append((row.media_type.value, name))
        # Rows with one fixed theme are known from configuration even before anything is generated.
        for name, group in self.config.groups.items():
            for slot in group.slots:
                if (name == spec.name and slot.mode in CONTROLLED) or len(slot.recipes) != 1 \
                        or slot.recipes[0].params is None:
                    continue
                choice = slot.recipes[0]
                facets.add((slot.media_type.value, get_recipe(choice.recipe_id).facets(choice.params, slot.media_type)))
                if choice.params.get("title"):
                    homepage.append((slot.media_type.value, str(choice.params["title"])))
                name = public_shelf_name(choice.recipe_id, choice.params, slot.media_type, today, private)
                if name:
                    public_homepage.append((slot.media_type.value, name))
        recent, identities = [], set()
        public_recent = []
        controlled_keys = {s.key for s in controlled}
        # During look-ahead the previous generation exists only as this refresh's simulation.
        own = [r for r in simulated.get(spec.name, ()) if r.row_key in controlled_keys and r.generation < generation]
        shown: set[tuple[str, int]] = set()
        for slot in controlled:
            stored = self.store.row_history(self.config.profile, spec.name, slot.key, generation, depth)
            for row in [r for r in own if r.row_key == slot.key] + stored:
                shown.add((row.row_key, row.generation))
                identities.add(theme_identity(row.recipe_id, row.params, row.media_type))
                recent.append(row.title)
                name = public_shelf_name(row.recipe_id, row.params, row.media_type, today, private,
                                         editorial_title=(row.provenance.get("theme") or {}).get("external_title"))
                if name:
                    public_recent.append(name)
        by_key = {s.key: s for s in controlled}
        for past in range(generation - 1, max(-1, generation - 1 - depth), -1):
            plan = self.planner.stored(spec.name, past) or {}
            for key, themes in plan.get("rows", {}).items():
                # P8b: the shelf may have shown another alternative than the AI's first (hybrid selection); a row
                # that was actually produced is authoritative, the first alternative only stands in for a missing one
                if key in by_key and themes and (key, past) not in shown:
                    identities.add(theme_identity(themes[0]["recipe"], themes[0]["params"], by_key[key].media_type))
                    if themes[0].get("title"):
                        recent.append(themes[0]["title"])
                    name = public_shelf_name(themes[0]["recipe"], themes[0]["params"], by_key[key].media_type, today,
                                             private, editorial_title=self.planner.public_title(plan, themes[0]))
                    if name:
                        public_recent.append(name)
        theme_context = None
        if hasattr(self.signal_source, "theme_context"):   # Agent 1's TrackerSignals (P3.1)
            try:
                theme_context = self.signal_source.theme_context(self.config.profile)
            except Exception:   # a broken tracker must never block planning
                theme_context = None
        # P12.2: "describe" themes are offered only while a library session is active (refresh pins one)
        library = _hybrid.current() is not None and _curation.on("instructions")
        return PlanContext(today, signals, tuple(dict.fromkeys(homepage)), tuple(dict.fromkeys(recent)),
                           frozenset(identities), frozenset(facets), theme_context, library, private,
                           tuple(dict.fromkeys(public_homepage)), tuple(dict.fromkeys(public_recent)))

    def _planned(self, group: str, generation: int, slot: SlotSpec) -> list[dict[str, Any]]:
        if slot.mode not in CONTROLLED:
            return []
        themes = []
        if self.planner is not None and self.config.ai is not None and self.config.ai.enabled:
            themes = [t for t in self.planner.themes(group, generation, slot.key)
                      if slot.media_type in get_recipe(t["recipe"]).media_types]
            if themes and _curation.on("composition"):
                # P12.6: each AI theme is followed by its refined variants (AI-inferred era or place removed), tried
                # only when the theme before them comes up short
                from .ai.refine import variants
                today = _date_of(self.clock.time())
                themes = [v for t in themes for v in (t, *variants(t, slot.media_type, slot.constraints, today))]
            if themes and slot.instruction and _curation.on("instructions"):
                # P12.7 local-first: a clear instruction the library answers confidently keeps the local reading
                # first; the AI's themes stay as alternatives
                route, why = self._instruction_route(slot)
                if route == "local":
                    themes = [*self._instructed(slot), *themes]
        return themes or self._instructed(slot)

    def _instruction_route(self, slot: SlotSpec) -> tuple[str, str]:
        from .semantic.described import instruction_route
        memo = self.__dict__.setdefault("_routes", {})
        key = (slot.instruction, slot.media_type)
        if key not in memo:
            memo[key] = instruction_route(slot.instruction, slot.media_type, _hybrid.current())
        return memo[key]

    def _instructed(self, slot: SlotSpec) -> list[dict[str, Any]]:
        """P12.1: a dynamic shelf's written instruction, read on the host (no generative AI), when no AI plan exists.

        Without this the instruction was ignored whenever AI was off, unavailable or over budget (the shelf ran the
        deterministic fallbacks). A description becomes a ``described`` theme (library retrieval + hard facets) only
        when the library holds enough titles for it; facets alone become a ``composed`` theme."""
        if slot.mode != "dynamic" or not slot.instruction or not _curation.on("instructions"):
            return []
        from .semantic.described import attribute, compile_instruction
        memo = getattr(self, "_instruction_memo", None)
        if memo is None:
            memo = self._instruction_memo = {}
        key = (slot.instruction, slot.media_type)
        if key not in memo:
            memo[key] = compile_instruction(slot.instruction, slot.media_type)
        reading = memo[key]
        status = self.__dict__.setdefault("_instruction_status", {})
        if reading.params is None:
            status[key] = {"applied": False, "reason": reading.reason, "notes": list(reading.notes)}
            return []
        params = dict(reading.params)
        if reading.recipe == "described":
            from .semantic.hybrid import current
            from .strategist import MIN_SUPPLY
            session = current()
            media = "movie" if slot.media_type is MediaType.MOVIE else "tv"
            if session is None:
                status[key] = {"applied": False, "notes": list(reading.notes),
                               "reason": "describing a shelf needs the discovery library, which is not active"}
                return []
            supply = _coherence.query_supply(session, params["q"], media, attribute(params))
            if supply < MIN_SUPPLY:
                status[key] = {"applied": False, "notes": list(reading.notes),
                               "reason": f"the discovery library holds too few matching titles ({supply})"}
                return []
        status[key] = {"applied": True, "recipe": reading.recipe, "title": params.get("title"),
                       "notes": list(reading.notes)}
        return [{"recipe": reading.recipe, "params": params, "source": "instruction", "title_source": "owner",
                 "rationale": "the shelf's written instruction, read on the host", "notes": list(reading.notes)}]

    def _guided_fallbacks(self, slot: SlotSpec, generation: int, signals: PreferenceSignals,
                          discovery: float) -> list[dict[str, Any]]:
        """Deterministic composed themes that honour a guided row's constraints without AI."""
        from .composed import canonical, compose_title
        c = slot.constraints
        if c is None or not c.restricts_content:
            return []
        order = ("balanced", "acclaimed", "gems")
        if self.config.ai is not None:
            order = ("gems", "acclaimed", "balanced") if discovery >= 0.6 else \
                    ("popular", "balanced", "acclaimed") if discovery <= 0.4 else order
        modes = [m for m in order if m in c.modes] or list(c.modes)[:1]
        start = generation % len(modes)
        out = []
        for mode in modes[start:] + modes[:start]:
            params = canonical({
                "mode": mode, "genres_all": c.genres_all, "genres_any": c.genres_any,
                "genres_none": set(c.genres_none) | (signals.avoided_genres(slot.media_type) - set(c.genres_all)),
                "keywords_any": c.keywords_any, "keywords_none": signals.avoid_keywords,
                "languages_none": signals.avoid_languages - {c.language}, "language": c.language,
                "country": c.country, "year_from": c.year_from, "year_to": c.year_to, "discovery": discovery})
            params["title"] = compose_title(params, slot.media_type)
            out.append(params)
        return out

    def _alternatives(self, slot: SlotSpec, group: str, generation: int, signals: PreferenceSignals,
                      today: date, salt: str = "") -> list[tuple[CatalogRecipe, dict[str, Any]]]:
        """Planned themes first (planner rows), then guided fallbacks, then the recipe rotation."""
        out: list[tuple[CatalogRecipe, dict[str, Any]]] = []
        for theme in self._planned(group, generation, slot):
            recipe = get_recipe(theme["recipe"])
            out.append((recipe, dict(theme["params"])))
            out.extend((recipe, p) for p in relaxations(recipe, theme["params"]))
        if slot.mode == "guided":
            composed = get_recipe("composed")
            spec = self.config.groups.get(group)
            discovery = slot.discovery if slot.discovery is not None else \
                self._discovery_level(spec, signals) if spec else self.config.discovery
            for params in self._guided_fallbacks(slot, generation, signals, discovery):
                out.append((composed, params))
                out.extend((composed, p) for p in relaxations(composed, params))
            if slot.constraints is not None and slot.constraints.restricts_content:
                return out   # configured recipes cannot guarantee the constraints
        return out + self._rotation(slot, group, generation, signals, today, salt)

    def _rotation(self, slot: SlotSpec, group: str, generation: int, signals: PreferenceSignals,
                  today: date, salt: str = "") -> list[tuple[CatalogRecipe, dict[str, Any]]]:
        base = f"{self.config.seed}|{self.config.profile}|{group}|{slot.key}" + (f"|{salt}" if salt else "")
        choices = stable_order(list(slot.recipes), base + "|recipes",
                               key=lambda c: c.recipe_id + json.dumps(c.params, sort_keys=True, default=str))
        if slot.fixed_theme:
            choice = choices[0]
            recipe = get_recipe(choice.recipe_id)
            variants = [dict(choice.params)] if choice.params is not None else stable_order(
                recipe.variants(slot.media_type, signals, today), f"{base}|{recipe.id}")
            if not variants:
                return []
            return [(recipe, variants[0]), *((recipe, p) for p in relaxations(recipe, variants[0]))]
        n = len(choices)
        start = generation % n
        ordered = choices[start:] + choices[:start]
        per_recipe: list[tuple[CatalogRecipe, list[dict[str, Any]]]] = []
        for choice in ordered:
            recipe = get_recipe(choice.recipe_id)
            if choice.params is not None:
                variants = [dict(choice.params)]
            else:
                variants = stable_order(recipe.variants(slot.media_type, signals, today), f"{base}|{recipe.id}")
                # Keep an automatic fallback from undoing the planner's medium boundary.
                # Explicit variants, selected pools and unpersonalized exploration remain available.
                if (recipe.id == "world_cinema" and slot.mode in ("auto", "dynamic") and not slot.theme_pool
                        and signals.anime_without_japanese_live_action and "ja" not in signals.explicit_languages
                        and not (slot.filters and "ja" in slot.filters.languages)):
                    variants = [v for v in variants if v.get("lang") != "ja"]
            if variants:
                offset = (generation // n) % len(variants)
                per_recipe.append((recipe, variants[offset:] + variants[:offset]))
        # Primary recipe's next few variants first, then round-robin across every recipe so a
        # slot with several recipes reaches its alternatives before exhausting one recipe.
        sequence: list[tuple[CatalogRecipe, dict[str, Any]]] = []
        if per_recipe:
            recipe, variants = per_recipe[0]
            sequence += [(recipe, v) for v in variants[:PRIMARY_TRIES]]
            cursors = [PRIMARY_TRIES] + [0] * (len(per_recipe) - 1)
            while any(c < len(v) for c, (_, v) in zip(cursors, per_recipe)):
                for i, (recipe, variants) in enumerate(per_recipe):
                    if cursors[i] < len(variants):
                        sequence.append((recipe, variants[cursors[i]]))
                        cursors[i] += 1
        out: list[tuple[CatalogRecipe, dict[str, Any]]] = []
        for recipe, params in sequence:
            out.append((recipe, params))
            out.extend((recipe, p) for p in relaxations(recipe, params))
        return out

    def _semantic_session(self):
        """The library session for the running operation (one consistent library version per call)."""
        session = _hybrid.current()
        if session is None and self.semantic is not None:
            try:
                session = self.semantic.session()
            except Exception:  # noqa: BLE001 - a broken library never breaks discovery
                session = None
        return session

    def _run_group(self, spec: GroupSpec, slots: list[SlotSpec], generation: int, now: float,
                   provider: TMDBProvider, identities: IdentityResolver, cancel: CancelToken | None, **kwargs):
        session = self._semantic_session()
        token = _hybrid.CURRENT.set(session) if session and _hybrid.current() is not session else None
        budget = self.online_client.budget if not provider.offline and self.online_client else None
        ceiling = budget.limit if budget else None
        try:
            return self._run_group_inner(spec, slots, generation, now, session.wrap(provider) if session else provider,
                                         identities, cancel, **kwargs)
        finally:
            if budget and budget.shared:
                budget.limit = ceiling
            if token is not None:
                _hybrid.CURRENT.reset(token)

    def _run_group_inner(self, spec: GroupSpec, slots: list[SlotSpec], generation: int, now: float,
                   provider: TMDBProvider, identities: IdentityResolver, cancel: CancelToken | None, *,
                   persist_history: bool, simulated: Mapping[str, list[RowResult]] | None = None,
                   margin: float | None = None, max_alternatives: int | None = None,
                   page_boost: bool = True, fill: str = "size",
                   preview_history: Sequence[RowResult] = (), salt: str = "",
                   on_row: Callable[[RowResult], None] | None = None) -> tuple[list[RowResult | None], list[dict[str, Any]]]:
        today = _date_of(now)
        signals = self._signals()
        online = not provider.offline
        cross: dict[MediaKey, float] = {}
        elsewhere: set[str] = set()      # variants currently live in other groups
        elsewhere_recipes: set[str] = set()
        simulated = simulated or {}
        live = [r for r in self.store.latest_rows(self.config.profile, exclude_group=spec.name)
                if r.group not in simulated]
        live += [r for group, rows in simulated.items() if group != spec.name for r in rows]
        for row in live:
            elsewhere.add(_vid(row.recipe_id, row.params, row.media_type))
            elsewhere_recipes.add(f"{row.media_type.value}:{row.recipe_id}")
            for item in row.items:
                cross[item.key] = self.config.cross_group_penalty
        selected = {slot.key for slot in slots}
        siblings = [r for r in simulated.get(spec.name, ()) if r.row_key not in selected]
        used_keys = {item.key for r in siblings for item in r.items}
        # Large shelves claim only their first CORE titles outright; the rest of a shelf (its tail) is a soft claim
        # that a later shelf may take for its own core. _settle_tails() resolves those claims, so the page still
        # never shows a title twice and an early 50-title shelf cannot starve the shelves after it.
        tails: dict[MediaKey, float] = {}
        used_variants = {_vid(r.recipe_id, r.params, r.media_type) for r in siblings}
        used_facets = {facet for r in siblings for facet in get_recipe(r.recipe_id).facets(r.params, r.media_type)}
        used_facet_sets = {get_recipe(r.recipe_id).facets(r.params, r.media_type) for r in siblings}
        sibling_strategies = Counter(theme_strategy(r.recipe_id, r.params) for r in siblings)
        live_strategies = Counter(theme_strategy(r.recipe_id, r.params) for r in live)
        results: list[RowResult | None] = []
        diagnostics: list[dict[str, Any]] = []
        entity = (lambda need: provider.resolve_entity(need, cancel)) if online else provider.lookup_entity
        strategy = self._strategy_plan(spec, generation, signals, live, preview_history, today, siblings, salt)
        # P11.10: titles the whole page showed in the last two rotations (soft freshness in ranking)
        self._recent_titles = {}
        for row in [*preview_history, *self.store.latest_rows(self.config.profile)]:
            age = generation - row.generation
            if 1 <= age <= len(TITLE_MEMORY):   # shown on the page (kept shelves included: they were on screen)
                for item in row.items:
                    self._recent_titles[item.key] = max(self._recent_titles.get(item.key, 0.0), TITLE_MEMORY[age - 1])
        self._basis: dict[str, dict[str, Any]] = {}
        self._selection: dict[str, dict[str, Any]] = {}     # vid -> why a deterministic idea led an AI shelf
        self._held: dict[str, list[str]] = {}                # slot -> AI alternatives held back by composition (P12.6)
        self._held_for: dict[str, str] = {}                  # vid -> "concentration" | "repeat" (P12.7)
        intent = spec.intent or GroupIntent()
        spending = self.online_client.budget if online and self.online_client else None
        shared = spending and spending.shared and spending.limit is not None
        ceiling = spending.limit if shared else None
        weights = [max(10, s.size) + 10 for s in spec.slots if s in slots]
        for slot in spec.slots:
            if slot not in slots:
                continue  # rows outside this call still participate via their own stored results
            self._shortage = Counter()
            start_used = spending.used if spending else 0
            if shared:
                # One row at a time. All its identity workers have joined before the next limit changes.
                allowance = (ceiling - start_used) * weights[0] // sum(weights)
                weights.pop(0)
                spending.limit = start_used + allowance
                spending.verify_reserve = max(2, min(2 * slot.size + 3, allowance * 3 // 5))
            ctx = RecipeContext(slot.media_type, today, self.config.region, signals, entity)
            alternatives = self._alternatives(slot, spec.name, generation, signals, today, salt)
            planned = {_vid(t["recipe"], t["params"], slot.media_type): t
                       for t in self._planned(spec.name, generation, slot)}
            # A zero theme-repeat window still allows the user to ask for a
            # change of titles. Keep the extra row out of theme and fallback history.
            exposure_depth = max(self.config.history_depth, int(slot.variation is not None and slot.variation > .5))
            exposure = self.store.row_history(self.config.profile, spec.name, slot.key, generation, exposure_depth)
            if preview_history:
                rows = {r.generation: r for r in [*exposure, *preview_history]
                        if r.row_key == slot.key and r.group == spec.name and r.generation < generation}
                exposure = [rows[n] for n in sorted(rows, reverse=True)[:exposure_depth]]
            history = exposure[:self.config.history_depth]
            # Rows with variation or planner control avoid their last ``history_depth`` themes; fixed rows only
            # the previous one (unchanged behaviour for already-published rotations).
            theme_history = history if (slot.variation is not None or slot.mode in CONTROLLED
                                        or slot.mode == "auto") else history[:1]
            previous = {_vid(h.recipe_id, h.params, h.media_type) for h in theme_history}
            previous_titles = {h.title for h in theme_history}

            # Lexicographic preference (stable for ties): avoid an exact variant live in another
            # group, then theme (facet) overlap within the group, then repeating this row's
            # previous variant, then a recipe live elsewhere (not applied to composed themes,
            # which are as varied as their specs). Variants already used in this group are excluded.
            # Planned themes were already checked for variety by the planner: sharing a facet with a
            # sibling (the user's favourite genre in a new place or era) must not hand the row to a
            # deterministic recipe; only an exact duplicate of a sibling's facets demotes them (P4.4).
            preferred_facets = {f"genre:{genre}" for genre in signals.top_genres(slot.media_type)} if slot.prefer_affinity_themes else set()

            def tier(a) -> tuple:
                vid = _vid(a[0].id, a[1], slot.media_type)
                facets = a[0].facets(a[1], slot.media_type)
                overlap = int(facets in used_facet_sets) if vid in planned else len(facets & used_facets)
                preferred = 0
                if slot.prefer_affinity_themes:
                    params = a[1]
                    preferred = int(a[0].id in {"top_picks", "more_like"} or bool(params.get("person_id"))
                                    or bool(facets & preferred_facets)
                                    or signals.country_affinity.get(params.get("country"), 0) > 0)
                if slot.diverse_themes:
                    strategy = theme_strategy(a[0].id, a[1])
                    repeated = vid in previous or a[1].get("title") in previous_titles
                    return (vid in elsewhere, repeated, sibling_strategies[strategy],
                            live_strategies[strategy], overlap, -preferred, a[0].id == "genre_essentials")
                return (vid in elsewhere, overlap, vid in previous, -preferred,
                        a[0].id != "composed" and f"{slot.media_type.value}:{a[0].id}" in elsewhere_recipes)
            candidates_alt = [a for a in alternatives
                              if slot.fixed_theme or _vid(a[0].id, a[1], slot.media_type) not in used_variants]
            ranked_alt = sorted(enumerate(candidates_alt), key=lambda ia: (tier(ia[1]), ia[0]))
            ranked = [a for _, a in ranked_alt]
            ideas: dict[str, Any] = {}
            if slot.mode == "auto":
                page_rows = [*live, *siblings, *(r for r in results if r is not None)]
                ranked, ideas = self._auto_order(slot, strategy.get(slot.key), ranked, used_variants, page_rows, intent,
                                                 _pending_seeds(spec, page_rows))
            elif slot.mode in CONTROLLED and planned:
                ai = [a for a in ranked if _vid(a[0].id, a[1], slot.media_type) in planned]
                rest = [a for a in ranked if _vid(a[0].id, a[1], slot.media_type) not in planned]
                page_rows = [*live, *siblings, *(r for r in results if r is not None)]
                # P8b hybrid planning: the AI proposed these alternatives; the shared planner picks among them with
                # the homepage-wide variety rules (strategist.order_planned)
                order = order_planned([(a[0].id, a[1], slot.media_type) for a in ai],
                                      [(r.recipe_id, r.params, r.media_type, r.group == spec.name) for r in page_rows],
                                      [(h.recipe_id, h.params, h.media_type) for h in theme_history],
                                      mandated_keys(intent.scope, slot.constraints, slot.media_type))
                ai = [ai[i] for i in order]
                # P12.6: AI alternatives that would repeat a concept, person or seed already on the homepage, or
                # concentrate it on one language or the anime format, wait behind the Standard alternatives
                held: list | None = None
                if _curation.on("composition"):
                    ai, held = self._compose(slot, spec, intent, ai, planned, page_rows)
                lead: list = []
                if slot.mode == "dynamic" and strategy.get(slot.key) is not None:
                    rest, ideas = self._auto_order(slot, strategy[slot.key], rest, used_variants, page_rows, intent,
                                                   _pending_seeds(spec, page_rows))
                    if not spec.instruction and not slot.instruction:
                        # P8 final: when every AI alternative would repeat the page, a strong on-taste idea of the
                        # shared planner may lead instead (never for a shelf or group with a written instruction:
                        # a deterministic idea cannot honour it). The AI alternatives still follow it.
                        seeds = (sum(family_of(r.recipe_id, r.params) == "seed" for r in page_rows)
                                 + _pending_seeds(spec, page_rows))
                        pool = [(a, ideas[vid]) for a in rest
                                if (vid := _vid(a[0].id, a[1], slot.media_type)) in ideas and not a[1].get("relax")
                                and not (ideas[vid].family in ("seed", "curated") and seeds >= intent.seed_limit)]
                        pick, record = diversity_alternative(
                            [(a[0].id, a[1], slot.media_type) for a in ai], [idea for _, idea in pool],
                            slot.media_type,
                            [(r.recipe_id, r.params, r.media_type, r.group == spec.name) for r in page_rows],
                            [(h.recipe_id, h.params, h.media_type) for h in theme_history],
                            mandated_keys(intent.scope, slot.constraints, slot.media_type),
                            liked_keys(self._taste(signals), slot.media_type))
                        if pick is not None:
                            lead = [pool[pick][0]]
                            self._selection[_vid(lead[0][0].id, lead[0][1], slot.media_type)] = record
                            rest = [a for a in rest if a is not lead[0]]
                if held is not None and _curation.on("composition"):
                    # P12.7: Standard fallbacks on an AI shelf follow the same homepage rules (concept, person, seed,
                    # concentration): a repeating fallback waits behind the others
                    rest, clear = self._compose_fallbacks(slot, spec, intent, rest, page_rows)
                    if not clear:
                        # holding an AI theme for concentration only helps when a Standard idea avoids it (P12.6: an
                        # anime-only viewer's AI anime themes gave way to Standard anime themes, no broader page)
                        concentration = [a for a in held if self._held_for.get(_vid(a[0].id, a[1], slot.media_type))
                                         == "concentration"]
                        ai = [*ai, *concentration]
                        held = [a for a in held if a not in concentration]
                ranked = [*lead, *ai, *rest, *(held or [])]
            elif slot.mode == "dynamic" and strategy.get(slot.key) is not None:
                ai = [a for a in ranked if _vid(a[0].id, a[1], slot.media_type) in planned]
                rest = [a for a in ranked if _vid(a[0].id, a[1], slot.media_type) not in planned]
                page_rows = [*live, *siblings, *(r for r in results if r is not None)]
                fallback, ideas = self._auto_order(slot, strategy[slot.key], rest, used_variants, page_rows, intent,
                                                   _pending_seeds(spec, page_rows))
                ranked = [*ai, *fallback]
            limit = max_alternatives or self.config.max_alternatives
            if slot.diverse_themes and slot.filters and limit >= 4:
                # Reserve room for scope-wide variations when intersections are too sparse.
                cutoff = limit - min(limit // 2, 4)
                chosen = ranked[:cutoff]
                recovery = [a for a in ranked if _scoped_recovery(a, slot.filters) and a not in chosen]
                ranked = [*chosen, *recovery, *(a for a in ranked[cutoff:] if a not in recovery)]
            recovery_history = history
            if (live and intent.kind == "for_you" and intent.prefer_watched_seed and slot.mode == "auto"
                    and not slot.theme_pool and slot.duplicates == "avoid"):
                ranked, recovery_history = _defer_peer_themes(ranked[:limit], history, live, slot.media_type)
            if (_curation.on("editorial") and slot.mode == "auto" and not slot.theme_pool and not slot.fixed_theme
                    and not intent.scope and intent.kind in ("for_you", "discover")):
                from .concept_evidence import defer_repeats
                if review_policy.variant() != "legacy" and not slot.instruction and not spec.instruction:
                    from .page_review import supported
                    ranked = [(r, p) for r, p in ranked if r.id != "concept" or supported(p)]
                ranked = defer_repeats(ranked[:limit], slot.media_type, history,
                                       [r for r in preview_history if r.profile == self.config.profile], page_rows)
            def finish(row, index, recipe, params):
                    status = RowStatus.FRESH if index == 0 else RowStatus.FALLBACK
                    extra = {"attempts": attempts, "slot_fingerprint": slot.fingerprint()}
                    if slot.mode == "auto":
                        vid = _vid(recipe.id, params, slot.media_type)
                        idea = ideas.get(vid)
                        extra["theme"] = {"mode": "auto", "intent": intent.kind,
                                          "source": "strategist" if idea else "fallback",
                                          "family": idea.family if idea else family_of(recipe.id, params),
                                          "reason": idea.reason if idea else "configured fallback recipe",
                                          "relaxed": bool(params.get("relax")),
                                          "basis": self._basis.get(vid) if idea else
                                          {"kind": "fallback", "recipe": recipe.id, "role": "fallback"},
                                          "tried": index}
                    else:   # configured shelves explain themselves too ("basis"), without a planner "theme" record
                        extra["basis"] = explain(Idea(family_of(recipe.id, params), recipe.id, params, 0.0, 0.0,
                                                      "configured"), self._taste(signals), slot.media_type) | {
                            "role": "configured", "configured": True}
                    if slot.mode not in ("fixed", "auto"):
                        extra["theme"] = self._theme_provenance(spec.name, generation, slot, recipe, params, planned)
                        vid = _vid(recipe.id, params, slot.media_type)
                        idea = ideas.get(vid)
                        if idea is not None and extra["theme"].get("source") == "fallback":
                            # still a deterministic fallback (AI did not provide this theme); say which strategy
                            extra["theme"].update(fallback="strategist", family=idea.family, reason=idea.reason,
                                                  basis=self._basis.get(vid), tried=index)
                    if slot.mode in CONTROLLED:
                        extra["theme"].update(self._selection_record(slot, recipe, params, planned, index, spec.name,
                                                                     generation))
                    if slot.instruction and (slot.instruction, slot.media_type) in getattr(
                            self, "_instruction_status", {}):
                        # P12.3: whether the shelf follows its written instruction, and what is not enforced
                        record = dict(self._instruction_status[(slot.instruction, slot.media_type)])
                        record["followed"] = (extra.get("theme") or {}).get("source") == "instruction"
                        extra["instruction"] = record
                    theme = extra.get("theme") or {}
                    if theme.get("basis"):
                        extra["basis"] = theme["basis"]
                    elif theme and theme.get("source") not in (None, "fallback", "pinned"):
                        extra["basis"] = {"kind": "ai", "strategy": "ai", "model": theme.get("model"),
                                          "rationale": theme.get("rationale"), "role": "planned"}
                    row = _with(row, status=status, provenance={**row.provenance, **extra})
                    return row

            attempts: list[dict[str, Any]] = []
            row = None
            held, retries, short = None, 0, None
            recent_titles = {r.title.casefold() for r in history}
            shown_titles = {r.title.casefold() for r in [*live, *siblings, *(x for x in results if x is not None)]}
            # rc.2: a theme the group showed on ANY shelf at the previous rotation is held like a duplicate, so an
            # hourly rotation does not move "Coming-of-Age Stories" from one shelf to the next (used only when no
            # other idea fills the shelf)
            shown_titles |= {r.title.casefold() for r in preview_history
                             if r.group == spec.name and r.generation == generation - 1 and r.row_key != slot.key}
            thin_ai = False
            compare = (not online and review_policy.variant() in {"standard", "editor", "combined", "context", "consensus"} and
                       slot.mode == "auto" and not (slot.theme_pool or slot.instruction or slot.fixed_theme
                       or spec.instruction or intent.scope or intent.interests)
                       and intent.kind in {"for_you", "discover"} and slot.duplicates == "avoid")
            finalist = None
            for index, (recipe, params) in enumerate(ranked[:limit]):
                if finalist is not None and (index >= 4 or recipe.id == "more_like"):
                    break
                if thin_ai and _vid(recipe.id, params, slot.media_type) not in planned:
                    break       # P12.6: a held AI theme is not replaced by a Standard idea merely because it is fuller
                try:
                    row, reason = self._build_row(slot, spec.name, generation, now, today, recipe, params, ctx,
                                                  provider, identities, cancel, used_keys, cross, exposure, signals,
                                                  margin or self.config.identity_margin, page_boost, fill, salt,
                                                  tails=tails)
                except BudgetExhausted:
                    if not shared:
                        raise
                    self._shortage["budget"] += 1
                    break
                if (not online and self.page_selection and slot.key in self.automatic_seeds
                        and intent.kind == "for_you" and not intent.scope and not intent.interests
                        and recipe.id == "more_like" and row and reason == "ok"
                        and row.items and slot.size >= 5
                        and (len(row.items) < slot.size or any(
                            r.recipe_id == recipe.id and r.params.get("seed") == params.get("seed")
                            and r.group == spec.name and r.generation == generation - 1 for r in history))
                        and slot.mode == "auto" and slot.duplicates == "avoid"
                        and not (slot.theme_pool or slot.fixed_theme or slot.filters or slot.constraints
                                 or slot.instruction or spec.instruction or slot.source_params)):
                    from .direct_shelves import complete_watch
                    def build_watch(other):
                        return self._build_row(slot, spec.name, generation, now, today, recipe, other, ctx,
                                               provider, identities, cancel, used_keys, cross, exposure, signals,
                                               margin or self.config.identity_margin, page_boost, fill, salt,
                                               tails=tails)
                    reserved = [*live, *siblings, *history, *(r for r in results if r is not None)]
                    if alternate := complete_watch(row, slot, signals, reserved, recipe, today, build_watch,
                                                    min(6, limit - index - 1)):
                        attempts.append({"variant": variant_key(recipe.id, params), "result": "short automatic seed"})
                        row, params = alternate
                if row is not None and (slot.diverse_themes or slot.mode == "auto") and _generic_theme(row.title):
                    row, reason = None, "generic theme"
                attempts.append({"variant": variant_key(recipe.id, params), "result": reason})
                if (row is not None and reason.startswith("insufficient")
                        and (index + 1 < len(ranked[:limit]) or held is not None or short is not None)):
                    # Best effort: a theme below the preferred minimum is kept aside while the remaining ideas are
                    # tried; the fullest one is used only when no idea reaches the minimum (never an empty shelf).
                    attempts[-1]["result"] = reason + " (held)"
                    if short is None or len(row.items) > len(short[0].items):
                        short = (row, index, recipe, params)
                    row = None
                    continue
                if row is not None and slot.mode == "dynamic" and _curation.on("composition") \
                        and _vid(recipe.id, params, slot.media_type) in planned \
                        and index + 1 < len(ranked[:limit]) and retries < PREMIUM_RETRIES \
                        and _vid(ranked[index + 1][0].id, ranked[index + 1][1], slot.media_type) in planned \
                        and len(row.items) < max(min_items_of(slot), slot.size // 2):
                    # P12.6: an AI theme under half its target is held while the next AI alternative (often its own
                    # refinement) is tried; the fullest AI row wins, and Standard ideas never win on fullness alone
                    attempts[-1]["result"] = f"thin AI theme:{len(row.items)}<{slot.size} (held)"
                    if held is None or len(row.items) > len(held[0].items):
                        held = (row, index, recipe, params, False)
                    thin_ai = True
                    retries += 1
                    row = None
                    continue
                if row is not None and slot.mode == "auto" and index + 1 < len(ranked[:limit]) \
                        and retries < PREMIUM_RETRIES:
                    # P7.12 premium fill: a thin shelf (fewer than its size) or a name already on the homepage is
                    # held while up to PREMIUM_RETRIES further ideas are tried; a full, distinct row wins, else the
                    # held one is used (a group is never less complete than before)
                    duplicate = (row.title.casefold() in shown_titles or
                                 bool(intent.scope and history and row.title.casefold() == history[0].title.casefold()))
                    # personal shelves (Because You Watched, your creators) are worth more than a fuller generic one
                    # judged against the editorial reference (P7.12 was tuned at 8-10 titles), not a 50-title target:
                    # only broad recipes can fill large shelves, and fullness must not outrank a better theme
                    thin = (0 < min(len(row.items), slot.size) < min(slot.size, PREMIUM_FULL)
                            and recipe.id not in PERSONAL_RECIPES)
                    if duplicate or thin:
                        attempts[-1]["result"] = ("duplicate title (held)" if duplicate else
                                                  f"thin:{len(row.items)}<{slot.size} (held)")
                        if held is None or (held[4] and not duplicate) or (
                                held[4] == duplicate and len(row.items) > len(held[0].items)):
                            held = (row, index, recipe, params, duplicate)
                        retries += 1
                        row = None
                        continue
                if row is not None and held is not None and not held[4] and row.title.casefold() in recent_titles:
                    # a fuller row is no better if it repeats this shelf's recent theme: rotation stays fresh
                    attempts[-1]["result"] = "recent theme (kept the fresh one)"
                    row = None
                    continue
                if row is not None:
                    if compare and recipe.id != "more_like" and index < 4:
                        from .page_review import recent_rows, recycled, utility
                        recent = recent_rows([*preview_history, *history])
                        if review_policy.variant() in {"standard", "context", "consensus"}:
                            value = 0 if recycled(row, recent) else 1
                        else:
                            value = utility(row, slot.size, intent.kind, recent,
                                            [*live, *siblings, *(r for r in results if r)], _hybrid.current())
                        if finalist is not None:
                            if (len(row.items[:slot.size]) < len(finalist[0].items[:slot.size])
                                    or value <= finalist[4] + .07):
                                row, index, recipe, params = finalist[:4]
                        elif value < .34 and index + 1 < len(ranked[:limit]):
                            finalist = (row, index, recipe, params, value)
                            row = None
                            continue
                    row = finish(row, index, recipe, params)
                    break
            if finalist is not None and row is None:
                row = finish(*finalist[:4])
            if row is None and held is not None:
                row = finish(*held[:4])
            if row is None and short is not None:
                row = finish(*short)
            reusable = (slot.variation is None and slot.filters is None and not slot.source_params) or slot.mode == "auto"
            if not online and reusable and (row is None or _degraded(row, slot)):
                # A shelf below its preferred minimum, or cut short by missing metadata (an uncached page, a failed
                # request), keeps its last verified titles when those are fuller: a temporary provider problem never
                # degrades a good shelf, and a thin fallback never replaces a fuller verified one.
                reserved = used_keys | cross.keys() if slot.duplicates == "strict" else used_keys
                kept = self._last_good(slot, spec.name, generation, now, recovery_history, reserved, signals, attempts,
                                       same_config=slot.mode == "auto")
                if kept is not None and kept.title.casefold() in {r.title.casefold() for r in live} and                         _outcome(row, slot, self.retrieval) not in ("invalid", "outage"):
                    kept = None      # P11.9: a valid new shelf beats keeping a theme another group shows now
                reason = _retention_reason(row, kept, slot, self.retrieval)
                if reason is not None:
                    outcome = _outcome(row, slot, self.retrieval)
                    replacement = None
                    if (outcome == "partial" and row.recipe_id == "more_like" and slot.freshness
                            and slot.key in self.automatic_seeds and self.page_selection
                            and intent.kind == "for_you" and not (intent.scope or intent.interests)
                            and slot.duplicates == "avoid" and not (slot.filters or slot.constraints or
                                slot.theme_pool or slot.fixed_theme or slot.instruction or spec.instruction
                                or slot.source_params)):
                        # Before restoring an entire earlier watch shelf, give
                        # already ranked Standard themes one offline chance.
                        from .direct_shelves import theme_before_repeat
                        def build_theme(recipe, params):
                            return self._build_row(slot, spec.name, generation, now, today, recipe, params, ctx,
                                                   provider, identities, cancel, used_keys, cross, exposure, signals,
                                                   margin or self.config.identity_margin, page_boost, fill, salt,
                                                   tails=tails)
                        reserved = [*live, *siblings, *history, *(r for r in results if r is not None)]
                        replacement = theme_before_repeat(row, slot, signals, reserved, ranked[:limit], build_theme)
                    if replacement:
                        other, pos, choice, details = replacement
                        attempts.append({"variant": variant_key(choice.id, details), "result": "ok"})
                        row = finish(other, pos, choice, details)
                    else:
                        row = _retained(kept, row, reason, outcome)
            if row is not None:
                sibling_strategies[theme_strategy(row.recipe_id, row.params)] += 1
                core = min(slot.size, CORE) if slot.size > CORE else slot.size
                used_keys.update(item.key for item in row.items[:core])
                for item in row.items[core:]:
                    tails.setdefault(item.key, TAIL_PENALTY)
                used_variants.add(_vid(row.recipe_id, row.params, slot.media_type))
                used_facets |= get_recipe(row.recipe_id).facets(row.params, slot.media_type) \
                    if row.status is not RowStatus.LAST_GOOD else frozenset()
                if row.status is not RowStatus.LAST_GOOD:
                    used_facet_sets.add(get_recipe(row.recipe_id).facets(row.params, slot.media_type))
                if online and on_row is not None:
                    on_row(_with(row, items=row.items[:slot.size]) if len(row.items) > slot.size else row)
            results.append(row)
            diagnostics.append({"row": slot.key, "status": row.status.value if row else "insufficient",
                                "title": row.title if row else None, "items": min(len(row.items), slot.size) if row else 0,
                                "attempts": len(attempts), "requests": (spending.used-start_used if spending else 0),
                                "shortage": dict(self._shortage),
                                "reasons": dict(Counter(a["result"].partition(":")[0] for a in attempts))})
        by_key = {slot.key: slot for slot in slots}
        results = _settle_tails(results, [by_key.get(r.row_key) if r is not None else None for r in results])
        return results, diagnostics

    # ---- strategist (P7.1)

    def _strategy_plan(self, spec: GroupSpec, generation: int, signals: PreferenceSignals, live: Sequence[RowResult],
                       preview_history: Sequence[RowResult], today: date,
                       siblings: Sequence[RowResult] = (), salt: str = "") -> dict[str, Any]:
        """Ideas for every auto shelf of the group, planned together (pure, no network).

        ``siblings``: rows of this group generation already produced elsewhere (a dashboard batch run in
        another engine); they count toward the page exactly like configured shelves."""
        # auto shelves, and dynamic AI shelves (their deterministic fallback is the same planner: P7.2)
        # P12.3: a Standard shelf with a written instruction is "dynamic". Read on the host, its theme counts toward the
        # page like a configured shelf; an instruction that cannot be read without AI is planned like an automatic shelf
        instructed = {s.key: self._instructed(s) for s in spec.slots
                      if s.mode == "dynamic" and s.instruction and self.config.ai is None}
        autos = [s for s in spec.slots if s.mode == "auto" or (s.mode == "dynamic" and self.config.ai is not None)
                 or (s.key in instructed and not instructed[s.key])]
        if not autos:
            return {}
        theme_context = None
        if hasattr(self.signal_source, "theme_context"):   # tracker people affinities (P3.x)
            try:
                theme_context = self.signal_source.theme_context(self.config.profile)
            except Exception:  # a broken tracker must never block discovery
                theme_context = None
        taste = self._taste(signals)
        levels = [s.discovery for s in autos if s.discovery is not None]
        level = spec.discovery if spec.discovery is not None else (sum(levels) / len(levels) if levels else None)
        if taste.signals.discovery is None and level is not None:
            # P11.7: the Familiar/Balanced/Exploratory setting also shapes which ideas are proposed
            taste = replace(taste, signals=replace(taste.signals, discovery=float(level)))
        history: dict[str, list[RowResult]] = {}
        group_rows: list[RowResult] = []
        for slot in autos:
            rows = self.store.row_history(self.config.profile, spec.name, slot.key, generation, self.config.history_depth)
            if preview_history:
                merged = {r.generation: r for r in [*rows, *preview_history]
                          if r.row_key == slot.key and r.group == spec.name and r.generation < generation}
                rows = [merged[n] for n in sorted(merged, reverse=True)[:self.config.history_depth]]
            history[slot.key] = rows
            group_rows += rows
        explicit = []
        for slot in spec.slots:     # configured shelves count toward the page; they are never replaced
            if instructed.get(slot.key):
                theme = instructed[slot.key][0]
                explicit.append((theme["recipe"], dict(theme["params"]), slot.media_type))
                continue
            if slot in autos or not slot.recipes:
                continue
            first = slot.recipes[0]
            if all(c.recipe_id == first.recipe_id for c in slot.recipes):
                explicit.append((first.recipe_id, dict(first.params) if first.params is not None and
                                 len(slot.recipes) == 1 else None, slot.media_type))
        planned_keys = {s.key for s in autos}       # siblings this call plans anyway are not counted twice
        explicit += [(r.recipe_id, dict(r.params), r.media_type) for r in siblings if r.row_key not in planned_keys]
        peer_generations = {(row.group, row.row_key): row.generation for row in live}
        for name, other in self.config.groups.items():
            if name == spec.name:
                continue
            latest = self.store.latest_generation(self.config.profile, name)
            for slot in other.slots if latest is not None else ():
                peer_generations.setdefault((name, slot.key), latest)
        peer_archives: dict[tuple[str, str], dict[int, RowResult]] = {}
        for row in preview_history:
            if row.group != spec.name and row.profile == self.config.profile:
                peer_archives.setdefault((row.group, row.row_key), {})[row.generation] = row
        recent_elsewhere: list[RowResult] = []
        for group, shelf in dict.fromkeys((*peer_generations, *peer_archives)):
            archive = peer_archives.get((group, shelf), {})
            before = peer_generations.get((group, shelf))
            if before is None:
                before = max(archive) + 1
            stored = self.store.row_history(self.config.profile, group, shelf, before, 2)
            history_by_generation = {row.generation: row for row in stored}
            history_by_generation.update({generation: row for generation, row in archive.items() if generation < before})
            recent_elsewhere += [history_by_generation[generation]
                                 for generation in sorted(history_by_generation, reverse=True)[:2]]
        # feasibility memory: ideas this group recently tried that came back with too few titles
        infeasible = frozenset(a["variant"] for r in group_rows for a in r.provenance.get("attempts", ())
                               if str(a.get("result", "")).startswith(("insufficient", "unavailable", "no_pools")))
        shelves = [ShelfRequest(s.key, s.media_type, s.discovery,
                                pool=tuple((c.recipe_id, None if c.params is None else dict(c.params)) for c in s.recipes)
                                if s.theme_pool else None, mix=None if s.mix.default else s.mix) for s in autos]
        return plan_group(spec.intent or GroupIntent(), shelves,
                          taste, seed=f"{self.config.seed}|{self.config.profile}" + (f"|{salt}" if salt else ""),
                          group=spec.name,
                          generation=generation, today=today, explicit=explicit, history=history,
                          choice_models=self.choice_models,
                          elsewhere=live, group_history=[*group_rows, *recent_elsewhere], infeasible=infeasible,
                          long_history=[r for r in preview_history if generation - LONG_WINDOW <= r.generation < generation])

    def _taste(self, signals: PreferenceSignals) -> Taste:
        """Signals plus tracker people affinities (``theme_context``), once per run."""
        cached = getattr(self, "_taste_cache", None)
        if cached is not None and cached[0] is signals:
            return cached[1]
        theme_context = None
        if hasattr(self.signal_source, "theme_context"):   # tracker people affinities (P3.x)
            try:
                theme_context = self.signal_source.theme_context(self.config.profile)
            except Exception:  # a broken tracker must never block discovery
                theme_context = None
        taste = Taste.build(signals, theme_context, self.config.language.split("-")[0])
        self._taste_cache = (signals, taste)
        return taste

    def _auto_order(self, slot: SlotSpec, plan, fallback: list, used_variants: set[str], page: Sequence[RowResult],
                    intent: GroupIntent, pending_seeds: int = 0) -> tuple[list, dict[str, Any]]:
        """The strategist's ideas in planned order (with relaxed vote floors), then the shelf's own recipes.

        Re-checked against what the page produced so far: a shelf whose primary idea failed may not take a
        second Because-You-Watched slot, or a variant a sibling already shows."""
        # configured Because-You-Watched shelves count from the start, even before they are produced
        seeds = sum(1 for r in page if family_of(r.recipe_id, r.params) == "seed") + pending_seeds
        seed_limit_reached = seeds >= intent.seed_limit
        reserve_watched = intent.kind == "for_you" and intent.prefer_watched_seed and not slot.theme_pool and seed_limit_reached
        # P7.12: the plan assumed its siblings' primary ideas. When one came back thin and an alternative was used,
        # an idea that now repeats a rating-led shelf ("Highly Rated ...") or exactly the subject of a shelf on the
        # homepage is tried after this shelf's other planned ideas (still before its fallback recipes).
        rating_shown = any(strategy_angle(r.recipe_id, r.params) == "rating" for r in page)
        subjects_shown = [(subject(r.recipe_id, r.params), identity_subject(r.recipe_id, r.params)) for r in page]

        def repeats(recipe_id: str, params: Mapping[str, Any], family: str | None = None) -> bool:
            about = (subject(recipe_id, params), identity_subject(recipe_id, params))
            return (rating_shown and strategy_angle(recipe_id, params, family) == "rating") or \
                any(same_subject(about, shown) for shown in subjects_shown)
        ideas, first, later, repeated = {}, [], [], []
        roles = plan.roles if plan and plan.roles else ("primary",) * len(plan.ideas if plan else ())
        bases = plan.bases if plan and plan.bases else ({},) * len(plan.ideas if plan else ())
        for idea, role, basis in zip(plan.ideas if plan else (), roles, bases):
            recipe = get_recipe(idea.recipe)
            params = dict(idea.params)
            vid = _vid(recipe.id, params, slot.media_type)
            if vid in used_variants or not informative(recipe.id, params, params.get("title")):
                continue
            if reserve_watched and idea.family == "seed":
                continue
            ideas[vid] = idea
            self._basis[vid] = {**basis, "role": role}
            target = later if idea.family in ("seed", "curated") and seed_limit_reached else \
                repeated if repeats(recipe.id, params, idea.family) else first
            target.append((recipe, params))
            if role in ("primary", "safety", "stale"):    # bounded attempts: relax only where it pays off
                target.extend((recipe, q) for q in relaxations(recipe, params))
        rest = [a for a in fallback if _vid(a[0].id, a[1], slot.media_type) not in ideas
                and informative(a[0].id, a[1], a[1].get("title"))
                and not (reserve_watched and a[0].id == "more_like" and a[1].get("reason") in {"watched", "rated", "favorite"})]
        # fallback recipes keep their order: _defer_peer_themes (Agent 1's starter recovery) orders them
        return [*first, *repeated, *rest, *later], ideas

    def _selection_record(self, slot: SlotSpec, recipe: CatalogRecipe, params: Mapping[str, Any],
                          planned: Mapping[str, Mapping[str, Any]], index: int, group: str,
                          generation: int) -> dict[str, Any]:
        """Who chose this AI-controlled shelf's theme, and why (P8 final). Never attributes a deterministic idea to AI:

        ``ai``                       an AI theme, its title kept
        ``ai-repaired``              an AI theme whose title validation repaired or replaced
        ``deterministic-diversity``  the shared planner's idea, because every AI alternative repeated the page
        ``deterministic-fallback``   no AI theme was available (provider, budget or validation) or none filled"""
        vid = _vid(recipe.id, params, slot.media_type)
        theme = planned.get(vid)
        if theme is not None and theme.get("refined_from"):
            return {"selection": "ai-refined",
                    "selection_reason": f"refined from “{theme['refined_from']}”: "
                                        + next((str(n).split(": ", 1)[1] for n in theme.get("notes", ())
                                                if str(n).startswith("refined:")), "restrictions removed")}
        if theme is not None and theme.get("source") == "instruction":
            return {"selection": "instruction"} | ({"selection_reason": f"{index} earlier attempt(s) did not fill"}
                                                   if index > 0 else {})
        if theme is not None:
            notes = [str(n) for n in theme.get("notes", ())]
            repaired = [n for n in notes if n.startswith(("ai title repaired", "ai title rejected"))]
            out: dict[str, Any] = {"selection": "ai-repaired" if repaired else "ai"}
            if repaired:
                out["selection_reason"] = "; ".join(repaired)
            elif index > 0:
                out["selection_reason"] = f"{index} earlier attempt(s) did not fill"
            return out
        if vid in self._selection:
            record = self._selection[vid]
            return {"selection": "deterministic-diversity",
                    "selection_reason": "every AI alternative repeated the page (" +
                                        ", ".join(record.get("ai_repeats", ())) + ")",
                    "ai_cost": record.get("ai_cost"), "deterministic_cost": record.get("deterministic_cost")}
        held = getattr(self, "_held", {}).get(slot.key)
        if held:
            return {"selection": "deterministic-diversity",
                    "selection_reason": "AI alternatives held back by homepage composition: " + "; ".join(held[:3])}
        if planned:
            reason = f"the AI themes did not fill ({index} tried before this)"
        else:
            plan = (self.planner.stored(group, generation) if self.planner is not None else None) or {}
            reason = ("the AI plan returned no valid theme for this shelf" if plan.get("source") == "ai" else
                      "no AI plan (provider, budget or validation failure)")
        return {"selection": "deterministic-fallback", "selection_reason": reason}

    def _compose(self, slot: SlotSpec, spec: GroupSpec, intent: GroupIntent, ai: list, planned, page_rows):
        """Split AI alternatives into (usable, held back) by the homepage-wide composition rules (ai/composition)."""
        from .ai.composition import embedder, page_conflict
        mandated = mandated_keys(intent.scope, slot.constraints, slot.media_type)
        scope_places = {k for k in mandated if k.startswith(("lang:", "country:"))}
        scope_anime = "anime" in mandated or bool((intent.scope or {}).get("anime"))
        # a place or format the owner names in the group's or shelf's instruction is requested, not concentration
        from .ai.composition import requested_scope
        named_places, named_anime = requested_scope(spec.instruction, slot.instruction)
        scope_places |= named_places
        scope_anime = scope_anime or named_anime
        if not hasattr(self, "_embed") or getattr(self, "_embed_session", None) is not _hybrid.current():
            self._embed_session = _hybrid.current()
            self._embed = embedder(self._embed_session)
        page = [(r.recipe_id, r.params, r.media_type, r.group, r.title) for r in page_rows]
        usable, held = [], []
        for a in ai:
            theme = planned.get(_vid(a[0].id, a[1], slot.media_type)) or {}
            if theme.get("source") == "instruction" or slot.instruction:
                usable.append(a)            # an owner-written instruction is an explicit request
                continue
            reason = page_conflict(a[0].id, a[1], slot.media_type, a[1].get("title") or theme.get("title"), page,
                                   spec.name, scope_places=scope_places, scope_anime=scope_anime,
                                   narrow=bool(spec.instruction or scope_places or scope_anime), embed=self._embed)
            if reason:
                held.append(a)
                self._held_for[_vid(a[0].id, a[1], slot.media_type)] = (
                    "concentration" if reason.startswith(("lang:", "country:", "anime")) else "repeat")
                note = f"{a[1].get('title') or a[0].id}: {reason}"
                notes = self.__dict__.setdefault("_held", {}).setdefault(slot.key, [])
                if note not in notes:
                    notes.append(note)
            else:
                usable.append(a)
        return usable, held

    def _compose_fallbacks(self, slot: SlotSpec, spec: GroupSpec, intent: GroupIntent, rest: list, page_rows):
        """Standard fallbacks of an AI shelf, repeating ones last (same rules as AI alternatives; nothing removed)."""
        from .ai.composition import page_conflict
        mandated = mandated_keys(intent.scope, slot.constraints, slot.media_type)
        scope_places = {k for k in mandated if k.startswith(("lang:", "country:"))}
        scope_anime = "anime" in mandated or bool((intent.scope or {}).get("anime"))
        from .ai.composition import requested_scope
        named_places, named_anime = requested_scope(spec.instruction, slot.instruction)
        page = [(r.recipe_id, r.params, r.media_type, r.group, r.title) for r in page_rows]
        clear, repeating = [], []
        for a in rest:
            reason = page_conflict(a[0].id, a[1], slot.media_type, a[1].get("title"), page, spec.name,
                                   scope_places=scope_places | named_places, scope_anime=scope_anime or named_anime,
                                   narrow=bool(spec.instruction or scope_places or scope_anime), embed=None)
            (repeating if reason else clear).append(a)
        return clear + repeating, clear

    def _theme_provenance(self, group: str, generation: int, slot: SlotSpec, recipe: CatalogRecipe,
                          params: Mapping[str, Any], planned: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
        theme = planned.get(_vid(recipe.id, params, slot.media_type))
        if theme is None:
            return {"mode": slot.mode, "source": "pinned" if slot.mode == "pinned" else "fallback"}
        if theme.get("source") == "instruction":      # P12.1: read on the host, never attributed to AI
            return {"mode": slot.mode, "source": "instruction", "title_source": "owner",
                    "rationale": theme.get("rationale"), "notes": theme.get("notes", [])}
        plan = self.planner.stored(group, generation) or {}
        external_title = self.planner.public_title(plan, theme)
        return {"mode": slot.mode, "source": plan.get("source", "ai"), "model": plan.get("model"),
                "digest": plan.get("digest"), "title_source": theme.get("title_source"),
                **({"external_title": external_title} if external_title else {}),
                "rationale": theme.get("rationale"), "notes": theme.get("notes", [])}

    def _build_row(self, slot: SlotSpec, group: str, generation: int, now: float, today: date,
                   recipe: CatalogRecipe, params: dict[str, Any], ctx: RecipeContext, provider: TMDBProvider,
                   identities: IdentityResolver, cancel: CancelToken | None, used_keys: set[MediaKey],
                   cross: Mapping[MediaKey, float], history: Sequence[RowResult],
                   signals: PreferenceSignals, margin: float, page_boost: bool = True,
                   fill: str = "size", salt: str = "",
                   tails: Mapping[MediaKey, float] | None = None) -> tuple[RowResult | None, str]:
        online = not provider.offline
        mix = slot.mix
        if not mix.include_anime and _media.anime_theme(recipe.id, params):
            return None, "anime_excluded"      # P13: anime themes are never built for a shelf that excludes anime
        try:
            plan = recipe.build(params, ctx)
        except (CacheMiss, ProviderError) as error:
            if isinstance(error, (AuthError, BudgetExhausted, CircuitOpen, Cancelled)):
                raise
            return None, f"entity:{type(error).__name__}"
        except CompileError:     # a variant whose filters cannot be queried is unavailable, never fatal
            return None, "unsatisfiable"
        if plan is None:
            return None, "unavailable"
        if (recipe.id == "more_like" and len(plan.exclude) == 1 and not slot.fixed_theme
                and slot.mode != "pinned" and review_policy.variant() != "legacy"):
            origin = next(iter(plan.exclude))
            signals = with_genres(signals, self.offline_provider.client, [(origin, params.get("year"))])
        session = _hybrid.current()
        if session is not None:      # P11 hybrid: semantic sources by shelf purpose (no-op for other recipes)
            plan = session.augment(recipe.id, params, plan, slot.media_type, signals, slot.size)
        min_items = slot.min_items or plan.min_items
        seed = hashlib.sha256((f"{self.config.seed}|{self.config.profile}|{group}|{generation}|{slot.key}"
                               + (f"|{salt}" if salt else "")).encode()).hexdigest()[:16]
        watched = self.config.exclude_watched if slot.exclude_watched is None else slot.exclude_watched
        hard = plan.filters & Filters(exclude=plan.exclude | signals.hard_exclusions(watched))
        if slot.filters is not None:
            if slot.filters.date_min or slot.filters.date_max:
                hard = hard.resolved(today) & slot.filters.resolved(today)
            else:
                hard &= slot.filters
        if slot.mode in CONTROLLED or slot.mode == "auto":   # avoid lists are hard on planned rows and fallbacks
            hard = hard & Filters(genres_none=signals.avoided_genres(slot.media_type),
                                  languages_none=signals.avoid_languages)
            if not hard.satisfiable(today):
                return None, "avoided"
        if not hard.satisfiable(today):
            return None, "constraints"
        exhaustive: set[tuple[Any, Any]] = set()
        if slot.filters is not None or slot.source_params:
            scoped = slot.filters
            requires_discover = bool(slot.source_params or (scoped and
                                     (scoped.keywords or scoped.keywords_none or scoped.companies or scoped.people)))
            sources = []
            for query in plan.sources:
                if query.kind != "discover":
                    if not requires_discover:
                        sources.append(query)
                    continue
                original = dict(query.params)
                release_types = tuple(map(int, original["with_release_type"].split("|"))) if original.get("with_release_type") else ()
                try:
                    narrowed = dict(compile_discover(slot.media_type, hard, release_types=release_types,
                                                    region=original.get("region")))
                except CompileError:
                    continue
                narrowed.pop("sort_by", None)
                if release_types:
                    # Regional release dates and primary premiere dates are different fields.
                    # Keep the provider's regional window while verifying the primary date locally.
                    narrowed.pop("release_date.gte", None)
                    narrowed.pop("release_date.lte", None)
                sources.append(replace(query, params=tuple(sorted((original | narrowed | dict(slot.source_params)).items()))))
                exhaustive.add((sources[-1].kind, sources[-1].params))   # this query asks for exactly the shelf's scope
                if not requires_discover and sources[-1] != query:
                    sources.append(query)  # Cached broader results still pass the same local filters.
            plan = replace(plan, sources=tuple(sources))
        controlled = slot.mode in CONTROLLED and self.config.ai is not None
        if controlled and recipe.id == "composed" and params.get("discovery") is not None:
            from .composed import canonical, rank_profile
            spec = canonical(params)
            plan = replace(plan, rank=rank_profile(spec, planner_level=spec["discovery"]))
        balance = slot.discovery if slot.discovery is not None else self.config.discovery
        if slot.variation is not None:
            # Preserve exactly the old 50% coefficients, including their floating
            # point evaluation. Standard balance no longer tilts title popularity.
            d = balance if controlled else 0.5
            plan = replace(plan, rank=replace(plan.rank, temperature=0.10 * slot.variation,
                                               novelty=plan.rank.novelty * 0.5 + 0.30 * d,
                                               popularity=plan.rank.popularity * (1.4 - 0.8 * d)))
        adjustable = not controlled and recipe.id not in CHART_RECIPES and params.get("mode") != "popular"
        if slot.duplicates == "allow":
            used_keys, cross = set(), {}
        elif slot.duplicates == "strict":
            used_keys = used_keys | cross.keys()
        penalties = dict(cross)
        for key, penalty in (tails or {}).items():        # another shelf's tail: allowed, but other titles come first
            if slot.duplicates != "allow":
                penalties[key] = max(penalties.get(key, 0.0), penalty)
        # P7.9 audience: children's, family and (for non-viewers) animation titles rank lower for users who do
        # not watch them, unless the shelf itself asks for those genres. P7.12: they are also left out when the
        # shelf fills completely without them (below), and new users get the children's/family rule, except on
        # "what everyone watches" shelves (trending, popular, new releases).
        general = recipe.id in GENERAL_RECIPES
        audience = set() if general and signals.empty else \
            _audience_genres(signals, slot.media_type) - {g for clause in hard.genres for g in clause}
        if recipe.id == "anime":
            audience.discard(16)          # animation is what an anime shelf is: never "another audience" there
        contextual = (_curation.on("personalization") and recipe.id in _coherence.THEMATIC
                      and recipe.id != "anime" and slot.mode in ("auto", "dynamic")
                      and not (slot.fixed_theme or slot.theme_pool or slot.instruction or params.get("anime")))
        requested = {g for clause in hard.genres for g in clause}
        automatic = (review_policy.variant() != "legacy" and slot.mode == "auto"
                     and not (slot.fixed_theme or slot.theme_pool or slot.instruction or slot.constraints
                              or slot.source_params or params.get("anime"))
                     and (slot.filters is None or slot.filters == Filters(exclude=slot.filters.exclude)))
        # Subtle fixed shelves should not churn solely because their theme
        # repeat window is long. The midpoint retains the original penalty.
        variation = slot.variation if slot.variation is not None and not controlled else .5
        cooldown = plan.rank.exposure_penalty
        if slot.fixed_theme and variation < .5:
            cooldown *= .05 + 1.9 * variation
        elif variation > .5:
            cooldown *= 1 + (variation - .5)
        previous = frozenset(item.key for item in history[0].items) if variation > .5 and history else frozenset()
        # The normal verification margin gives a warmed shelf about a
        # quarter of its size in alternatives. At the high end seek up to
        # three quarters, still within the usual request and page limits.
        change_goal = math.ceil(slot.size * (variation - .25)) if previous else 0
        for depth, old in enumerate(history, start=1):
            for item in old.items:
                penalties[item.key] = max(penalties.get(item.key, 0.0), cooldown / depth)
        if online:
            provider = _hybrid.for_shelf(provider, hard.exclude)
        iso_today = today.isoformat()
        boost = False
        mix_info: dict[str, Any] = {}
        balanced_mix = False
        if mix.balance != "personalized":
            explicit_genres = {g for clause in (slot.filters.genres if slot.filters else ()) for g in clause}
            scoped = _media.scoped(recipe.id, params, languages=hard.languages, countries=hard.countries,
                                   genres=explicit_genres)
            mix_info.update(balance=mix.balance, scoped=scoped)
            balanced_mix = not scoped
        supplement = []
        while True:
            failed: list[str] = []
            initial = _semantic_counts(session)
            pools = self._pools(plan, today, provider, cancel, online, boost, size=slot.size, failed=failed)
            pools.extend(supplement)
            if not pools:
                return None, "no_pools"
            candidates, hits = _merge(pools)
            hits = _hybrid.adapt_weights(recipe.id, pools, hits)     # P11.7: sparse TMDB lists lean on semantics
            if plan.required_labels:      # only titles carrying the theme's defining evidence may be shown
                candidates = [c for c in candidates if any(h.source in plan.required_labels for h in hits.get(c.key, ()))]
            eligible = [c for c in candidates if hard.matches(c, today) and c.key not in used_keys
                        and (recipe.allows_unreleased or (c.release_date is not None and c.release_date <= iso_today))
                        and recipe.accept(c, today)]
            if not mix.include_anime:
                anime = sum(1 for c in eligible if _media.candidate_is_anime(c))
                # A title-seeded theme whose neighbourhood is mostly anime is an anime theme (its seed is anime)
                if (recipe.id in ("more_like", "more_like_these") and not slot.fixed_theme
                        and len(eligible) >= 4 and anime * 2 >= len(eligible)):
                    return None, "anime_excluded"
                if anime:
                    eligible = [c for c in eligible if not _media.candidate_is_anime(c)]
                mix_info["anime_removed"] = anime
            # Recompute with each deeper pool. Family and Kids need corroboration
            # here even if the owner likes both anime and live-action mysteries.
            drama = contextual and _coherence.dramatic_pool(eligible, requested)
            conflicts = {c.key for c in eligible if _coherence.family_entertainment(c.genre_ids)} if drama else set()
            off_topic = {c.key for c in eligible if audience.intersection(c.genre_ids)
                         and not (drama and _coherence.dramatic(c.genre_ids))}
            adjusted = dict(penalties)
            for key in off_topic | conflicts:
                adjusted[key] = max(adjusted.get(key, 0.0), AUDIENCE_PENALTY)
            rank = plan.rank
            if signals is not None and not signals.empty and signals.has_era_evidence                     and not _era_focused(recipe.id, params):
                rank = replace(rank, era=ERA_WEIGHT)       # P11.7: soft release-era fit on personal shelves
            ranked = score(eligible, hits, rank, today=today, seed=seed, penalties=adjusted, signals=signals,
                           discovery=balance if adjustable else None)
            if (recipe.id == "more_like" and len(plan.exclude) == 1 and not slot.fixed_theme
                    and slot.mode != "pinned" and _curation.on("personalization")):
                ranked = seed_relationships(ranked, next(iter(plan.exclude)), signals, session, params.get("year"))
            if balanced_mix:
                # P13: identity verification is spent on the balanced head, so nearby alternatives are available
                ranked = _media.arrange(ranked, lambda s: _media.of_candidate(s.candidate), mix.balance, slot.size)
            target = slot.size if fill == "size" else min_items
            if (online and recipe.id == "more_like" and getattr(identities, "client", None)
                    and identities.client.budget.shared
                    and slot.size <= 15 and fill == "size"):
                margin = max(margin, SEED_MARGIN)
            accepted, rejected = self._identified(ranked, slot, hard, today, identities, cancel, online,
                                                  margin, target, shorts_ok=recipe.allows_shorts,
                                                  previous=previous,
                                                  change_goal=change_goal if not balanced_mix and recipe.id != "more_like" else 0)
            if (not online and not supplement and not failed and self.page_selection and automatic
                    and slot.key in self.automatic_seeds and slot.size >= 20 and recipe.id == "composed"
                    and not (slot.filters or slot.source_params or slot.constraints or slot.theme_pool)
                    and slot.duplicates == "avoid" and CORE <= len(accepted) < slot.size):
                from .composed import cached_gems
                if sources := cached_gems(plan, slot.media_type, params):
                    # Additional cache hits re-enter the ordinary pipeline.
                    # Preserve the first query's evidence for all overlaps.
                    known = set(hits)
                    for pool in self._pools(replace(plan, sources=sources), today, provider, cancel, False):
                        positions = [i for i, c in enumerate(pool.items) if c.key not in known]
                        if positions:
                            extra = tuple(pool.items[i] for i in positions)
                            known.update(c.key for c in extra)
                            ranks = pool.source_positions or range(len(pool.items))
                            supplement.append(replace(pool, items=extra,
                                                      source_positions=tuple(ranks[i] for i in positions)))
                    if supplement:
                        continue
            if not accepted and hasattr(self, "_shortage"):
                seen = signals.watched if signals.completed is None else signals.completed
                watched_out = sum(c.key in seen and c.key in hard.exclude for c in candidates)
                cause = ("identity" if ranked else "watched" if watched_out and watched_out * 2 >= len(candidates)
                         else "filters" if candidates else "metadata" if failed else "supply")
                self._shortage[cause] += 1
            if online and page_boost and not boost and len(accepted) < slot.size and any(p.more_available for p in pools):
                boost = True  # fetch deeper pages once; offline generation reads whatever is cached
                continue
            break
        verified = len(accepted)
        if not mix.include_anime:      # film origin countries are known once identities are enriched
            before = len(accepted)
            accepted = [a for a in accepted if not _media.candidate_is_anime(a[0].candidate, a[1].countries)]
            mix_info["anime_removed"] = mix_info.get("anime_removed", 0) + before - len(accepted)
        # Cross-group duplicates are excluded outright when the pool can afford it; otherwise
        # they stay in with their penalty (a full row beats a starved one).
        distinct = [a for a in accepted if a[0].candidate.key not in cross]
        if len(distinct) < len(accepted) and len(distinct) >= max(min_items, int(slot.size * 2 / 3)):
            accepted = distinct
        if automatic and DOCUMENTARY not in requested and _coherence.dream_fiction(recipe.id, params):
            # A documentary alone cannot establish this fiction premise. Keep hybrid works.
            accepted = [a for a in accepted if set(a[0].candidate.genre_ids) != {DOCUMENTARY}]
        if (automatic and recipe.id == "more_like" and 16 in audience and len(plan.exclude) == 1
                and params.get("reason") in {"watched", "rated", "favorite"}
                and _coherence.unsupported_format(accepted, signals.genres_of(next(iter(plan.exclude))))):
            return None, "unsupported seed format"
        # P7.12: audience titles (children's, family, animation for non-viewers) are dropped when the shelf stays
        # full without them: a loose genre match must not put Gumball in "Underrated Sci-Fi & Fantasy Series".
        if audience and not general:
            clean = [a for a in accepted if a[0].candidate.key not in off_topic]
            # full at the editorial reference, and never below the shelf's own preferred minimum
            if len(clean) < len(accepted) and len(clean) >= max(min(slot.size, PREMIUM_FULL), min(min_items, slot.size)):
                accepted = clean
        by_key = {s.candidate.key: (identity, sid) for s, identity, sid in accepted}
        # a few spare titles beyond the target replace tail titles that later shelves claim (_settle_tails)
        franchise = limit = None
        if self.config.franchise_diversity and slot.duplicates != "allow":
            limit = _hybrid.franchise_limit(recipe.id, params)
            if limit is not None:
                franchise = _hybrid.franchise_map((s.candidate for s, _, _ in accepted), session)
        coherence_info = {}
        media_name = "movie" if slot.media_type is MediaType.MOVIE else "tv"
        if _curation.on("editorial") and recipe.id == "concept" and session is not None:
            # P11.10: every concept title needs semantic evidence for the concept itself
            accepted, floor_info = _coherence.concept_floor(accepted, params.get("concept", ""), session, media_name,
                                                             params)
            if floor_info:
                coherence_info["concept_floor"] = floor_info
        if recipe.id == "described" and session is not None:
            # P12.1: a described shelf is held to the same calibrated evidence floor, against its own description
            from .semantic.described import attribute as _attribute
            accepted, floor_info = _coherence.query_floor(accepted, str(params.get("q", "")), session, media_name,
                                                          _attribute(params))
            if floor_info:
                coherence_info["concept_floor"] = floor_info
        if _curation.on("editorial") and slot.mode in ("auto", "dynamic") and not slot.fixed_theme                 and getattr(self, "_recent_titles", None):
            fresh, moved = _coherence.freshness([s for s, _, _ in accepted], self._recent_titles)
            accepted = [(a, identity, sid) for a, (_s, identity, sid) in zip(fresh, accepted)]
            coherence_info["fresh_moved"] = moved
        if conflicts:
            aligned = [a for a in accepted if a[0].candidate.key not in conflicts]
            # Apply after every evidence floor. Keep the usual minimum and never
            # apply an inference based solely on unverified candidates.
            if len(aligned) >= min(min_items, slot.size) and _coherence.dramatic_pool(
                    [s.candidate for s, _, _ in accepted], requested):
                coherence_info["family_deferred"] = len(accepted) - len(aligned)
                accepted = aligned
        if _curation.on("personalization") and not slot.fixed_theme:
            # P11.9: titles that differ from the shelf's core (audience, format, story) move down, never out
            adjusted, info = _coherence.adjust([s for s, _, _ in accepted], recipe.id, session, media_name, drama=drama)
            coherence_info.update(info)
            accepted = [(a, identity, sid) for a, (_s, identity, sid) in zip(adjusted, accepted)]
        if self.page_selection and automatic and recipe.id == "concept" and params.get("concept") == "small_town_mysteries" and not params.get("facet"):
            from .specificity import mysteries
            accepted, heading = mysteries(accepted, session, params, plan.title)
            plan = replace(plan, title=heading)
        if self.page_selection and automatic and recipe.id == "anime" and params.get("mode") == "gems" and slot.media_type is MediaType.MOVIE:
            from .specificity import film_entries
            accepted = film_entries(accepted, franchise, session, signals)
        verified_order = [s for s, _, _ in accepted]
        preferences = (review_policy.choices() if self.choice_models is None
                       else self.choice_models.get(slot.key))
        if self.choice_models and recipe.id in {"top_rated_decade", "best_of_year", "crowd_pleasers"}:
            preferences = None  # Keep chart rankings in their original order.
        if (preferences and slot.mode == "auto" and not (slot.instruction or slot.fixed_theme or slot.theme_pool)
                and recipe.id not in {"trending", "popular", "new_releases", "upcoming"}
                and preferences.scope != "fixed"):
            verified_order = preferences.order(verified_order, session, recipe.id)
        if recipe.id in {"concept", "theme", "genre_blend", "genre_essentials",
                         "anime", "hidden_gems", "world_cinema", "rediscovered", "top_picks"}:
            if slot.reactions:
                verified_order = slot.reactions.order(verified_order)
            if slot.freshness and automatic and slot.mode == "auto":
                ids = {s.candidate.key: sid for s, identity, sid in accepted
                       if identity.status is IdentityStatus.VERIFIED}
                verified_order = slot.freshness.order(verified_order, ids)
        # After all filter, identity, evidence and audience checks. A nudge
        # inside the verified pool cannot qualify a title or change a query.
        if adjustable:
            verified_order = order_by_popularity(verified_order, slot.title_popularity, recipe.id, plan.rank)
        selection = {}
        chosen = select(verified_order, slot.size + _spare(slot.size), plan.rank,
                        franchise=franchise, franchise_limit=limit, diagnostics=selection)
        if not chosen:
            return None, f"insufficient:0<{min_items}"
        if (preferences and preferences.scope == "fixed" and slot.mode == "auto"
                and not (slot.instruction or slot.fixed_theme or slot.theme_pool or balanced_mix)
                and recipe.id not in {"trending", "popular", "new_releases", "upcoming"}):
            # Only collect the feature projection. The comparison view reorders a copy
            # after page settlement so exposures and sibling allocations are identical.
            for item in chosen[:slot.size]:
                preferences.features(item.candidate, session)
        if balanced_mix:
            chosen, mix_info["moved"] = _balanced(chosen, verified_order, by_key, mix.balance, slot.size, franchise, limit)
        tail_cut = 0
        if self.config.tail_evidence and slot.size > CORE:
            chosen, tail_cut = _hybrid.settle_tail(chosen, recipe.id, hits, core=max(CORE, min_items))
        found = min(len(chosen), slot.size)
        if found >= slot.size:
            limited = None
        elif tail_cut:
            limited = "relevance"        # P11: the remaining candidates lacked corroborating evidence
        elif any((p.query.kind, p.query.params) in exhaustive and not p.more_available for p in pools):
            limited = "matches"          # the query for exactly this shelf's scope was read to its last page
        elif failed:
            limited = "provider" if online else "cache"          # requests failed, or pages were never fetched
        elif any(p.more_available for p in pools):
            limited = "pages" if online else "cache"             # bounded expansion stopped with pages left
        else:
            limited = "matches"                                  # every matching title was considered
        reason = "ok" if found >= min_items else f"insufficient:{found}<{min_items}"
        items = []
        for rank, s in enumerate(chosen, start=1):
            identity, stremio_id = by_key[s.candidate.key]
            items.append(RowItem(
                key=s.candidate.key, stremio_id=stremio_id, imdb_id=identity.imdb_id,
                title=identity.title or s.candidate.title, year=identity.year or s.candidate.year,
                rank=rank, score=s.score, components=s.components, sources=s.sources, poster_path=s.candidate.poster_path))
        # Count the winning attempt only. Do not record rejected titles, query text or a history sample.
        seen = signals.watched if signals.completed is None else signals.completed
        exclusions = Counter("watched" if watched and c.key in seen else "excluded" if c.key in hard.exclude
                             else "claimed" for c in candidates if c.key in hard.exclude or c.key in used_keys)
        retrieval = {"merged": len(hits), "missing_label": len(hits) - len(candidates),
                     "watched": exclusions["watched"], "excluded": exclusions["excluded"],
                     "claimed": exclusions["claimed"], "filters": len(candidates) - exclusions.total() - len(eligible),
                     "verified": verified, "identity_missing": len(eligible) - verified - rejected,
                     "post_verification_removed": verified - len(accepted), "tail_cut": tail_cut,
                     "selected_with_spares": len(items), **selection}
        if initial:
            retrieval["semantic"] = {k: v - initial[k] for k, v in _semantic_counts(session).items()}
        if not online and recipe.id == "more_like" and slot.size <= 15:
            # Even a full cache-only shelf can be missing its strongest corroborated matches.
            # Use the very same prefix the bounded warm pass can actually resolve.
            priority = [s.candidate.key for s in ranked[:_identity_depth(slot.size, SEED_MARGIN)]
                        if s.components.get("seed_relationship", 0) > 0]
            if priority:
                known = identities.lookup(priority)
                retrieval["priority_missing"] = sum(key not in known for key in priority)
        if not online and found == slot.size and (balanced_mix or change_goal):
            # A full shelf can be confined to the first few identities in the
            # cache. Request only alternatives in the prefix an ordinary warm
            # pass checks. Never qualify a work from the unverified list.
            head = ranked[:slot.size]
            shown = chosen[:slot.size]
            priority = set()
            if balanced_mix:
                priority.update(_media.missing_origins(head, shown, by_key))
            if change_goal:
                changed = sum(s.candidate.key not in previous for s in shown)
                if changed < change_goal:
                    priority.update(s.candidate.key for s in head if s.candidate.key not in previous)
            if priority:
                missing = priority - identities.lookup(priority).keys()
                if missing:
                    retrieval["priority_missing"] = max(len(missing), retrieval.get("priority_missing", 0))
        provenance = {
            "provider": "tmdb", "pages_boosted": boost, "explanation": plan.explanation, "id_policy": self.config.id_policy.value,
            "signals": signals.source, "candidates": len(candidates), "eligible": len(eligible), "retrieval": retrieval,
            "identity_accepted": len(accepted), "identity_rejected": rejected,
            "fill": {"target": slot.size, "found": found, "limited_by": limited, "minimum": min_items},
            **({"coherence": coherence_info} if coherence_info else {}),
            **({"media_mix": mix_info | {"include_anime": mix.include_anime}} if not mix.default else {}),
            "pools": [{"label": p.query.label, "kind": p.query.kind, "pages": p.pages, "complete": p.complete,
                       "origin": p.origin, "fetched_at": p.fetched_at, "items": len(p.items)} for p in pools],
        }
        if slot.mode == "auto" and len(chosen) >= 5 and not slot.instruction and not slot.theme_pool:
            from .shelf_names import shared
            provenance["shared_facets"] = shared([s.candidate for s in chosen])
        if session is not None:
            provenance["semantic"] = {"library": session.snapshot.version, "package": session.snapshot.package,
                                      "titles": sum(1 for s in chosen[:found] if _hybrid.LABEL in
                                                    {x.split(":")[0] for x in s.sources})}
        title = plan.title
        if recipe.id == "described" and session is not None and items:
            title = self._supported_title(title, params, slot.media_type, [i.key for i in items], session, provenance)
        return RowResult(
            profile=self.config.profile, group=group, row_key=slot.key, generation=generation,
            media_type=slot.media_type, recipe_id=recipe.id, recipe_version=recipe.version, params=params,
            title=title, items=tuple(items), generated_at=now, seed=seed, provenance=provenance,
        ), reason

    def _supported_title(self, title: str, params: Mapping[str, Any], media_type: MediaType, keys, session,
                         provenance: dict) -> str:
        """P12.3: a described shelf's title must be supported by the titles it actually shows. A title in the
        description's own words passes; a creative one needs the library lift on the chosen titles, else the shelf
        is named from its description (recorded in provenance)."""
        from .ai.titles import described_title_problems
        from .semantic.described import _title, attribute
        today = _date_of(self.clock.time())
        if not described_title_problems(title, params, media_type, today):
            return title
        media = "movie" if media_type is MediaType.MOVIE else "tv"
        attr = {k: v for k, v in attribute(params).items() if k in ("lang", "anime")}
        lift = _coherence.title_lift(session, title, str(params.get("q", "")), media, attr, keys)
        record = {"title": title, "lift": None if lift is None else round(lift, 3)}
        if lift is not None and lift >= _coherence.TITLE_LIFT:
            provenance["title_support"] = record | {"kept": True}
            return title
        fallback = _title(str(params.get("q", "")), media_type, params)
        provenance["title_support"] = record | {"kept": False, "replacement": fallback}
        return fallback or title

    def _identified(self, ranked, slot: SlotSpec, hard: Filters, today: date, identities: IdentityResolver,
                    cancel: CancelToken | None, online: bool, margin: float, target: int | None = None,
                    shorts_ok: bool = False, previous: frozenset[MediaKey] = frozenset(), change_goal: int = 0):
        """Keep ranked candidates with a representable, filter-consistent identity."""
        def eligible_id(candidate, identity):
            if identity is None:
                return None
            stremio_id = identity.stremio_id(self.config.id_policy)
            short = (not shorts_ok and slot.media_type is MediaType.MOVIE
                     and identity.runtime is not None and identity.runtime < self.config.min_movie_runtime)
            if stremio_id is None or short or identity.imdb_id in slot.reserved_imdb:
                return None
            countries = identity.countries or candidate.countries
            missing = (hard.countries and not countries) or (identity.runtime is None and
                       (hard.runtime_min is not None or hard.runtime_max is not None))
            if missing or not hard.matches(candidate, today, runtime=identity.runtime, countries=countries):
                return None
            return stremio_id

        target = target or slot.size
        want = _identity_depth(target, margin)
        ordered_keys = [s.candidate.key for s in ranked]
        if online:
            # Include identities verified earlier for other rows: offline generation will see them too.
            ids = self.offline_identities.lookup(ordered_keys)
            check = ordered_keys[:want]
            if change_goal and len(ids) >= target:
                # Supplement an already full pool gradually. Do not spend
                # the entire cold-start allowance on a partial slider change.
                cached = {s.candidate.key for s in ranked if eligible_id(s.candidate, ids.get(s.candidate.key))
                          and (slot.include_anime or not _media.candidate_is_anime(
                               s.candidate, ids[s.candidate.key].countries))}
                if len(cached) >= target:
                    missing = max(1, change_goal - len(cached - previous))
                    additions = set([k for k in check if k not in ids and k not in previous][:missing])
                    check = [k for k in check if k in ids or k in additions]
            ids.update(identities.resolve(check, cancel))
            usable = sum(1 for k in (ordered_keys if len(check) < want else check)
                         if ids.get(k) and ids[k].stremio_id(self.config.id_policy)
                         and ids[k].imdb_id not in slot.reserved_imdb)
            if usable < target and len(ordered_keys) > want:
                ids.update(identities.resolve(ordered_keys[want: want * 2], cancel))
        else:
            ids = identities.lookup(ordered_keys)
        accepted, rejected = [], 0
        for s in ranked:
            identity = ids.get(s.candidate.key)
            stremio_id = eligible_id(s.candidate, identity)
            if stremio_id is None:
                rejected += identity is not None
                continue
            accepted.append((s, identity, stremio_id))
        return accepted, rejected

    def _pools(self, plan: VariantPlan, today: date, provider: TMDBProvider, cancel: CancelToken | None,
               online: bool, boost: bool = False, *, size: int = 0, failed: list[str] | None = None) -> list[Pool]:
        """Every source of the plan. Online, page depth follows the shelf size (recipes are tuned for about 20
        titles) and one boost may deepen it further, always within MAX_POOL_PAGES; offline reads what is cached.
        ``failed`` collects sources that could not be read, so a short shelf can tell a provider problem from a
        genuinely small pool."""
        pools = []
        for query in plan.sources:
            if not online:
                query = query.with_pages(max(query.pages, MAX_POOL_PAGES))
            else:
                pages = query.pages if size <= PAGE_REFERENCE else \
                    min(MAX_POOL_PAGES, max(query.pages, math.ceil(query.pages * size / PAGE_REFERENCE)))
                if boost:
                    pages = min(MAX_POOL_PAGES, pages * 2 + 1)
                if pages != query.pages:
                    query = query.with_pages(pages)
            try:
                pool = provider.pool(query, today, cancel)
            except (AuthError, BudgetExhausted, CircuitOpen, Cancelled):
                raise
            except (CacheMiss, ProviderError):
                if failed is not None:
                    failed.append(query.label)
                continue
            pools.append(pool)
        return pools

    def _last_good(self, slot: SlotSpec, group: str, generation: int, now: float, history: Sequence[RowResult],
                   used_keys: set[MediaKey], signals: PreferenceSignals, attempts: list,
                   same_config: bool = False) -> RowResult | None:
        """``same_config``: only rows produced under this exact slot configuration (fingerprint), so shelf
        filters and scopes that held then still hold."""
        watched = self.config.exclude_watched if slot.exclude_watched is None else slot.exclude_watched
        exclusions = signals.hard_exclusions(watched)
        if slot.filters is not None:
            exclusions |= slot.filters.exclude
        if not slot.include_anime or slot.mode in ("fixed", "pinned") or slot.theme_pool:
            # A newly configured shelf cannot inherit an unrelated previous
            # recipe (e.g. popular titles on a hidden-gems shelf) during an outage.
            same_config = True
        for old in history:
            if old.media_type is not slot.media_type:
                continue
            if same_config and old.provenance.get("slot_fingerprint") != slot.fingerprint():
                continue
            items = tuple(i for i in old.items if i.key not in used_keys and i.key not in exclusions
                          and i.imdb_id not in slot.reserved_imdb and i.stremio_id not in slot.reserved_imdb)
            recipe_min = slot.min_items or 5
            if len(items) >= recipe_min:
                items = tuple(_rerank(i, n) for n, i in enumerate(items, start=1))
                return _with(old, generation=generation, items=items, generated_at=now, status=RowStatus.LAST_GOOD,
                             provenance={**old.provenance, "attempts": attempts, "reused_generation": old.generation,
                                         "slot_fingerprint": slot.fingerprint()})
        return None


# ------------------------------------------------------------------ helpers

def _semantic_counts(session):
    stats = getattr(session, "stats", None)
    return {k: getattr(stats, k, 0) for k in ("neighbours", "hydrated_cache", "hydrated_network",
                                              "not_hydrated", "excluded_before_network",
                                              "identity_mismatch")} if stats is not None else {}


def retrieval_summary(row: RowResult) -> dict:
    """Count sources after final allocation. A title can have more than one contributing source."""
    def sources(items):
        return dict(Counter(s for item in items for s in {x.partition(":")[0] for x in item.sources}))

    counts = dict(row.provenance.get("retrieval", {}))
    return {**counts, "shown": len(row.items), "first_five": sources(row.items[:5]), "rest": sources(row.items[5:])}

def _pin_semantic(method):
    """P11: one library version for a whole preview, refresh or generation (updates install beside it)."""
    import functools

    @functools.wraps(method)
    def pinned(self, *args, **kwargs):
        if self.semantic is None or _hybrid.current() is not None:
            return method(self, *args, **kwargs)
        session = self._semantic_session()
        if session is None:
            return method(self, *args, **kwargs)
        token = _hybrid.CURRENT.set(session)
        try:
            return method(self, *args, **kwargs)
        finally:
            _hybrid.CURRENT.reset(token)
    return pinned


for _name in ("refresh", "preview", "generate"):
    setattr(DiscoveryEngine, _name, _pin_semantic(getattr(DiscoveryEngine, _name)))

def _balanced(chosen, verified_order, by_key, balance: str, size: int, franchise, franchise_limit) -> tuple[list, int]:
    """P13 media balance: re-rank the selected titles plus the next relevant ones with bounded displacement.

    The reserve is the rest of the verified, relevance-ordered pool, so a title is replaced only by one ranked a few
    places below it. Franchise limits still hold for reserve titles."""
    picked = {s.candidate.key for s in chosen}
    franchises = Counter(franchise.get(s.candidate.key) for s in chosen if franchise and franchise.get(s.candidate.key))
    reserve = []
    for s in verified_order:
        key = s.candidate.key
        if key in picked:
            continue
        family = franchise.get(key) if franchise else None
        if family and franchise_limit is not None and franchises[family] >= franchise_limit:
            continue
        reserve.append(s)
        if len(reserve) >= 2 * len(chosen):
            break

    def origin_of(s):
        identity = by_key[s.candidate.key][0]
        return _media.of_candidate(s.candidate, identity.countries or s.candidate.countries)

    arranged = _media.arrange([*chosen, *reserve], origin_of, balance, size, limit=len(chosen))
    moved = sum(1 for a, b in zip(arranged, chosen) if a.candidate.key != b.candidate.key)
    return arranged, moved


def _base(params: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in params.items() if k != "relax"}


def _vid(recipe_id: str, params: Mapping[str, Any], media_type: MediaType) -> str:
    """Variant identity within a group: recipe + params (minus relaxation) + media type."""
    return media_type.value + ":" + variant_key(recipe_id, _base(params))


def _defer_peer_themes(ranked: list[tuple[CatalogRecipe, dict[str, Any]]], history: Sequence[RowResult],
                      live: Sequence[RowResult], media_type: MediaType
                      ) -> tuple[list[tuple[CatalogRecipe, dict[str, Any]]], list[RowResult]]:
    """Try distinct themes first within the existing retry and last-good limits."""
    peer_titles = {r.title.casefold() for r in live if r.media_type is media_type}
    peer_themes = {theme_identity(r.recipe_id, r.params, media_type) for r in live if r.media_type is media_type}

    def repeated(recipe_id: str, params: Mapping[str, Any], title: str) -> bool:
        return title.casefold() in peer_titles or theme_identity(recipe_id, params, media_type) in peer_themes

    return (sorted(ranked, key=lambda a: repeated(a[0].id, a[1], str(a[1].get("title", "")))),
            sorted(history, key=lambda r: repeated(r.recipe_id, r.params, r.title)))


AUDIENCE_PENALTY = 0.3
PREMIUM_RETRIES = 2      # P7.12: extra ideas tried for an automatic shelf that came back thin or repeated a name
PREMIUM_FULL = 8         # editorial reference (P7.12 was tuned at 8): a shelf this full counts as full for the
                         # premium-fill and audience rules, whatever its target, so quality outranks quantity
CORE = 10                # titles a shelf claims outright; beyond them a larger shelf's titles are a soft claim
SEED_MARGIN = 1.8
TAIL_PENALTY = 0.35      # ranking penalty for a title another shelf holds in its tail
TAIL_MARGIN = 1.25       # identity verification margin beyond the first CORE titles of a large shelf
PAGE_REFERENCE = 20      # shelf size the recipes' page counts are tuned for
PERSONAL_RECIPES = frozenset({"more_like", "people", "director", "actor", "studio"})
KIDS_GENRES = {MediaType.MOVIE: (10751,), MediaType.SERIES: (10762, 10751)}
# P7.12: documentaries in a fiction shelf ("Making a Murderer" in an underrated crime series) are audience titles
# too for users who do not watch documentaries: ranked lower, and left out when the shelf stays full without them
DOCUMENTARY = 99
# Shelves of what everyone watches: no inferred audience exclusion (P7.12)
GENERAL_RECIPES = frozenset({"trending", "popular", "new_releases", "upcoming", "crowd_pleasers"})
# Their order is part of the shelf's promise. A gems shelf instead has hard
# vote/rating limits, so popularity can safely vary within that smaller pool.
CHART_RECIPES = GENERAL_RECIPES | {"top_rated_decade", "best_of_year", "rediscovered"}


def _audience_genres(signals: PreferenceSignals, m: MediaType) -> set[int]:
    """Genres a user with history does not watch and that change the audience of a shelf: children's and family
    titles, and animation for users who never watch animation. Empty without genre evidence (no history, or
    exclusions-only signals for Standard shelves: P7.11). P7.12: without genre evidence (a new user), children's
    and family titles are the audience genres; animation is not (nothing says a new user avoids it)."""
    if signals.empty or not signals.genre_affinity:
        return set(KIDS_GENRES[m]) | {DOCUMENTARY}
    liked = {g for (t, g), w in signals.genre_affinity.items() if t is m and w > 0}
    out = {g for g in (*KIDS_GENRES[m], DOCUMENTARY) if g not in liked}
    if 16 not in liked:
        out.add(16)
    return out


def _pending_seeds(spec: GroupSpec, page: Sequence[RowResult]) -> int:
    """Configured Because-You-Watched shelves of this group that are not on the page yet."""
    produced = {r.row_key for r in page if r.group == spec.name}
    return sum(1 for s in spec.slots if s.mode not in ("auto", "dynamic") and s.recipes and s.key not in produced
               and all(c.recipe_id == "more_like" for c in s.recipes))


def _identity_depth(target, margin):
    return max(target, int(min(target, CORE) * margin + max(0, target - CORE) * min(margin, TAIL_MARGIN)))


def _scoped_recovery(alternative: tuple[CatalogRecipe, dict[str, Any]], hard: Filters) -> bool:
    recipe, params = alternative
    genre_scope = set().union(*hard.genres)
    return (recipe.id == "composed" and params.get("mode") in {"balanced", "gems", "acclaimed", "popular"}
            and bool(genre_scope or hard.languages or hard.countries)
            and set(params.get("genres_any", ())) == genre_scope
            and frozenset(filter(None, [params.get("language")])) == hard.languages
            and frozenset(filter(None, [params.get("country")])) == hard.countries
            and not any(params.get(key) for key in ("genres_all", "genres_none", "year_from", "year_to",
                                                    "keywords_any", "keywords_none", "company")))


def _merge(pools: Sequence[Pool]) -> tuple[list[Candidate], dict[MediaKey, list[SourceHit]]]:
    candidates: dict[MediaKey, Candidate] = {}
    hits: dict[MediaKey, list[SourceHit]] = {}
    for pool in pools:
        for i, c in enumerate(pool.items):
            position = pool.source_positions[i] if pool.source_positions else i
            candidates.setdefault(c.key, c)
            hits.setdefault(c.key, []).append(SourceHit(pool.query.label, position, pool.query.weight))
    return list(candidates.values()), hits


def _with(row: RowResult, **changes) -> RowResult:
    from dataclasses import replace
    return replace(row, **changes)


def _rerank(item: RowItem, rank: int) -> RowItem:
    from dataclasses import replace
    return replace(item, rank=rank)


def _spare(size: int) -> int:
    return min(10, size - CORE) if size > CORE else 0


ERA_WEIGHT = 0.30        # P11.7: weight of the release-era fit next to quality (0.35-0.4) on personal shelves
                         # (swept: 0.15 left 1950s classics leading an anime fan's Japanese cinema shelf)
# shelves whose claim is an era or recency: the user's era evidence must not pull them elsewhere
ERA_RECIPES = frozenset({"top_rated_decade", "best_of_year", "new_releases", "upcoming", "trending", "popular",
                         "rediscovered", "now_playing", "airing"})


def _era_focused(recipe_id: str, params: Mapping[str, Any]) -> bool:
    return (recipe_id in ERA_RECIPES or params.get("year_from") is not None or params.get("year_to") is not None
            or params.get("mode") == "recent" or params.get("decade") is not None
            or "classic" in str(params.get("theme", "")) or "classic" in str(params.get("set", "")))


# P11.7/rc.2: consecutive rotations a shelf may keep its last verified titles over a VALID new result, by outcome.
# Invalid results and outages have no limit: they are never published merely because the limit was reached.
MAX_RETENTION = {"partial": 1, "provider": 3}
OUTCOMES = ("complete", "short", "partial", "provider", "outage", "invalid")


def _intact(row: RowResult) -> bool:
    """Every title has a catalog id and appears once (a corrupted result never replaces a verified shelf)."""
    keys = [i.key for i in row.items]
    return bool(keys) and len(set(keys)) == len(keys) and all(i.stremio_id for i in row.items)


def _outcome(row: RowResult | None, slot: SlotSpec, retrieval: str | None = None) -> str:
    """What a rotation produced for a shelf:

    * ``complete``: the target was reached;
    * ``short``: a valid shelf with fewer titles because fewer titles match (or the rest are on other shelves);
    * ``partial``: a valid shelf (at least its minimum) cut short by metadata not retrieved within the request
      budget; another rotation may find more;
    * ``provider``: a valid shelf cut short because provider requests failed;
    * ``outage``: nothing usable (empty or below the minimum) while the provider was failing;
    * ``invalid``: nothing usable (empty, below the minimum, or corrupted) without a provider failure."""
    failing = retrieval == "provider"
    if row is None or not row.items:
        return "outage" if failing else "invalid"
    if not _intact(row):
        return "invalid"
    fill = (row.provenance or {}).get("fill") or {}
    minimum = fill.get("minimum", slot.min_items or 1)
    if len(row.items) < minimum:
        return "outage" if failing else "invalid"
    if len(row.items) >= slot.size:
        return "complete"
    limited = fill.get("limited_by")
    if limited == "provider" or (limited == "cache" and failing):
        return "provider"
    if limited == "cache":
        return "partial"
    return "short"


def _retention_reason(row: RowResult | None, kept: RowResult | None, slot: SlotSpec,
                      retrieval: str | None = None) -> str | None:
    """Why the last verified shelf should stand in for this generation's result, or None to use the new result.

    Retention protects against outages, interrupted generation and incomplete metadata; it must not make a shelf
    stale (P11.7: a production shelf kept a 49-title theme across rotations because every new theme, verified
    within the rotation's request budget, was shorter than 49 of its 50-title target):

    * ``complete`` and ``short`` results are legitimate shelves: always used;
    * ``invalid`` and ``outage`` results are never published while a verified shelf exists, however long the
      streak (the streak is recorded and reported; the next rotation tries again);
    * ``partial`` and ``provider`` results keep a FULLER verified shelf at most MAX_RETENTION[outcome] times in a
      row; after that the valid replacement is used, so a shelf cannot go stale."""
    if kept is None:
        return None
    outcome = _outcome(row, slot, retrieval)
    if outcome in ("complete", "short"):
        return None
    if outcome in ("invalid", "outage"):
        if row is None or not row.items:
            return ("no new shelf could be produced" + (" (the provider did not answer)" if outcome == "outage"
                                                        else ""))
        if not _intact(row):
            return "the new shelf failed its integrity check"
        minimum = ((row.provenance or {}).get("fill") or {}).get("minimum", slot.min_items or 1)
        return (f"the new shelf verified only {len(row.items)} of its minimum {minimum} titles"
                + (" (the provider did not answer)" if outcome == "outage" else ""))
    if len(kept.items) <= len(row.items):
        return None
    streak = int((kept.provenance or {}).get("retained_streak", 0))
    if streak >= MAX_RETENTION[outcome]:
        return None
    return (f"the new shelf verified only {len(row.items)} titles"
            + (" (metadata not yet available)" if outcome == "partial" else " (the provider did not answer)"))


def _retained(kept: RowResult, replacement: RowResult | None, reason: str, outcome: str | None = None) -> RowResult:
    """The kept shelf, with the decision recorded for diagnostics and the Studio message."""
    streak = int((kept.provenance or {}).get("retained_streak", 0)) + 1
    return _with(kept, provenance={**kept.provenance, "retained_streak": streak, "retained": {
        "reason": reason, "streak": streak, "outcome": outcome,
        "replacement_title": replacement.title if replacement is not None else None,
        "replacement_items": len(replacement.items) if replacement is not None else 0,
        "replacement_limited_by": ((replacement.provenance or {}).get("fill") or {}).get("limited_by")
        if replacement is not None else None}})


def _degraded(row: RowResult, slot: SlotSpec) -> bool:
    """Below its preferred minimum, corrupted, or short of its target because metadata was missing or a request
    failed (rather than because few titles match): a fuller last verified shelf may be better."""
    if not _intact(row):
        return True
    fill = (row.provenance or {}).get("fill") or {}
    if not fill:
        return False
    return len(row.items) < fill.get("minimum", 1) or (
        fill.get("limited_by") in ("provider", "cache") and len(row.items) < slot.size)


def min_items_of(slot: SlotSpec) -> int:
    """The preferred minimum a shelf is judged against (the slot's own, else 8, at most its size)."""
    return min(slot.min_items if slot.min_items is not None else 8, slot.size)


def _settle_tails(rows: list[RowResult | None], slots: list[SlotSpec | None]) -> list[RowResult | None]:
    """Resolve soft tail claims and cut every shelf to its target.

    A shelf's first CORE titles are its own. A title further down a shelf leaves that shelf when another shelf shows
    it among its first CORE titles, or when an earlier shelf already shows it, so the page never repeats a title;
    the spare titles each shelf selected replace what it gave up. Shelves allowing duplicates are only cut."""
    owners: dict[MediaKey, str] = {}
    for row, slot in zip(rows, slots):
        if row is None or slot is None or slot.duplicates == "allow":
            continue
        for item in row.items[:min(slot.size, CORE)]:
            owners.setdefault(item.key, row.row_key)
    shown: set[MediaKey] = set()
    settled: list[RowResult | None] = []
    for row, slot in zip(rows, slots):
        if row is None or slot is None:
            settled.append(row)
            continue
        if slot.duplicates == "allow":
            items = list(row.items[:slot.size])
        else:
            head = list(row.items[:min(slot.size, CORE)])
            tail = [i for i in row.items[len(head):]
                    if owners.get(i.key, row.row_key) == row.row_key and i.key not in shown]
            items = (head + tail)[:slot.size]
            shown.update(i.key for i in items)
        if len(items) == len(row.items) and all(a is b for a, b in zip(items, row.items)):
            settled.append(row)
            continue
        provenance = dict(row.provenance or {})
        fill = dict(provenance.get("fill") or {})
        if fill:
            fill["found"] = len(items)
            if len(items) < slot.size and fill.get("limited_by") is None:
                fill["limited_by"] = "shared"                 # the rest are shown on other shelves of this page
            provenance["fill"] = fill
        settled.append(_with(row, items=tuple(_rerank(i, n) for n, i in enumerate(items, start=1)),
                             provenance=provenance))
    return settled


def build_engine(config: EngineConfig, db_path: str | Path, *, transport=None, clock: Clock | None = None,
                 signals: SignalSource | None = None, online: bool = False, ai_transport=None,
                 **client_options) -> DiscoveryEngine:
    """Convenience constructor. ``online=True`` reads TMDB credentials from the environment.

    With an ``ai`` section, an offline engine reads stored theme plans; an online engine may
    also plan (see discovery.ai.factory for when a live AI client exists).
    """
    clock = clock or SystemClock()
    store = DiscoveryStore(db_path)
    client = None
    if online:
        from .net import UrllibTransport
        client = TMDBClient.from_env(store, transport or UrllibTransport(), clock, language=config.language,
                                     **client_options)
    if signals is None and config.preferences_file:
        from .signals import ProfileFileSignals
        signals = ProfileFileSignals(config.preferences_file)
    planner = None
    if config.ai is not None:
        from .ai.factory import build_planner
        planner = build_planner(config, store, clock, online=online, transport=ai_transport)
    return DiscoveryEngine(config, store, online_client=client, signals=signals, clock=clock, planner=planner)


__all__ = ["DiscoveryEngine", "DiscoveryUnavailable", "EngineConfig", "GroupSpec", "SlotSpec", "RecipeChoice",
           "GroupResult", "RefreshReport", "WarmPlan", "QUICK", "FIRST_PAINT", "FULL", "load_config", "build_engine", "stable_order"]
