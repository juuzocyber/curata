"""Model presets for the AI theme planner (P4.4, provisional).

The owner-facing choice is one of three presets instead of a raw model list:

=========  ===========================  ==============================  ==========================
preset     primary model                AI fallback (same request)      when every model fails
=========  ===========================  ==============================  ==========================
economy    DeepSeek V4 Flash            none                            deterministic themes
balanced   Claude Haiku 5.5             DeepSeek V4 Flash               deterministic themes
custom     a user-selected model        DeepSeek V4 Flash (optional)    deterministic themes
=========  ===========================  ==============================  ==========================

"economy" is the recommended default (owner decision 2026-11-30, after P8: equal relevance and Build with AI
accuracy at a quarter of the cost; docs/P8_FINAL.md). Balanced and Custom stay available. A profile
selects a preset with ``"ai": {"preset": "economy", ...}``; :func:`parse_ai_config` expands
it into ``models`` (a profile gives either ``preset`` or ``models``, never both). A custom model
must be priced: :func:`custom_model` builds its entry from OpenRouter's public model listing
(a free GET that sends no prompt content), with price ceilings and unsupported parameters
handled the same way as the P4.2/P4.3 preflight.

Presets choose models only. They never enable the live transport, never confirm the TMDB
permission question. Curata requires zero-data-retention routing for every preset.
The dashboard contract is in docs/AI_PRESETS.md.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

PRESET_FORMAT = "curata.ai-presets/1"
PRICES_VERIFIED = "2026-11-28"      # OpenRouter /models listing, P4.3 preflight
CEILING_MARGIN = 1.15               # max_price sent to OpenRouter = listed price x margin (rounded up)
DEFAULT_PRESET = "economy"
FALLBACK_MODEL = "deepseek/deepseek-v4-flash"

# Model entries in the ``ai.models`` format (prices are ceilings in USD per million tokens).
MODELS: dict[str, dict[str, Any]] = {
    "deepseek/deepseek-v4-flash": {
        "id": "deepseek/deepseek-v4-flash", "label": "DeepSeek V4 Flash", "listed": [0.09, 0.18],
        "prompt_usd_per_mtok": 0.12, "completion_usd_per_mtok": 0.25, "structured_outputs": True,
        "context_tokens": 200_000, "extra": {"reasoning": {"enabled": False}},
    },
    "anthropic/claude-haiku-5.5": {
        "id": "anthropic/claude-haiku-5.5", "label": "Claude Haiku 5.5", "listed": [0.10, 0.50],
        "prompt_usd_per_mtok": 0.12, "completion_usd_per_mtok": 0.6, "structured_outputs": True,
        "context_tokens": 200_000, "omit": ["seed", "temperature"], "extra": {"reasoning": {"enabled": False}},
    },
}
MODEL_KEYS = ("id", "prompt_usd_per_mtok", "completion_usd_per_mtok", "structured_outputs", "context_tokens",
              "zdr", "schema", "extra", "max_output_tokens", "omit")

# P4.3 measurements (117 synthetic rows per model; final homepage after deterministic fallback).
MEASURED = {
    "anthropic/claude-haiku-5.5": {"valid_rows": 1.00, "adherence": 1.00, "relevance": 0.95, "usd_per_plan": 0.0008},
    "deepseek/deepseek-v4-flash": {"valid_rows": 0.99, "adherence": 0.98, "relevance": 0.93, "usd_per_plan": 0.0002},
}


@dataclass(frozen=True, slots=True)
class Preset:
    id: str
    label: str
    description: str
    primary: str | None            # None: the user selects the model (custom)
    fallback: str | None
    recommended: bool = False


PRESETS: dict[str, Preset] = {
    "economy": Preset("economy", "Economy", "Lowest cost with the same measured relevance and Build with AI "
                      "accuracy. DeepSeek V4 Flash; if it is unavailable, Curata uses standard discovery.",
                      FALLBACK_MODEL, None, recommended=True),
    "balanced": Preset("balanced", "Balanced", "Claude Haiku 5.5 with DeepSeek V4 Flash as fallback. Steadier "
                       "response times at about four times the cost.",
                       "anthropic/claude-haiku-5.5", FALLBACK_MODEL),
    "custom": Preset("custom", "Custom", "Any OpenRouter model with structured output support and published "
                     "prices. Not benchmarked; DeepSeek V4 Flash stays as fallback unless turned off.",
                     None, FALLBACK_MODEL),
}

# Routers and free variants cannot be priced or bounded (or require data collection).
_SLUG = re.compile(r"[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._:-]*\Z")
_UNPRICEABLE = ("openrouter/",)


class PresetError(ValueError):
    pass


def _model_entry(model_id: str) -> dict[str, Any]:
    return {k: v for k, v in MODELS[model_id].items() if k in MODEL_KEYS}


def preset_models(preset: str, custom: Mapping[str, Any] | None = None, *, fallback: bool = True) -> list[dict[str, Any]]:
    """``ai.models`` entries for a preset (primary first). ``custom`` is a :func:`custom_model` entry."""
    spec = PRESETS.get(preset)
    if spec is None:
        raise PresetError(f"ai.preset must be one of {tuple(PRESETS)}")
    if spec.primary is None:
        if not custom:
            raise PresetError('ai.preset "custom" needs ai.custom_model (a priced entry, see custom_model())')
        primary = {k: v for k, v in custom.items() if k in MODEL_KEYS}
        if not all(k in primary for k in ("id", "prompt_usd_per_mtok", "completion_usd_per_mtok")):
            raise PresetError("ai.custom_model needs id, prompt_usd_per_mtok and completion_usd_per_mtok")
    else:
        if custom:
            raise PresetError(f'ai.custom_model is only used with preset "custom", not {preset!r}')
        primary = _model_entry(spec.primary)
    models = [primary]
    if fallback and spec.fallback and spec.fallback != primary["id"]:
        models.append(_model_entry(spec.fallback))
    return models


def _ceiling(listed: float) -> float:
    return math.ceil(listed * CEILING_MARGIN * 1000) / 1000 if listed else 0.0


def custom_model(model_id: str, listing: Iterable[Mapping[str, Any]], zdr_ids: Iterable[str] | None = None, *,
                 max_usd_per_plan: float = 0.02, max_input_tokens: int = 6000,
                 max_output_tokens: int = 900) -> tuple[dict[str, Any], list[str]]:
    """A priced ``ai.models`` entry for a user-selected model, from OpenRouter's ``/models`` listing.

    ``listing`` is the ``data`` array of ``GET /api/v1/models`` (public, no key, no prompt content);
    ``zdr_ids`` the model ids of ``GET /api/v1/endpoints/zdr`` (None: unknown availability).
    Returns (entry, notes); raises PresetError with an owner-readable reason when the model
    cannot be used within the planner's guarantees.
    """
    model_id = str(model_id or "").strip()
    if not _SLUG.fullmatch(model_id):
        raise PresetError("Enter an OpenRouter model ID such as provider/model-name.")
    if model_id.startswith(_UNPRICEABLE) or model_id.endswith(":free"):
        raise PresetError("Routers and free variants cannot be cost-bounded or kept out of training; "
                          "choose a specific paid model.")
    entry = next((m for m in listing if isinstance(m, Mapping) and m.get("id") == model_id), None)
    if entry is None:
        raise PresetError(f"OpenRouter does not list {model_id}.")
    pricing = entry.get("pricing") or {}
    try:
        prompt, completion = float(pricing["prompt"]) * 1e6, float(pricing["completion"]) * 1e6
    except (KeyError, TypeError, ValueError):
        raise PresetError(f"{model_id} has no readable price, so its cost could not be bounded.") from None
    if prompt <= 0 and completion <= 0:
        raise PresetError(f"{model_id} is listed as free; free endpoints may retain or train on prompts.")
    supported = set(entry.get("supported_parameters") or ())
    if not supported & {"structured_outputs", "response_format"}:
        raise PresetError(f"{model_id} does not support structured output, which the planner requires.")
    notes: list[str] = []
    reasoning = "reasoning" in supported or "include_reasoning" in supported
    out_tokens = 1600 if reasoning else max_output_tokens
    out = {"id": model_id, "prompt_usd_per_mtok": _ceiling(prompt), "completion_usd_per_mtok": _ceiling(completion),
           "structured_outputs": "structured_outputs" in supported,
           "context_tokens": int(entry.get("context_length") or 32_000)}
    if out["context_tokens"] < max_input_tokens + out_tokens:
        raise PresetError(f"{model_id} has too small a context window for a plan.")
    omit = [k for k in ("seed", "temperature") if k not in supported]
    if omit:
        out["omit"] = omit
        notes.append(f"does not accept {', '.join(omit)}; sent without")
    if reasoning:
        out["max_output_tokens"] = out_tokens
        notes.append("reasoning model: output allowance raised to 1600 tokens")
    if not out["structured_outputs"]:
        notes.append("JSON mode only (no strict schema); every theme is still validated")
    if zdr_ids is not None:
        out["zdr"] = "preferred" if model_id in set(zdr_ids) else False
        if model_id not in set(zdr_ids):
            notes.append("No zero-data-retention endpoint was listed. Standard Discovery handles unavailable routes.")
    worst = (max_input_tokens * out["prompt_usd_per_mtok"] + out_tokens * out["completion_usd_per_mtok"]) / 1e6
    if worst > max_usd_per_plan:
        raise PresetError(f"{model_id} could cost up to ${worst:.4f} per request, above the "
                          f"${max_usd_per_plan:.2f} per-request cap.")
    notes.append("not benchmarked: quality untested")
    return out, notes


def budget_for(monthly_usd: float) -> dict[str, Any]:
    """``ai.budget`` derived from one owner-facing monthly figure (the dashboard's "Monthly budget")."""
    monthly = max(0.0, float(monthly_usd))
    daily = round(min(0.20, monthly / 10), 4)
    return {"monthly_usd": round(monthly, 4), "daily_usd": daily, "preview_daily_usd": round(min(0.05, daily / 2), 4),
            "per_request_usd": round(min(0.02, max(daily, 0.0)), 4)}


def ai_section(preset: str = DEFAULT_PRESET, *, custom: Mapping[str, Any] | None = None, fallback: bool = True,
               monthly_usd: float | None = None, privacy: str | None = None, enabled: bool = True) -> dict[str, Any]:
    """The profile ``ai`` object for a preset. The transport stays "mock": live calls remain a
    separate, double-gated operator decision (AI_PLANNER.md §6)."""
    preset_models(preset, custom, fallback=fallback)          # validates
    out: dict[str, Any] = {"enabled": bool(enabled), "transport": "mock", "preset": preset}
    if custom:
        out["custom_model"] = {k: v for k, v in custom.items() if k in MODEL_KEYS}
    if not fallback:
        out["fallback"] = False
    if monthly_usd is not None:
        out["budget"] = budget_for(monthly_usd)
    if privacy is not None:
        out["privacy"] = {"level": privacy}
    return out


def from_dashboard(options: Mapping[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    """Maps the dashboard's stored OpenRouter options to a profile ``ai`` object.

    Understands the current fields (mode, model, privacy, budget) and the proposed ``preset``,
    ``custom_model`` and ``fallback`` fields. Returns (None, notes) for standard discovery.
    """
    notes: list[str] = []
    if options.get("mode") != "ai":
        return None, notes
    preset = options.get("preset")
    model = str(options.get("model") or "")
    custom = options.get("custom_model")
    if preset is None:                                     # options saved before presets existed
        known = {spec.primary: name for name, spec in PRESETS.items() if spec.primary}
        if model in known:
            preset = known[model]
        elif model and not model.startswith(_UNPRICEABLE) and custom:
            preset = "custom"
        else:
            preset = DEFAULT_PRESET
            if model:
                notes.append(f"model {model!r} has no priced entry; using the recommended preset")
    if preset == "custom" and not custom:
        raise PresetError("A custom model needs its priced entry (custom_model()); choose it again.")
    section = ai_section(preset, custom=custom if preset == "custom" else None,
                         fallback=options.get("fallback", True) is not False,
                         monthly_usd=options.get("budget"), privacy=options.get("privacy"))
    return section, notes


def describe() -> dict[str, Any]:
    """JSON-ready description for the dashboard's preset picker (no network)."""
    def model(model_id):
        if model_id is None:
            return None
        m = MODELS[model_id]
        return {"id": model_id, "label": m["label"], "listed_usd_per_mtok": m["listed"],
                "ceiling_usd_per_mtok": [m["prompt_usd_per_mtok"], m["completion_usd_per_mtok"]],
                "measured": MEASURED.get(model_id)}
    return {"format": PRESET_FORMAT, "prices_verified": PRICES_VERIFIED, "default": DEFAULT_PRESET,
            "presets": [{"id": p.id, "label": p.label, "description": p.description, "recommended": p.recommended,
                         "primary": model(p.primary), "fallback": model(p.fallback),
                         "user_selects_model": p.primary is None} for p in PRESETS.values()]}
