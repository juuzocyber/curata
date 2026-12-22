"""Theme planner orchestration.

``ensure(group, generation)`` runs only inside ``DiscoveryEngine.refresh()`` (or a preview).
It never raises provider errors: when anything goes wrong the group simply has no plan and
its planner-controlled rows use their deterministic fallbacks. ``themes()`` is the offline
read used by ``generate()``.

Order of operations for one (group, generation):

1. a stored plan exists        -> use it (plans are immutable once written)
2. AI disabled / no live client -> fallback
3. build the minimized prompt; digest the exact request body
4. cached response for digest  -> validate it (no call, no cost)
5. budget admits the attempt   -> reserve worst-case cost in the ledger, call, settle actual cost
6. validate every theme; drop repeats of recent themes and homepage titles
7. at least one valid theme    -> persist the plan; otherwise try the next model, then fallback
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Mapping, Sequence

from ..model import MediaType, variant_key
from ..net import CancelToken, Clock
from ..recipes import get_recipe
from ..signals import PreferenceSignals
from .config import AIConfig, ModelSpec, provider_policy
from .openrouter import AIError, AIInvalidOutput, AINoRoute, AIRejected, Completion, OpenRouterClient, extract_json
from .prompt import PROMPT_VERSION, PROMPT_VERSION_LIBRARY, BuiltPrompt, PlanRequest, PromptTooLarge, RowRequest, build_prompt
from .privacy import PrivateTitles, history_seeded, public_shelf_name
from .store import AIStore, MemoryPlans
from .themes import Constraints, ThemeContext, ThemeRejected, expand_compact, generic_requested, validate_theme

CONTROLLED = ("guided", "dynamic")
PLAN_VERSION = 1


class BudgetRefused(Exception):
    pass


@dataclass(frozen=True, slots=True)
class PlanContext:
    today: date
    signals: PreferenceSignals
    homepage: tuple[tuple[str, str], ...] = ()      # (type, title) of rows outside this request
    recent_themes: tuple[str, ...] = ()             # titles recently shown by this group's planner rows
    recent_identities: frozenset[str] = frozenset()  # theme identities recently used in this group
    homepage_facets: frozenset[tuple[str, frozenset[str]]] = frozenset()  # (type, facets) of other visible rows
    theme_context: Mapping[str, Any] | None = None   # Agent 1's aggregate TrackerSignals.theme_context()
    library: bool = False                            # P12.2: a discovery library is active ("describe" offered)
    private_titles: PrivateTitles | None = None
    public_homepage: tuple[tuple[str, str], ...] | None = None
    public_recent_themes: tuple[str, ...] | None = None

    def request(self, rows, group_instruction, group_discovery, themes_per_row) -> PlanRequest:
        return PlanRequest(self.today, rows, group_instruction, group_discovery,
                           self.homepage if self.public_homepage is None else self.public_homepage,
                           self.recent_themes if self.public_recent_themes is None else self.public_recent_themes,
                           self.signals, themes_per_row, self.theme_context, self.library, self.private_titles)


@dataclass(slots=True)
class PlanOutcome:
    group: str
    generation: int
    status: str                 # none | stored | planned | cached | fallback | disabled
    reason: str = ""
    model: str | None = None
    cost_usd: float = 0.0
    calls: int = 0
    themes: int = 0
    rejected: int = 0
    themes_proposed: int = 0

    def to_json(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.__slots__}


def theme_identity(recipe_id: str, params: Mapping[str, Any], media_type: MediaType) -> str:
    """What makes two themes "the same" for repetition checks: ignores title, discovery, relax."""
    base = {k: v for k, v in params.items() if k not in ("title", "discovery", "relax", "reason")}
    return media_type.value + ":" + variant_key(recipe_id, base)


def request_digest(body: Mapping[str, Any]) -> str:
    return hashlib.sha256((PROMPT_VERSION + json.dumps(body, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()


def _seed(*parts: Any) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8], 16) & 0x7FFFFFFF


class ThemePlanner:
    def __init__(self, ai: AIConfig, *, profile: str, seed: str, plans: AIStore | MemoryPlans, cache: AIStore | None,
                 ledger: AIStore | None, clock: Clock, client: OpenRouterClient | None = None,
                 purpose: str = "live", namespace: str = "live", transport_label: str | None = None,
                 hard_cap_usd: float | None = None) -> None:
        self.ai = ai
        self.profile = profile
        self.seed = seed
        self.plans = plans
        self.cache = cache
        self.ledger = ledger
        self.clock = clock
        self.client = client
        self.purpose = purpose
        self.namespace = namespace
        self.source = transport_label or ai.transport
        self.calls = 0
        self.stopped: str | None = None
        self.requests: list[dict[str, Any]] = []     # exact bodies sent (for previews and audits)
        self.call_log: list[dict[str, Any]] = []     # one entry per attempt: model, outcome, cost, latency
        self.hard_cap_usd = hard_cap_usd             # lifetime cap for this ledger purpose (P4.2 validation)
        self.research_cap: tuple[tuple[str, ...], float] | None = None   # (purpose prefixes, cumulative USD cap)
        self.failures: list[dict[str, Any]] = []     # billed but unusable outputs, for diagnosis
        self._proposed = 0

    # ---- offline reads

    def stored(self, group: str, generation: int) -> dict[str, Any] | None:
        return self.plans.plan_get(self.profile, group, generation)

    def themes(self, group: str, generation: int, row_key: str) -> list[dict[str, Any]]:
        plan = self.stored(group, generation)
        return list((plan or {}).get("rows", {}).get(row_key, ()))

    def history(self, group: str, before: int, limit: int) -> list[dict[str, Any]]:
        return self.plans.plan_history(self.profile, group, before, limit)

    @staticmethod
    def public_title(plan: Mapping[str, Any], theme: Mapping[str, Any]) -> str | None:
        if plan.get("prompt_version") in (PROMPT_VERSION, PROMPT_VERSION_LIBRARY) and theme.get("title_source") == "ai":
            return theme.get("title")
        return None

    def new_run(self) -> None:
        self.calls, self.stopped = 0, None

    # ---- planning (online)

    def ensure(self, group: str, generation: int, rows: Sequence[tuple[str, RowRequest]], ctx: PlanContext, *,
               group_instruction: str | None = None, group_discovery: float = 0.5,
               cancel: CancelToken | None = None) -> PlanOutcome:
        """``rows`` pairs each planner-controlled row key with its request (opaque ref inside)."""
        if not rows:
            return PlanOutcome(group, generation, "none")
        if self.stored(group, generation) is not None:
            return PlanOutcome(group, generation, "stored")
        if not self.ai.enabled:
            return PlanOutcome(group, generation, "disabled")
        if self.client is None:
            return PlanOutcome(group, generation, "fallback", "live AI calls are not enabled")
        if self.stopped:
            return PlanOutcome(group, generation, "fallback", self.stopped)
        base = ctx.request(tuple(r for _, r in rows), group_instruction, group_discovery, self.ai.themes_per_row)
        by_ref = {r.ref: (key, r) for key, r in rows}
        outcome = PlanOutcome(group, generation, "fallback")
        reasons: list[str] = []
        for model in self.ai.models:
            tries = 0
            per_row, style = self.ai.themes_per_row, model.schema
            shrunk = flattened = False
            while tries < 2:   # one extra try per model when the output is unusable
                if cancel is not None:
                    cancel.raise_if_cancelled()
                request = replace(base, themes_per_row=per_row)
                try:
                    built = build_prompt(request, self.ai.privacy, structured=model.structured_outputs,
                                         schema_style=style,
                                         max_input_tokens=min(self.ai.budget.max_input_tokens,
                                                              model.context_tokens - self.ai.budget.max_output_tokens))
                except PromptTooLarge as error:
                    reasons.append(f"{model.id}: {error}")
                    break
                body = self._body(model, built, _seed(self.seed, self.profile, group, generation, tries))
                digest = request_digest(body)
                content = self.cache.cache_get(self.namespace, digest, self.clock.time()) if self.cache else None
                cached = content is not None
                if not cached:
                    try:
                        completion = self._call(model, body, built, digest, outcome, cancel)
                    except BudgetRefused as error:
                        outcome.reason = "; ".join(reasons + [f"budget: {error}"])
                        return outcome
                    except AINoRoute:
                        reasons.append(f"{model.id}: no eligible zero-data-retention route")
                        break
                    except AIInvalidOutput as error:
                        reasons.append(f"{model.id}: {error}")
                        if "truncated" in str(error):
                            if not shrunk and per_row > 1:
                                per_row, shrunk = 1, True     # changed request: one theme per row
                                continue
                            break      # an identical request truncates again (OpenRouter docs): next model
                        tries += 1
                        continue
                    except AIRejected as error:
                        reasons.append(f"{model.id}: {type(error).__name__}")
                        self._failure(model, "rejected", None, {"schema": style, "detail": getattr(error, "detail", "")})
                        if model.structured_outputs and style == "compact" and not flattened:
                            style, flattened = "flat", True   # provider may not support anyOf: flat schema once
                            continue
                        break
                    except AIError as error:
                        reasons.append(f"{model.id}: {type(error).__name__}")
                        if error.stop_run:
                            self.stopped = f"stopped: {type(error).__name__}"
                            outcome.reason = "; ".join(reasons)
                            return outcome
                        break   # transient errors were already retried by the client: next model
                    content = completion.content
                tries += 1
                try:
                    parsed = extract_json(content)
                except AIInvalidOutput:
                    reasons.append(f"{model.id}: content is not JSON")
                    self._failure(model, "not_json", content)
                    continue
                plan, rejected = self._validate(parsed, by_ref, built, ctx)
                outcome.rejected += len(rejected)
                outcome.themes_proposed += self._proposed
                if not any(plan.values()):
                    reasons.append(f"{model.id}: no valid themes ({len(rejected)} rejected)")
                    self._failure(model, "no_valid_themes", content, rejected[:10])
                    continue
                repaired = []
                if self.ai.repair and not all(plan.values()):
                    try:
                        repaired = self._repair(model, base, by_ref, ctx, plan, rejected, style,
                                                outcome, group, generation, cancel)
                    except BudgetRefused as error:
                        reasons.append(f"repair skipped: {error}")
                if not cached and self.cache:
                    self.cache.cache_put(self.namespace, digest, model.id, content, self.clock.time(),
                                         self.ai.cache_days * 86400.0)
                record = {"version": PLAN_VERSION, "source": self.source, "model": model.id, "digest": digest,
                          "prompt_version": built.version, "created_at": self.clock.time(), "cached": cached,
                          "cost_usd": round(outcome.cost_usd, 6), "trimmed": built.trimmed, "rows": plan,
                          "rejected": rejected[:40], "zdr": True, "proposed": outcome.themes_proposed,
                          "schema": style, "themes_per_row": per_row, "repaired_rows": repaired}
                self.plans.plan_put(self.profile, group, generation, record, self.clock.time())
                outcome.status, outcome.model = ("cached" if cached else "planned"), model.id
                outcome.themes = sum(len(v) for v in plan.values())
                outcome.reason = "; ".join(reasons)
                return outcome
        outcome.reason = "; ".join(reasons) or "no model produced a usable plan"
        return outcome

    def dry_request(self, group: str, generation: int, rows: Sequence[tuple[str, RowRequest]], ctx: PlanContext, *,
                    group_instruction: str | None = None, group_discovery: float = 0.5) -> dict[str, Any]:
        """The exact body the first model would receive, plus estimates. Sends nothing."""
        model = self.ai.models[0]
        request = ctx.request(tuple(r for _, r in rows), group_instruction, group_discovery, self.ai.themes_per_row)
        built = build_prompt(request, self.ai.privacy, structured=model.structured_outputs,
                             max_input_tokens=min(self.ai.budget.max_input_tokens,
                                                  model.context_tokens - self.ai.budget.max_output_tokens))
        body = self._body(model, built, _seed(self.seed, self.profile, group, generation, 0))
        return {"body": body, "row_refs": {r.ref: key for key, r in rows}, "estimated_prompt_tokens": built.estimated_tokens,
                "worst_case_usd": round(model.cost(built.estimated_tokens, self.ai.budget.max_output_tokens), 6),
                "trimmed": built.trimmed, "digest": request_digest(body)}

    def _body(self, model: ModelSpec, built: BuiltPrompt, seed: int) -> dict[str, Any]:
        response_format = ({"type": "json_schema", "json_schema": {"name": "catalog_theme_plan", "strict": True,
                                                                    "schema": built.schema}}
                           if model.structured_outputs else {"type": "json_object"})
        body = {"model": model.id, "messages": built.messages, "max_completion_tokens": self._max_out(model),
                "temperature": self.ai.temperature, "seed": seed, "response_format": response_format,
                "provider": provider_policy(model)}
        body.update(model.extra or {})     # e.g. {"reasoning": {"effort": "minimal"}} (allowlisted in config)
        for key in model.omit:             # unsupported by every endpoint: would make require_parameters unroutable
            body.pop(key, None)
        return body

    def _repair(self, model: ModelSpec, base: PlanRequest, by_ref, ctx: PlanContext, plan: dict, rejected: list,
                style: str, outcome: PlanOutcome, group: str, generation: int,
                cancel: CancelToken | None) -> list[str]:
        """One follow-up request for the rows left empty; the themes already chosen count as taken."""
        missing = {ref: pair for ref, pair in by_ref.items() if not plan.get(pair[0])}
        private = base.private_titles or PrivateTitles(base.signals)
        taken = []
        for key, row in by_ref.values():
            for theme in plan.get(key, ()):
                name = public_shelf_name(theme["recipe"], theme["params"], row.media_type, ctx.today, private,
                                         editorial_title=theme["title"] if theme["title_source"] == "ai" else None,
                                         current_description=True)
                if name:
                    taken.append((row.media_type.value, name))
        request = replace(base, rows=tuple(pair[1] for pair in missing.values()), homepage=base.homepage + tuple(taken))
        try:
            built = build_prompt(request, self.ai.privacy, structured=model.structured_outputs, schema_style=style,
                                 max_input_tokens=min(self.ai.budget.max_input_tokens,
                                                      model.context_tokens - self.ai.budget.max_output_tokens))
        except PromptTooLarge:
            return []
        body = self._body(model, built, _seed(self.seed, self.profile, group, generation, "repair"))
        digest = request_digest(body)
        content = self.cache.cache_get(self.namespace, digest, self.clock.time()) if self.cache else None
        if content is None:
            try:
                content = self._call(model, body, built, digest, outcome, cancel).content
            except AIError:
                return []
            if self.cache:
                self.cache.cache_put(self.namespace, digest, model.id, content, self.clock.time(),
                                     self.ai.cache_days * 86400.0)
        try:
            parsed = extract_json(content)
        except AIInvalidOutput:
            return []
        sub_plan, sub_rejected = self._validate(parsed, missing, built, ctx)
        outcome.rejected += len(sub_rejected)
        outcome.themes_proposed += self._proposed
        rejected += sub_rejected
        filled = [key for key, themes in sub_plan.items() if themes]
        for key in filled:
            plan[key] = sub_plan[key]
        return filled

    def _max_out(self, model: ModelSpec) -> int:
        return model.max_output_tokens or self.ai.budget.max_output_tokens

    def _failure(self, model: ModelSpec, kind: str, content: str | None, detail: Any = None) -> None:
        self.failures.append({"model": model.id, "kind": kind, "content": (content or "")[:6000], "detail": detail})

    def _admit(self, reserve: float) -> None:
        b, now = self.ai.budget, self.clock.time()
        if self.calls >= b.requests_per_refresh:
            raise BudgetRefused("requests_per_refresh reached")
        if reserve > b.per_request_usd:
            raise BudgetRefused(f"worst case ${reserve:.4f} exceeds per_request_usd ${b.per_request_usd}")
        if self.ledger is None:
            raise BudgetRefused("no ledger")
        day, month = self.ledger.spend(now, period="day"), self.ledger.spend(now, period="month")
        if day.requests >= b.requests_per_day:
            raise BudgetRefused("requests_per_day reached")
        if day.usd + reserve > b.daily_usd:
            raise BudgetRefused("daily_usd would be exceeded")
        if month.usd + reserve > b.monthly_usd:
            raise BudgetRefused("monthly_usd would be exceeded")
        if self.purpose == "preview":
            if self.ledger.spend(now, period="day", purpose="preview").usd + reserve > b.preview_daily_usd:
                raise BudgetRefused("preview_daily_usd would be exceeded")
        if self.research_cap is not None:
            prefixes, cap = self.research_cap
            spent = self.ledger.spend_total_prefixes(prefixes)
            if spent + reserve > cap:
                raise BudgetRefused(f"research cap ${cap:.2f} (spent or reserved ${spent:.4f} across stages, "
                                    f"next call up to ${reserve:.4f})")
        if self.hard_cap_usd is not None:
            spent = self.ledger.spend_total(self.purpose)
            if spent + reserve > self.hard_cap_usd:
                raise BudgetRefused(f"hard cap ${self.hard_cap_usd:.2f} (spent or reserved ${spent:.4f}, "
                                    f"next call up to ${reserve:.4f})")

    def _call(self, model: ModelSpec, body: dict[str, Any], built: BuiltPrompt, digest: str, outcome: PlanOutcome,
              cancel: CancelToken | None) -> Completion:
        reserve = model.cost(built.estimated_tokens, self._max_out(model))
        entries: list[int] = []

        def admit(attempt: int) -> None:
            self._admit(reserve)
            entries.append(self.ledger.reserve(self.clock.time(), self.purpose, model.id, reserve, digest[:16]))
            self.calls += 1
            outcome.calls += 1

        self.client.before_attempt = admit
        self.requests.append(body)
        completion: Completion | None = None
        failure: Exception | None = None
        try:
            completion = self.client.complete(body, cancel)
            return completion
        except Exception as error:   # settled below, then re-raised
            failure = error
            completion = getattr(error, "completion", None)
            raise
        finally:
            self.client.before_attempt = None
            attempts = completion.attempts if completion and completion.attempts else getattr(failure, "attempts", [])
            for index, entry in enumerate(entries):
                info = attempts[index] if index < len(attempts) else {"outcome": "refused", "billable": False}
                last = index == len(entries) - 1
                log = {"model": model.id, "outcome": str(info.get("outcome")), "seconds": info.get("seconds"),
                       "zdr": bool(body.get("provider", {}).get("zdr")), "reserved_usd": reserve, "cost_usd": 0.0,
                       "prompt_tokens": 0, "completion_tokens": 0}
                self.call_log.append(log)
                if completion is not None and last:
                    cost = completion.cost_usd if completion.cost_usd is not None else \
                        model.cost(completion.prompt_tokens, completion.completion_tokens)
                    self.ledger.settle(entry, "ok" if failure is None else type(failure).__name__, cost,
                                       completion.prompt_tokens, completion.completion_tokens)
                    outcome.cost_usd += cost
                    log.update(cost_usd=cost, prompt_tokens=completion.prompt_tokens,
                               completion_tokens=completion.completion_tokens, reported_cost=completion.cost_usd,
                               reasoning_tokens=completion.reasoning_tokens, finish=completion.finish_reason)
                    if failure is not None:
                        self._failure(model, type(failure).__name__, completion.content,
                                      {"finish": completion.finish_reason, "tokens": completion.completion_tokens})
                    if cost > max(reserve * 1.5, 0.0005):
                        self.stopped = f"stopped: price drift (${cost:.4f} > reserved ${reserve:.4f})"
                elif info.get("billable"):
                    self.ledger.settle(entry, str(info["outcome"]), reserve)   # unknown outcome: assume charged
                    outcome.cost_usd += reserve
                    log["cost_usd"] = reserve
                else:
                    self.ledger.settle(entry, str(info.get("outcome")), 0.0)

    def _validate(self, parsed: Any, by_ref: Mapping[str, tuple[str, RowRequest]], built: BuiltPrompt,
                  ctx: PlanContext) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
        plan: dict[str, list[dict[str, Any]]] = {key: [] for key, _ in by_ref.values()}
        rejected: list[dict[str, Any]] = []
        self._proposed = 0
        entries = parsed.get("rows") if isinstance(parsed, dict) else None
        if not isinstance(entries, list):
            return plan, [{"row": None, "reasons": ["response has no rows list"]}]
        taken_titles = {t.casefold() for _, t in ctx.homepage} | {t.casefold() for t in ctx.recent_themes}
        private = ctx.private_titles or PrivateTitles(ctx.signals)
        seen: dict[str, set[str]] = {}
        for entry in entries[: len(by_ref) * 2]:
            ref = entry.get("row") if isinstance(entry, dict) else None
            if ref not in by_ref:
                rejected.append({"row": None, "reasons": [f"unknown row ref {str(ref)[:12]!r}"]})
                continue
            key, row = by_ref[ref]
            themes = entry.get("themes") if isinstance(entry.get("themes"), list) else []
            theme_ctx = ThemeContext(row.media_type, ctx.today, row.constraints, ctx.signals, row.discovery,
                                     built.title_refs, self.ai.title_policy, row.generic_allowed, ctx.library)
            for raw in themes[: self.ai.themes_per_row]:
                self._proposed += 1
                if len(plan[key]) >= self.ai.themes_per_row:
                    break
                try:
                    theme = validate_theme(expand_compact(raw, ctx.today), theme_ctx)
                except ThemeRejected as error:
                    rejected.append({"row": key, "reasons": error.reasons[:5]})
                    continue
                if history_seeded(theme.recipe_id, theme.params, private):
                    rejected.append({"row": key, "reasons": ["history-derived seeds are ranked locally"]})
                    continue
                identity = theme_identity(theme.recipe_id, theme.params, row.media_type)
                if identity in ctx.recent_identities or identity in seen.setdefault(key, set()):
                    rejected.append({"row": key, "reasons": ["repeats a recent or sibling theme"]})
                    continue
                if theme.title and theme.title.casefold() in taken_titles:
                    rejected.append({"row": key, "reasons": ["title already on the homepage or shown recently"]})
                    continue
                facets = get_recipe(theme.recipe_id).facets(theme.params, row.media_type)
                if (row.media_type.value, facets) in ctx.homepage_facets:
                    rejected.append({"row": key, "reasons": ["same theme facets as another row on the homepage"]})
                    continue
                seen[key].add(identity)
                plan[key].append({"recipe": theme.recipe_id, "params": theme.params, "title": theme.title,
                                  "title_source": theme.title_source, "rationale": theme.rationale,
                                  "notes": list(theme.notes)})
        return plan, rejected


def row_requests(slots: Sequence[Any], group_discovery: float, today: date, group_instruction: str | None = None,
                 generic_policy: str = "requested") -> list[tuple[str, RowRequest]]:
    """Opaque refs (row1..) in slot order for every planner-controlled slot.

    ``generic_policy`` "requested": generic library themes only when the group or row instruction asks for
    them; "allow": no restriction."""
    out = []
    for slot in slots:
        if slot.mode not in CONTROLLED:
            continue
        allowed = None if generic_policy == "allow" else generic_requested(group_instruction, slot.instruction)
        out.append((slot.key, RowRequest(f"row{len(out) + 1}", slot.media_type, slot.mode, slot.instruction,
                                         slot.constraints or Constraints(),
                                         slot.discovery if slot.discovery is not None else group_discovery,
                                         allowed)))
    return out
