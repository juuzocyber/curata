"""Guided ⇄ Advanced configuration mapping (P7.2 contract, reference implementation).

Guided creation offers a few plain choices; the Advanced editor exposes every setting. Both must produce
the *same* stored settings (the dashboard's group/shelf settings keys, see dashboard/draft.py), which the
engine then runs. This module is the single definition of how each Guided choice maps onto those keys:

=================  ===========================  =================================================
Guided choice      option                       stored settings (all other keys untouched)
=================  ===========================  =================================================
discovery          standard                     source "metadata", engine "standard"
                   personalized                 source "adaptive",  engine "standard"
                   ai                           engine "ai" (source unchanged: AI and tracker
                                                personalization stay independent)
personalization    on / off (AI groups)         source "adaptive" / "metadata"
balance            familiar / balanced /        balance 25 / 50 / 80   (engine discovery 0.25..0.8)
                   exploratory
rotation           new_themes                   behavior "dynamic", rotate_names true, policy "interval"
                   fixed_themes                 rotate_names false (theme fixed, titles refresh),
                                                policy "interval"
                   none                         policy "static" (no automatic changes)
ai_freedom         focused / balanced /         balance 25 / 50 / 80 on AI shelves; the AI's hard limits
                   adventurous                  (filters, exclusions, instructions) never change
=================  ===========================  =================================================

``view(settings)`` reads stored settings back as Guided choices. A value Guided cannot express (balance 63,
a custom source) shows as ``"custom"`` and is listed in ``advanced`` together with every set Advanced-only
key (filters, providers, runtime, keywords, …), so the Guided view can say "Customized in Advanced" and
never hide a constraint. ``apply(settings, choices)`` changes only the keys a choice owns: switching views
never drops or resets anything else.
"""
from __future__ import annotations

from typing import Any, Mapping

DISCOVERY = ("standard", "personalized", "ai")
BALANCE = {"familiar": 25, "balanced": 50, "exploratory": 80}
ROTATION = ("new_themes", "fixed_themes", "none")
AI_FREEDOM = {"focused": 25, "balanced": 50, "adventurous": 80}
OWNED = ("source", "engine", "balance", "behavior", "rotate_names", "policy")
# Advanced-only settings: never set or cleared by Guided choices; shown as "Customized in Advanced" when set.
ADVANCED_ONLY = ("genres", "exclude_genres", "fixed_interests", "language", "country", "rating", "rating_max",
                 "year_from", "year_to", "availability", "providers", "runtime_min", "runtime_max", "keywords",
                 "variation", "duplicates", "repetition", "exclude_watched", "target", "minimum", "region",
                 "instruction", "hours", "media", "intent")
EMPTY = (None, "", [], (), {})
DEFAULT_ADVANCED = {"variation": 50, "duplicates": "avoid", "repetition": 3, "exclude_watched": True,
                    "region": "US", "media": ["movie", "series"]}

# Recommended Guided defaults per template (P7.2). Trending keeps familiar names with fresh titles.
TEMPLATES = {
    "for-you": {"discovery": "personalized", "balance": "balanced", "rotation": "new_themes", "intent": "for_you"},
    "discover": {"discovery": "personalized", "balance": "exploratory", "rotation": "new_themes", "intent": "discover"},
    "themed": {"discovery": "personalized", "balance": "exploratory", "rotation": "new_themes", "intent": "themed"},
    "trending": {"discovery": "standard", "balance": "familiar", "rotation": "fixed_themes", "intent": "trending"},
    "collections": {"discovery": "standard", "balance": "balanced", "rotation": "none", "intent": ""},
}
SHELF_TEMPLATES = {
    "surprise": {"rotation": "new_themes"}, "watched": {"discovery": "personalized", "rotation": "new_themes"},
    "gems": {"balance": "exploratory", "rotation": "new_themes"}, "trending": {"rotation": "fixed_themes"},
    "new": {"rotation": "fixed_themes"}, "manual": {"rotation": "none"}, "ai": {"discovery": "ai"},
}


class GuidedError(ValueError):
    pass


