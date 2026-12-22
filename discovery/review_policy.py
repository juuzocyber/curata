"""Scoped offline comparisons. No environment, settings or process-wide mutation."""
from contextlib import contextmanager
from contextvars import ContextVar

_variant = ContextVar("discovery_variant", default="standard")
_preferences = ContextVar("local_choices", default=None)


def variant():
    return _variant.get()


def choices():
    return _preferences.get()


@contextmanager
def policy(name, preferences=None):
    if name not in ("standard", "legacy", "angles", "deep", "editor", "combined", "direct", "facts",
                    "focus", "precise", "context", "consensus"):
        raise ValueError("Unknown comparison")
    token = _variant.set(name)
    answers = _preferences.set(preferences)
    try:
        yield
    finally:
        _preferences.reset(answers)
        _variant.reset(token)
