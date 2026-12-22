"""Dashboard → engine handoff for the AI theme planner (P4.5).

The dashboard saves the owner's AI choice (an OpenRouter integration record: mode, preset,
model, fallback, custom_model, privacy, budget). The discovery engine needs a validated
``AIConfig``, planner-controlled slots and a planner. :class:`AIRuntime` is the single object
between the two:

    runtime = AIRuntime.resolve(saved_options, operator=deployment_ai, secret=saved_key)
    slot    = runtime.shelf(slot, shelf_settings, row_mode=row["mode"], group_instruction=...)
    group   = runtime.group(GroupSpec(group_id, slots), group_settings)
    outcome = runtime.plan(config, store, group_id, generation, online_client=client, purpose="rotation")
    engine  = runtime.engine(config, store, online_client=client, purpose="rotation")
    runtime.status.to_json()          # configured vs active, and why

Configured is not active. A preset the owner saved is *configured*; the planner is *active* only
when the operator enabled live calls (``operator.transport = "openrouter"`` plus
``CATALOG_DISCOVERY_AI_LIVE=1``), a key is available, the TMDB permission question is resolved
(``operator.tmdb_permission_confirmed``) and the budget has headroom. Otherwise AI shelves run
the deterministic fallbacks they always had. The dashboard never supplies the operator settings.
See docs/AI_HANDOFF.md.
"""
from __future__ import annotations

import weakref
from dataclasses import dataclass, field, replace
from typing import Any, Mapping

from .. import vocab
from ..composed import _RATING_MIN
from ..engine import CONTROLLED, DEFAULT_FALLBACK, DiscoveryEngine, EngineConfig, GroupSpec, RecipeChoice, SlotSpec
from ..model import MediaType
from ..net import Clock, SystemClock
from ..storage import DiscoveryStore
from .config import AIConfig, AIConfigError, parse_ai_config
from .factory import build_client
from .planner import ThemePlanner
from .presets import PresetError, from_dashboard
from .store import AIStore, MemoryPlans
from .themes import MODES, Constraints, parse_constraints

HANDOFF_FORMAT = "curata.ai-handoff/1"
AI_ROW_MODES = ("ai",)                       # dashboard row modes the planner controls
OPERATOR_KEYS = ("transport", "tmdb_permission_confirmed", "timeout_seconds")
PURPOSES = ("draft", "rotation")             # draft: isolated plans (preview); rotation: stored, immutable

# states, in the order the dashboard should explain them
STANDARD, INVALID, INACTIVE, OVER_BUDGET, ACTIVE = "standard", "invalid", "inactive", "over_budget", "active"
_REASONS = {
    "offline": "No online refresh is running; stored plans are used as they are.",
    "mock-disabled": "Live AI calls are not enabled by the operator; shelves use standard discovery.",
    "live-disabled": "Live AI calls are switched off (CATALOG_DISCOVERY_AI_LIVE is not set).",
    "tmdb-permission-unconfirmed": "Live AI with TMDB retrieval waits for the owner's TMDB permission decision.",
    "no-credential": "No valid OpenRouter key is saved.",
}


@dataclass
class AIStatus:
    """What the dashboard shows: the owner's choice, and whether it is in effect right now."""
    state: str = STANDARD
    configured: bool = False          # the owner chose AI and it validates
    active: bool = False              # a planner client exists and the budget has headroom
    simulated: bool = False           # active only through an injected test/demo transport
    reason: str = ""
    code: str = ""
    preset: str | None = None
    models: tuple[str, ...] = ()      # primary first, then fallbacks
    notes: list[str] = field(default_factory=list)
    spend: dict[str, float] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {"format": HANDOFF_FORMAT, "state": self.state, "configured": self.configured, "active": self.active,
                "simulated": self.simulated, "reason": self.reason, "code": self.code, "preset": self.preset,
                "models": list(self.models), "notes": list(self.notes), "spend": dict(self.spend)}


