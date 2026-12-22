"""Optional AI theme planner (P4.1).

An LLM, reached through OpenRouter, proposes catalog *themes* for planner-controlled rows.
It never chooses titles: each theme is a structured, validated spec that compiles into
the existing TMDB recipe engine, which fetches candidates and verifies every IMDb identity
exactly as before. When the AI is disabled, unavailable, over budget or returns nothing
usable, each row falls back to deterministic recipes.

Modules:
    config     AIConfig: models and prices, budgets, privacy level (disabled by default)
    titles     deterministic title claim checker
    themes     external theme schema -> validated (recipe, params)
    prompt     minimized request payload, system prompt, response JSON schema
    openrouter HTTPS client, error classification, retries (live use is double-gated)
    store      plans, response cache and spend ledger tables
    planner    orchestration: cache -> budget -> call -> validate -> persist
    preview    isolated previews that can never reach publication

See docs/AI_PLANNER.md.
"""
