"""Recommended settings for the default ten-shelf starter homepage (P7.12 contract for Agent 1).

Pure data: Agent 1 owns ``dashboard/templates.py``. These are the group settings (dashboard draft keys) the
engine-side evaluation recommends applying on top of ``templates.personalized()``; the reasons and the
before/after evidence are in docs/P712_PREMIUM_HOMEPAGE.md.
"""
from __future__ import annotations

# group template -> settings to apply over templates.make_group(template)
STARTER_SETTINGS: dict[str, dict] = {
    "for-you": {
        "hours": 12,                      # was 4: themes and the Because You Watched seed change twice a day
        "repetition": 4,                  # was 3: no theme repeats within two days at that schedule
        "prefer_watched_seed": True,      # unchanged: one rotating Because You Watched shelf
        # strategy_preferences stay as Agent 1 set them (creators "more", genres "less"): on the improved engine
        # they still beat neutral weights on subject variety, rating-shelf count and audience leaks (P7.12 doc §4)
        "exclude_started_series": True,   # was False: series you have started are not discoveries
    },
    "discover": {
        "hours": 24,                      # was 12: a daily exploration shelf set
        "exclude_started_series": True,
    },
    "trending": {
        "hours": 24,                      # unchanged
    },
}
ORDER = ("for-you", "discover", "trending")


def apply_starter(draft: dict, settings: dict[str, dict] | None = None) -> dict:
    """``draft`` (templates.personalized() shape: For You, Discover, Trending) with the recommended settings."""
    settings = STARTER_SETTINGS if settings is None else settings
    for key, group in zip(ORDER, draft["groups"]):
        group["settings"].update({k: (dict(v) if isinstance(v, dict) else v) for k, v in settings.get(key, {}).items()})
    return draft