class AIRuntime:
    def __init__(self, ai: AIConfig | None, status: AIStatus, *, secret: str | None = None, transport: Any = None,
                 clock: Clock | None = None) -> None:
        self.ai = ai
        self.status = status
        self._secret = secret
        self._transport = transport
        self.clock = clock or SystemClock()
        # store -> {(profile, seed, purpose): planner}; weak, so a closed and collected store never resurfaces
        self._planners: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()

    # ---------------------------------------------------------------- resolution

    @classmethod
    def resolve(cls, options: Mapping[str, Any] | None, *, operator: Mapping[str, Any] | None = None,
                secret: str | None = None, transport: Any = None, clock: Clock | None = None) -> "AIRuntime":
        """``options``: the dashboard's saved OpenRouter record. ``operator``: deployment settings
        (``transport``, ``tmdb_permission_confirmed``, ``timeout_seconds``), never dashboard input.
        ``secret``: the saved OpenRouter key, used only once every live gate passes.
        ``transport``: tests and demos only (a FakeOpenRouter); marks the status as simulated."""
        status = AIStatus()
        try:
            section, notes = from_dashboard(options or {})
        except (PresetError, TypeError, ValueError) as error:
            status.state, status.code, status.reason = INVALID, "invalid-options", str(error)
            return cls(None, status, clock=clock)
        status.notes = list(notes)
        if section is None:
            status.reason = "Standard discovery is selected."
            return cls(None, status, clock=clock)
        operator = dict(operator or {})
        unknown = set(operator) - set(OPERATOR_KEYS)
        if unknown:
            raise AIConfigError(f"unknown operator settings {sorted(unknown)}")
        section = {**section, **{k: v for k, v in operator.items() if v is not None}}
        try:
            ai = parse_ai_config(section)
        except AIConfigError as error:
            status.state, status.code, status.reason = INVALID, "invalid-config", str(error)
            return cls(None, status, clock=clock)
        status.configured, status.state, status.preset = True, INACTIVE, ai.preset
        status.models = tuple(m.id for m in ai.models)
        status.code, status.reason = "not-started", "Configured; activity is decided when a refresh starts."
        return cls(ai, status, secret=secret, transport=transport, clock=clock)

    @property
    def configured(self) -> bool:
        return self.ai is not None

    # ---------------------------------------------------------------- shelves

    def shelf(self, slot: SlotSpec, settings: Mapping[str, Any], *, row_mode: str,
              group_instruction: str | None = None) -> SlotSpec:
        """A dashboard shelf as the engine should run it.

        Only shelves whose dashboard mode is in ``AI_ROW_MODES`` and only when AI is configured become
        planner-controlled; everything else is returned unchanged. The shelf's content settings become
        planner constraints (the AI sees and must honour them) while its ``filters``, availability
        ``source_params``, size, minimum, variation, duplicates and watched rules stay as hard limits on
        every theme, AI or fallback. A configured-but-inactive planner leaves the row on its deterministic
        fallbacks, so an outage never changes the row's definition or its rotation history.
        """
        if not self.configured or row_mode not in AI_ROW_MODES:
            return slot
        if settings.get("rotate_names") is False:
            self._note(f"{slot.key}: keeps one name (rotate_names off), so the AI does not re-theme it")
            return slot
        try:
            constraints = shelf_constraints(slot.media_type, settings)
        except (TypeError, ValueError) as error:     # a setting the planner cannot express: keep the shelf as built
            self._note(f"{slot.key}: standard discovery ({error})")
            return slot
        if constraints is None:
            self._note(f"{slot.key}: rating ceiling below every theme mode's floor; standard discovery")
            return slot
        instruction = " ".join(str(settings.get("instruction") or "").split()) or None
        if instruction and instruction == " ".join(str(group_instruction or "").split()):
            instruction = None          # inherited from the group: sent once, as the group instruction
        guided = constraints.restricts_content or tuple(constraints.modes) != MODES
        recipes = slot.recipes or tuple(RecipeChoice(r) for r in DEFAULT_FALLBACK[slot.media_type])
        return replace(slot, recipes=recipes, mode="guided" if guided else "dynamic", instruction=instruction,
                       constraints=constraints if guided else None, fixed_theme=False)

    def group(self, spec: GroupSpec, settings: Mapping[str, Any]) -> GroupSpec:
        """Group instruction and discovery level for a group holding planner-controlled shelves."""
        if not self.configured or not any(s.mode in CONTROLLED for s in spec.slots):
            return spec
        instruction = " ".join(str(settings.get("instruction") or "").split()) or None
        balance = settings.get("balance")
        discovery = None if balance is None else max(0.0, min(1.0, float(balance) / 100))
        return replace(spec, instruction=instruction, discovery=discovery)

    def attach(self, config: EngineConfig) -> EngineConfig:
        """The engine config with this runtime's AI settings (unchanged when standard/invalid)."""
        return replace(config, ai=self.ai) if self.configured else config

    # ---------------------------------------------------------------- planner and engines

    def planner(self, store: DiscoveryStore, config: EngineConfig, *, online: bool, tmdb_online: bool,
                purpose: str = "rotation") -> ThemePlanner | None:
        """One planner per (store, profile, seed, purpose), shared by every engine of a run so all batches of
        a group read the same plan. Draft plans stay in memory; rotation plans are stored and immutable."""
        if purpose not in PURPOSES:
            raise ValueError(f"purpose must be one of {PURPOSES}")
        if not self.configured:
            return None
        key = (config.profile, config.seed, purpose)
        known = self._planners.setdefault(store, {})
        planner = known.get(key)
        if planner is not None and (planner.client is not None or not online):
            return planner
        client, label = build_client(self.ai, self.clock, online=online, transport=self._transport,
                                     allow_mock=False, tmdb_online=tmdb_online, secret=self._secret)
        ai_store = AIStore(store)
        planner = ThemePlanner(self.ai, profile=config.profile, seed=config.seed,
                               plans=MemoryPlans() if purpose == "draft" else ai_store, cache=ai_store,
                               ledger=ai_store, clock=self.clock, client=client,
                               purpose="preview" if purpose == "draft" else "live",
                               namespace="preview" if purpose == "draft" else "live",
                               transport_label=label if client is not None else self.ai.transport)
        if key in known and purpose == "draft":
            planner.plans = known[key].plans          # keep draft plans across an offline -> online switch
        known[key] = planner
        self._update(label, client, ai_store, purpose)
        return planner

    def engine(self, config: EngineConfig, store: DiscoveryStore, *, online_client=None, signals=None,
               purpose: str = "rotation", clock: Clock | None = None) -> DiscoveryEngine:
        config = self.attach(config)
        planner = self.planner(store, config, online=online_client is not None, tmdb_online=online_client is not None,
                               purpose=purpose)
        return DiscoveryEngine(config, store, online_client=online_client, signals=signals,
                               clock=clock or (online_client.clock if online_client else self.clock), planner=planner)

    def plan(self, config: EngineConfig, store: DiscoveryStore, group: str, generation: int, *, online_client=None,
             signals=None, simulated=None, purpose: str = "rotation", cancel=None) -> dict[str, Any]:
        """Plan one group once, over all of its planner-controlled shelves, before any batch runs.

        Engines built afterwards with :meth:`engine` (same store and purpose) read this plan, whichever
        batch a shelf lands in. Never raises provider errors; returns the outcome as JSON."""
        if not self.configured:
            return {"group": group, "generation": generation, "status": "standard"}
        engine = self.engine(config, store, online_client=online_client, signals=signals, purpose=purpose)
        if not self.status.active:
            stored = engine.planner.stored(group, generation) if engine.planner else None
            return {"group": group, "generation": generation, "status": "stored" if stored else "fallback",
                    "reason": self.status.reason}
        outcome = engine.plan(group, generation, simulated=simulated, cancel=cancel)
        self._update_spend(AIStore(store))
        return outcome.to_json() if outcome is not None else {"group": group, "generation": generation,
                                                              "status": "none"}

    # ---------------------------------------------------------------- status

    def _note(self, text: str) -> None:
        if text not in self.status.notes:
            self.status.notes.append(text)

    def _update(self, label: str, client, ledger: AIStore, purpose: str) -> None:
        s = self.status
        if client is None:
            s.state, s.active, s.simulated, s.code = INACTIVE, False, False, label
            s.reason = _REASONS.get(label, "Live AI calls are not available; shelves use standard discovery.")
            return
        s.simulated = label in ("injected", "mock")
        headroom, why = self._headroom(ledger, purpose)
        if not headroom:
            s.state, s.active, s.code, s.reason = OVER_BUDGET, False, "budget", why
            return
        s.state, s.active, s.code = ACTIVE, True, label
        s.reason = "Simulated AI (test transport)." if s.simulated else "AI theme planning is active."

    def _update_spend(self, ledger: AIStore) -> None:
        now = self.clock.time()
        self.status.spend = {"day_usd": round(ledger.spend(now, period="day").usd, 6),
                             "month_usd": round(ledger.spend(now, period="month").usd, 6)}

    def _headroom(self, ledger: AIStore, purpose: str) -> tuple[bool, str]:
        b, now = self.ai.budget, self.clock.time()
        day, month = ledger.spend(now, period="day"), ledger.spend(now, period="month")
        self._update_spend(ledger)
        out_tokens = max((m.max_output_tokens or b.max_output_tokens) for m in self.ai.models)
        worst = min(b.per_request_usd, max(m.cost(b.max_input_tokens, out_tokens) for m in self.ai.models))
        if day.requests >= b.requests_per_day:
            return False, "Today's AI request limit is reached; shelves use standard discovery until tomorrow (UTC)."
        if month.usd + worst > b.monthly_usd:
            return False, f"This month's AI budget (${b.monthly_usd:.2f}) is used; shelves use standard discovery."
        if day.usd + worst > b.daily_usd:
            return False, f"Today's AI budget (${b.daily_usd:.2f}) is used; shelves use standard discovery."
        if purpose == "draft" and ledger.spend(now, period="day", purpose="preview").usd + worst > b.preview_daily_usd:
            return False, f"Today's preview AI budget (${b.preview_daily_usd:.2f}) is used."
        return True, ""


