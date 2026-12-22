"""AI planner persistence, in the discovery-owned SQLite file (never Agent 1's database).

* ``ai_plans``  – validated theme plans per (profile, group, generation). Immutable once
  written, so ``refresh()`` and the offline ``generate()`` always see the same plan.
* ``ai_cache``  – model responses by request digest, per namespace ("live" / "preview").
* ``ai_ledger`` – every attempted call: reserved worst-case cost, then the settled cost.
  Budgets are computed from this table, so they survive restarts.

Raw responses contain only what the model produced (theme specs); they hold no TMDB data.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ..storage import DAY, DiscoveryStore

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_plans(
    profile TEXT NOT NULL, grp TEXT NOT NULL, generation INTEGER NOT NULL, plan TEXT NOT NULL,
    source TEXT NOT NULL, created_at REAL NOT NULL, PRIMARY KEY(profile, grp, generation));
CREATE TABLE IF NOT EXISTS ai_cache(
    digest TEXT NOT NULL, namespace TEXT NOT NULL, model TEXT NOT NULL, content TEXT NOT NULL,
    created_at REAL NOT NULL, expires_at REAL NOT NULL, PRIMARY KEY(namespace, digest));
CREATE TABLE IF NOT EXISTS ai_ledger(
    id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, day TEXT NOT NULL, month TEXT NOT NULL,
    purpose TEXT NOT NULL, model TEXT NOT NULL, outcome TEXT NOT NULL, prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0, reserved_usd REAL NOT NULL, cost_usd REAL,
    digest TEXT NOT NULL DEFAULT '', settled INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ai_ledger_day ON ai_ledger(day);
"""