def view(settings: Mapping[str, Any]) -> dict[str, Any]:
    """Stored settings as Guided choices; ``advanced`` lists what Guided does not show."""
    source, engine = settings.get("source", "metadata"), settings.get("engine", "standard")
    if engine == "ai":
        discovery = "ai"
    elif engine == "standard" and source == "metadata":
        discovery = "standard"
    elif engine == "standard" and source == "adaptive":
        discovery = "personalized"
    else:
        discovery = "custom"
    balance = next((k for k, v in BALANCE.items() if v == settings.get("balance", 50)), "custom")
    policy, rotate = settings.get("policy", "manual"), settings.get("rotate_names", True)
    behavior = settings.get("behavior", "dynamic")
    if policy == "static":
        rotation = "none"
    elif behavior == "keep":
        rotation = "custom"
    elif rotate and behavior == "dynamic":
        rotation = "new_themes"
    elif not rotate:
        rotation = "fixed_themes"
    else:
        rotation = "custom"
    advanced = sorted(k for k in ADVANCED_ONLY if settings.get(k) not in EMPTY
                      and settings.get(k) != DEFAULT_ADVANCED.get(k))
    if discovery == "custom":
        advanced.append("source")
    if balance == "custom":
        advanced.append("balance")
    if rotation == "custom":
        advanced.append("behavior")
    out = {"discovery": discovery, "balance": balance, "rotation": rotation,
           "personalization": source in ("adaptive", "tracker"), "advanced": sorted(set(advanced))}
    if engine == "ai":
        out["ai_freedom"] = next((k for k, v in AI_FREEDOM.items() if v == settings.get("balance", 50)), "custom")
    return out


def apply(settings: Mapping[str, Any], choices: Mapping[str, Any]) -> dict[str, Any]:
    """New settings with the Guided ``choices`` applied. Only the keys a choice owns change; a choice of
    ``"custom"`` (or a missing choice) leaves its keys exactly as they are."""
    out = dict(settings)
    discovery = choices.get("discovery")
    if discovery not in (None, "custom"):
        if discovery not in DISCOVERY:
            raise GuidedError(f"discovery must be one of {DISCOVERY}")
        if discovery == "ai":
            out["engine"] = "ai"
        else:
            out["engine"] = "standard"
            out["source"] = "metadata" if discovery == "standard" else "adaptive"
    if "personalization" in choices and out.get("engine") == "ai":
        personal = out.get("source", "metadata") in ("adaptive", "tracker")
        if bool(choices["personalization"]) != personal:      # only a real change touches the source
            out["source"] = "adaptive" if choices["personalization"] else "metadata"
    balance = choices.get("balance")
    if balance not in (None, "custom"):
        if balance not in BALANCE:
            raise GuidedError(f"balance must be one of {tuple(BALANCE)}")
        out["balance"] = BALANCE[balance]
    freedom = choices.get("ai_freedom")
    if freedom not in (None, "custom"):
        if freedom not in AI_FREEDOM:
            raise GuidedError(f"ai_freedom must be one of {tuple(AI_FREEDOM)}")
        if out.get("engine") != "ai":
            raise GuidedError("ai_freedom applies to AI-enhanced discovery only")
        out["balance"] = AI_FREEDOM[freedom]
    rotation = choices.get("rotation")
    if rotation not in (None, "custom"):
        if rotation not in ROTATION:
            raise GuidedError(f"rotation must be one of {ROTATION}")
        if rotation == "none":
            out["policy"] = "static"
        else:
            if out.get("policy") == "static":
                out["policy"] = "interval"
            out["rotate_names"] = rotation == "new_themes"
            if rotation == "new_themes":
                out["behavior"] = "dynamic"
            elif out.get("behavior") == "keep":
                out["behavior"] = "fixed"
    return out


def template(name: str, settings: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Recommended Guided defaults for a group template, applied over ``settings``."""
    if name not in TEMPLATES:
        raise GuidedError(f"template must be one of {tuple(TEMPLATES)}")
    choices = dict(TEMPLATES[name])
    out = apply(settings or {}, choices)
    if choices.get("intent") is not None:
        out["intent"] = choices["intent"] if not (settings or {}).get("intent") else settings["intent"]
    return out


def engine_model(settings: Mapping[str, Any], row_mode: str = "dynamic") -> dict[str, Any]:
    """What the engine runs for these settings (the one model both views share)."""
    engine, source = settings.get("engine", "standard"), settings.get("source", "metadata")
    static = settings.get("policy") == "static"
    automatic = row_mode in ("dynamic", "inherit", "auto")
    return {
        "personal_signals": source in ("adaptive", "tracker"),
        "ai": engine == "ai" and row_mode in ("ai", "dynamic", "inherit", "auto", "guided"),
        "discovery": round(float(settings.get("balance", 50)) / 100, 2),
        "slot_mode": "auto" if automatic and engine != "ai" else ("ai" if engine == "ai" and automatic else row_mode),
        "fixed_theme": not settings.get("rotate_names", True) or row_mode in ("fixed", "pinned", "rules"),
        "new_generations": not static and row_mode not in ("manual", "pinned"),
        "manual_items": row_mode in ("manual", "pinned"),
    }
