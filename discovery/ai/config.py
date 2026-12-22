"""AI planner configuration (the ``ai`` object of a discovery profile JSON).

Disabled unless ``enabled`` is true. Live OpenRouter calls additionally need
``transport: "openrouter"``, the environment variable ``CATALOG_DISCOVERY_AI_LIVE=1``
and a credential (see :mod:`discovery.credentials`). Every model must declare its prices,
otherwise the cost of a call could not be bounded and the configuration is rejected.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Mapping

from .presets import PresetError, preset_models

LIVE_ENV = "CATALOG_DISCOVERY_AI_LIVE"
TRANSPORTS = ("mock", "openrouter")
PRIVACY_LEVELS = ("minimal", "aggregate", "titles")
TITLE_POLICIES = ("validated", "generated")


class AIConfigError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ModelSpec:
    id: str                              # OpenRouter model slug, e.g. "openai/gpt-4o-mini"
    prompt_usd_per_mtok: float           # USD per million prompt tokens (from the models page)
    completion_usd_per_mtok: float
    structured_outputs: bool = True      # send response_format json_schema (else json_object)
    context_tokens: int = 32_000
    zdr: bool | str | None = None        # legacy setting or route availability hint, never a routing override
    schema: str = "compact"              # compact (anyOf per strategy) | flat (one nullable object)
    extra: Mapping[str, Any] | None = None   # allowlisted extra body fields, e.g. {"reasoning": {"effort": "minimal"}}
    max_output_tokens: int | None = None  # per-model output allowance (reasoning models); else budget.max_output_tokens
    omit: tuple[str, ...] = ()            # body fields this model's endpoints do not support (e.g. seed, temperature)

    def cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        return (prompt_tokens * self.prompt_usd_per_mtok + completion_tokens * self.completion_usd_per_mtok) / 1e6


def provider_policy(model: ModelSpec) -> dict[str, Any]:
    return {"require_parameters": True, "data_collection": "deny", "zdr": True,
            "max_price": {"prompt": model.prompt_usd_per_mtok, "completion": model.completion_usd_per_mtok}}


@dataclass(frozen=True, slots=True)
class BudgetConfig:
    max_output_tokens: int = 900         # hard cap sent with every request (compact schema: ~450 typical)
    max_input_tokens: int = 6000         # prompt is trimmed, then refused, above this estimate
    per_request_usd: float = 0.02        # worst-case pre-flight estimate must fit
    daily_usd: float = 0.20              # all purposes, UTC day
    monthly_usd: float = 2.00            # all purposes, UTC month
    preview_daily_usd: float = 0.05      # previews only (also counted in daily/monthly)
    requests_per_refresh: int = 8        # calls (incl. retries) per refresh or preview run
    requests_per_day: int = 40


@dataclass(frozen=True, slots=True)
class PrivacyConfig:
    level: str = "aggregate"             # minimal | aggregate | titles (see docs/AI_PLANNER.md)
    max_titles: int = 5                  # retained for reading legacy configurations
    send_instructions: bool = True       # owner-written group/row instructions
    data_collection: str = "deny"        # OpenRouter provider.data_collection
    zdr: bool = True                     # required for every attempt, including model fallback

    @property
    def effective_level(self) -> str:
        """The level requests are built with (the P12 ceiling applied)."""
        return "aggregate" if self.level == "titles" else self.level


@dataclass(frozen=True, slots=True)
class AIConfig:
    enabled: bool = False
    transport: str = "mock"
    models: tuple[ModelSpec, ...] = ()
    temperature: float = 0.7
    timeout_seconds: float = 45.0
    themes_per_row: int = 2
    generic_themes: str = "requested"    # requested: generic library themes only when instructions ask; allow
    repair: bool = True                  # one follow-up call for rows left without a valid theme
    history_generations: int = 6
    cache_days: int = 30
    title_policy: str = "validated"      # validated: AI titles that pass the checker; generated: never
    # Owner confirmation that combining live AI planning with TMDB retrieval is acceptable under TMDB's
    # terms (AI_PLANNER.md §8). Until true, a live OpenRouter client is never built for an engine that
    # also retrieves from TMDB; the P4.2 validation harness runs without any TMDB access.
    tmdb_permission_confirmed: bool = False
    preset: str | None = None            # economy | balanced | custom (presets.py); None: explicit models
    budget: BudgetConfig = field(default_factory=BudgetConfig)
    privacy: PrivacyConfig = field(default_factory=PrivacyConfig)

    def live_allowed(self) -> bool:
        return self.enabled and self.transport == "openrouter" and os.environ.get(LIVE_ENV) == "1"


EXTRA_KEYS = ("reasoning", "verbosity", "top_p")
OMITTABLE = ("seed", "temperature")


def _choice(data: Mapping[str, Any], name: str, allowed, default):
    value = data.get(name, default)
    if value not in allowed:
        raise AIConfigError(f"ai.{name} must be one of {allowed}")
    return value


def _number(data: Mapping[str, Any], name: str, default, low=0.0, high=None):
    value = data.get(name, default)
    try:
        value = type(default)(value)
    except (TypeError, ValueError):
        raise AIConfigError(f"ai.{name} must be a number") from None
    if value < low or (high is not None and value > high):
        raise AIConfigError(f"ai.{name} is out of range")
    return value


def parse_ai_config(data: Mapping[str, Any] | None) -> AIConfig | None:
    if not data:
        return None
    transport = str(data.get("transport", "mock"))
    if transport not in TRANSPORTS:
        raise AIConfigError(f"ai.transport must be one of {TRANSPORTS}")
    raw_models = data.get("models", ())
    preset = data.get("preset")
    if preset is not None:
        if raw_models:
            raise AIConfigError("ai: give either preset or models, not both")
        try:
            raw_models = preset_models(str(preset), data.get("custom_model"), fallback=data.get("fallback", True) is not False)
        except PresetError as error:
            raise AIConfigError(str(error)) from None
    models = []
    for raw in raw_models:
        try:
            extra = {k: v for k, v in (raw.get("extra") or {}).items() if k in EXTRA_KEYS}
            spec = ModelSpec(str(raw["id"]), float(raw["prompt_usd_per_mtok"]), float(raw["completion_usd_per_mtok"]),
                             bool(raw.get("structured_outputs", True)), int(raw.get("context_tokens", 32_000)),
                             raw.get("zdr"), str(raw.get("schema", "compact")), extra or None,
                             int(raw["max_output_tokens"]) if raw.get("max_output_tokens") else None,
                             tuple(k for k in raw.get("omit", ()) if k in OMITTABLE))
        except (KeyError, TypeError, ValueError):
            raise AIConfigError("each ai.models entry needs id, prompt_usd_per_mtok and completion_usd_per_mtok") from None
        if spec.prompt_usd_per_mtok < 0 or spec.completion_usd_per_mtok < 0 or "/" not in spec.id:
            raise AIConfigError(f"invalid model entry {spec.id!r}")
        models.append(spec)
    enabled = bool(data.get("enabled", False))
    if enabled and not models:
        raise AIConfigError("ai.enabled needs at least one priced model in ai.models")
    b, p = data.get("budget") or {}, data.get("privacy") or {}
    budget = BudgetConfig(**{k: _number(b, k, getattr(BudgetConfig(), k)) for k in BudgetConfig.__slots__ if k in b})
    if budget.max_output_tokens < 200 or budget.max_input_tokens < 1000:
        raise AIConfigError("ai.budget token caps are too small for a plan")
    level = str(p.get("level", "aggregate"))
    if level not in PRIVACY_LEVELS:
        raise AIConfigError(f"ai.privacy.level must be one of {PRIVACY_LEVELS}")
    collection = str(p.get("data_collection", "deny"))
    if collection not in ("deny", "allow"):
        raise AIConfigError("ai.privacy.data_collection must be deny or allow")
    zdr = p.get("zdr", True)
    if zdr not in (True, False, "preferred"):
        raise AIConfigError('ai.privacy.zdr must be true, false or "preferred"')
    privacy = PrivacyConfig(level, int(_number(p, "max_titles", 5, 0, 10)), bool(p.get("send_instructions", True)),
                            "deny", True)
    policy = str(data.get("title_policy", "validated"))
    if policy not in TITLE_POLICIES:
        raise AIConfigError(f"ai.title_policy must be one of {TITLE_POLICIES}")
    return AIConfig(
        enabled=enabled, transport=transport, models=tuple(models),
        temperature=_number(data, "temperature", 0.7, 0.0, 2.0),
        timeout_seconds=_number(data, "timeout_seconds", 45.0, 5.0, 180.0),
        themes_per_row=int(_number(data, "themes_per_row", 2, 1, 4)),
        generic_themes=_choice(data, "generic_themes", ("requested", "allow"), "requested"),
        repair=bool(data.get("repair", True)),
        history_generations=int(_number(data, "history_generations", 6, 0, 30)),
        cache_days=int(_number(data, "cache_days", 30, 0, 180)),
        title_policy=policy, budget=budget, privacy=privacy,
        tmdb_permission_confirmed=data.get("tmdb_permission_confirmed") is True,
        preset=None if preset is None else str(preset),
    )