def utc_day(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")


@dataclass(frozen=True, slots=True)
class Spend:
    usd: float           # settled cost + unsettled reservations
    requests: int


class AIStore:
    def __init__(self, store: DiscoveryStore) -> None:
        self.store = store
        with store._lock:
            store._conn.executescript(_SCHEMA)

    # ---- plans

    def plan_get(self, profile: str, group: str, generation: int) -> dict[str, Any] | None:
        with self.store._lock:
            row = self.store._conn.execute("SELECT plan FROM ai_plans WHERE profile=? AND grp=? AND generation=?",
                                           (profile, group, generation)).fetchone()
        return json.loads(row[0]) if row else None

    def plan_put(self, profile: str, group: str, generation: int, plan: dict[str, Any], now: float) -> bool:
        """Insert once. Returns False if a plan already existed (the stored one wins)."""
        with self.store._tx() as conn:
            cursor = conn.execute("INSERT OR IGNORE INTO ai_plans VALUES(?,?,?,?,?,?)",
                                  (profile, group, generation, json.dumps(plan, sort_keys=True), plan.get("source", "ai"), now))
        return cursor.rowcount == 1

    def plan_history(self, profile: str, group: str, before: int, limit: int) -> list[dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT plan FROM ai_plans WHERE profile=? AND grp=? AND generation<? ORDER BY generation DESC LIMIT ?",
                (profile, group, before, limit)).fetchall()
        return [json.loads(r[0]) for r in rows]

    # ---- response cache

    def cache_get(self, namespace: str, digest: str, now: float) -> str | None:
        with self.store._lock:
            row = self.store._conn.execute("SELECT content, expires_at FROM ai_cache WHERE namespace=? AND digest=?",
                                           (namespace, digest)).fetchone()
        return row[0] if row and row[1] > now else None

    def cache_put(self, namespace: str, digest: str, model: str, content: str, now: float, ttl: float) -> None:
        if ttl <= 0:
            return
        with self.store._tx() as conn:
            conn.execute("INSERT OR REPLACE INTO ai_cache VALUES(?,?,?,?,?,?)",
                         (digest, namespace, model, content, now, now + ttl))

    # ---- ledger

    def reserve(self, now: float, purpose: str, model: str, reserved_usd: float, digest: str) -> int:
        day = utc_day(now)
        with self.store._tx() as conn:
            cursor = conn.execute(
                "INSERT INTO ai_ledger(at, day, month, purpose, model, outcome, reserved_usd, digest) "
                "VALUES(?,?,?,?,?,?,?,?)", (now, day, day[:7], purpose, model, "pending", reserved_usd, digest))
        return int(cursor.lastrowid)

    def settle(self, entry: int, outcome: str, cost_usd: float, prompt_tokens: int = 0, completion_tokens: int = 0) -> None:
        with self.store._tx() as conn:
            conn.execute("UPDATE ai_ledger SET outcome=?, cost_usd=?, prompt_tokens=?, completion_tokens=?, settled=1 "
                         "WHERE id=?", (outcome, cost_usd, prompt_tokens, completion_tokens, entry))

    def spend(self, now: float, *, period: str = "day", purpose: str | None = None) -> Spend:
        day = utc_day(now)
        column, value = ("day", day) if period == "day" else ("month", day[:7])
        sql = (f"SELECT COALESCE(SUM(CASE WHEN settled=1 THEN cost_usd ELSE reserved_usd END),0), COUNT(*) "
               f"FROM ai_ledger WHERE {column}=? AND outcome != 'refused'")
        args: list[Any] = [value]
        if purpose:
            sql += " AND purpose=?"
            args.append(purpose)
        with self.store._lock:
            usd, count = self.store._conn.execute(sql, args).fetchone()
        return Spend(float(usd), int(count))

    def spend_total(self, purpose: str) -> float:
        """All-time settled cost plus open reservations for one purpose (hard caps)."""
        with self.store._lock:
            (usd,) = self.store._conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN settled=1 THEN cost_usd ELSE reserved_usd END),0) FROM ai_ledger "
                "WHERE purpose=?", (purpose,)).fetchone()
        return float(usd)

    def spend_total_prefixes(self, prefixes) -> float:
        """All-time cost plus open reservations over every purpose starting with one of ``prefixes``."""
        clause = " OR ".join("purpose LIKE ?" for _ in prefixes) or "0"
        with self.store._lock:
            (usd,) = self.store._conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN settled=1 THEN cost_usd ELSE reserved_usd END),0) FROM ai_ledger "
                f"WHERE {clause}", [p.replace("%", "") + "%" for p in prefixes]).fetchone()
        return float(usd)

    def ledger(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT id, at, purpose, model, outcome, prompt_tokens, completion_tokens, reserved_usd, cost_usd "
                "FROM ai_ledger ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        keys = ("id", "at", "purpose", "model", "outcome", "prompt_tokens", "completion_tokens", "reserved_usd", "cost_usd")
        return [dict(zip(keys, r)) for r in rows]

    def prune(self, now: float | None = None, *, plan_days: int = 180, ledger_days: int = 400) -> dict[str, int]:
        now = time.time() if now is None else now
        with self.store._tx() as conn:
            cache = conn.execute("DELETE FROM ai_cache WHERE expires_at < ?", (now,)).rowcount
            plans = conn.execute("DELETE FROM ai_plans WHERE created_at < ?", (now - plan_days * DAY,)).rowcount
            ledger = conn.execute("DELETE FROM ai_ledger WHERE at < ?", (now - ledger_days * DAY,)).rowcount
        return {"ai_cache": cache, "ai_plans": plans, "ai_ledger": ledger}


class MemoryPlans:
    """Plan store for previews: nothing is written to the profile's database."""

    def __init__(self) -> None:
        self._plans: dict[tuple[str, str, int], dict[str, Any]] = {}

    def plan_get(self, profile: str, group: str, generation: int) -> dict[str, Any] | None:
        return self._plans.get((profile, group, generation))

    def plan_put(self, profile: str, group: str, generation: int, plan: dict[str, Any], now: float) -> bool:
        return self._plans.setdefault((profile, group, generation), plan) is plan

    def plan_history(self, profile: str, group: str, before: int, limit: int) -> list[dict[str, Any]]:
        found = sorted(((g, p) for (pr, gr, g), p in self._plans.items() if pr == profile and gr == group and g < before),
                       reverse=True)
        return [p for _, p in found[:limit]]

    def all(self) -> dict[tuple[str, str, int], dict[str, Any]]:
        return dict(self._plans)