def keyword_name(value: Any) -> str:
    """A shelf keyword as the planner sees it: the name only. The dashboard stores keyword cards
    (``{"id": <TMDB keyword id>, "name": ...}``); ids never reach the AI, and the engine resolves the
    name again by exact TMDB search when the theme is built."""
    if isinstance(value, Mapping):
        value = value.get("name")
    if not isinstance(value, str) or not value.strip():
        raise ValueError("a shelf keyword has no name")
    return value


def shelf_constraints(media_type: MediaType, settings: Mapping[str, Any]) -> Constraints | None:
    """Planner constraints from a dashboard shelf's settings (genre ids, names for keywords).

    genres (any of) → genres_all (one) or genres_any (several); exclude_genres → genres_none;
    keywords (cards or names; names only are kept), language, country, year_from/year_to as they are; rating_max removes theme modes whose
    rating floor reaches it. None when no theme mode fits under the rating ceiling."""
    known = vocab.genre_names(media_type)
    genres = tuple(sorted({int(g) for g in settings.get("genres") or () if int(g) in known}))
    excluded = tuple(sorted({int(g) for g in settings.get("exclude_genres") or () if int(g) in known}))
    named = {"keywords_any": [keyword_name(k) for k in settings.get("keywords") or ()],
             "language": settings.get("language") or None, "country": settings.get("country") or None,
             "year_from": settings.get("year_from"), "year_to": settings.get("year_to")}
    from datetime import date
    base = parse_constraints({k: v for k, v in named.items() if v not in (None, [], "")}, media_type, date.today())
    modes = MODES
    if settings.get("rating_max") is not None:
        index = 0 if media_type is MediaType.MOVIE else 1
        modes = tuple(m for m in MODES if _RATING_MIN[m][index] < float(settings["rating_max"]))
        if not modes:
            return None
    return replace(base, genres_all=genres if len(genres) == 1 else (), genres_any=genres if len(genres) > 1 else (),
                   genres_none=tuple(g for g in excluded if g not in genres), modes=modes)
