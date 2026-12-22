"""Planner construction for :func:`discovery.engine.build_engine` and the CLI.

Which client a planner gets:

=====================================  =========================================================
situation                              client
=====================================  =========================================================
offline engine (generate/prepare)      none: stored plans are read, nothing is called
``ai.enabled`` false                   none
explicit ``ai_transport`` (tests)      OpenRouterClient over that transport
``transport: "mock"``                  FakeOpenRouter, but only for demos/previews/tests
                                       (``allow_mock``) or with ``CATALOG_DISCOVERY_AI_MOCK=1``;
                                       a production refresh never plans from canned themes
``transport: "openrouter"``            only if ``CATALOG_DISCOVERY_AI_LIVE=1`` **and** a
                                       credential loads **and**, for an engine that also
                                       retrieves from TMDB, ``ai.tmdb_permission_confirmed``;
                                       otherwise none (fallback themes)
=====================================  =========================================================
"""
from __future__ import annotations

import os
from typing import Any

from ..net import Clock
from ..storage import DiscoveryStore
from .openrouter import OpenRouterClient, UrllibPostTransport
from .planner import ThemePlanner
from .store import AIStore, MemoryPlans

MOCK_KEY = "mock-openrouter-key"
MOCK_ENV = "CATALOG_DISCOVERY_AI_MOCK"


def build_client(ai, clock: Clock, *, online: bool, transport: Any = None,
                 allow_mock: bool = False, tmdb_online: bool = False,
                 secret: str | None = None) -> tuple[OpenRouterClient | None, str]:
    """Returns (client or None, label used as the plan's ``source``).

    ``tmdb_online``: the same engine/run also retrieves from TMDB. Live AI is then refused until the
    owner sets ``ai.tmdb_permission_confirmed`` (AI_PLANNER.md §8).

    ``secret``: an OpenRouter key held by the caller (the dashboard's per-profile secret, P4.5). It is
    used only after every gate above has passed, instead of the local DPAPI credential."""
    if not online or ai is None or not ai.enabled:
        return None, "offline"
    if transport is not None:
        return OpenRouterClient(transport, MOCK_KEY, clock, timeout=ai.timeout_seconds), "injected"
    if ai.transport == "mock":
        if not (allow_mock or os.environ.get(MOCK_ENV) == "1"):
            return None, "mock-disabled"
        from ..testing.fake_openrouter import FakeOpenRouter
        return OpenRouterClient(FakeOpenRouter(), MOCK_KEY, clock, timeout=ai.timeout_seconds), "mock"
    if not ai.live_allowed():
        return None, "live-disabled"
    if tmdb_online and not ai.tmdb_permission_confirmed:
        return None, "tmdb-permission-unconfirmed"
    from ..credentials import CredentialError, classify_openrouter, load_openrouter
    try:
        credential = classify_openrouter(secret, "the dashboard") if secret else load_openrouter()
    except CredentialError:
        return None, "no-credential"
    return OpenRouterClient(UrllibPostTransport(), credential.secret(), clock, timeout=ai.timeout_seconds,
                            app_title="CatalogDiscovery"), "openrouter"


def build_planner(config, store: DiscoveryStore, clock: Clock, *, online: bool = False, transport: Any = None,
                  preview: bool = False, ledger_store: DiscoveryStore | None = None,
                  allow_mock: bool = False, tmdb_online: bool | None = None) -> ThemePlanner | None:
    """``preview=True``: plans stay in memory and responses use the preview cache namespace.
    ``ledger_store``: where spend is recorded (previews pass the live database so budgets hold)."""
    if config.ai is None:
        return None
    ai_store = AIStore(store)
    ledger = AIStore(ledger_store) if ledger_store is not None else ai_store
    client, label = build_client(config.ai, clock, online=online, transport=transport,
                                 allow_mock=allow_mock or preview,
                                 tmdb_online=online if tmdb_online is None else tmdb_online)
    return ThemePlanner(config.ai, profile=config.profile, seed=config.seed,
                        plans=MemoryPlans() if preview else ai_store, cache=ai_store, ledger=ledger, clock=clock,
                        client=client, purpose="preview" if preview else "live",
                        namespace="preview" if preview else "live",
                        transport_label=label if client is not None else config.ai.transport)
