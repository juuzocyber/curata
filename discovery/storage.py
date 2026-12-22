"""Discovery-owned persistence (independent of Agent 1's snapshot database).

One SQLite file (default ``discovery.sqlite3``) with four concerns:

* ``http_cache`` – trimmed, zlib-compressed provider responses keyed by canonical
  request; ``alias`` rows point a date-relative query family at its latest page.
* ``identities`` – IMDb resolution results per (media type, TMDB id).
* ``entities`` – resolved people/companies/keywords/seed titles for recipe parameters.
* ``row_results`` – generated rows per (profile, group, row, generation): idempotent
  regeneration, last-good fallback and exposure history.

TMDB's terms forbid caching longer than six months; :data:`HARD_MAX_AGE` enforces a
180-day ceiling in :meth:`DiscoveryStore.prune` regardless of configuration.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import zlib
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from .model import Identity, IdentityStatus, MediaKey, MediaType, RowResult

SCHEMA_VERSION = 1
HARD_MAX_AGE = 180 * 86400.0
DAY = 86400.0

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS http_cache(
    key TEXT PRIMARY KEY, body BLOB NOT NULL, fetched_at REAL NOT NULL,
    expires_at REAL NOT NULL, last_access REAL NOT NULL, size INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS http_cache_access ON http_cache(last_access);
CREATE TABLE IF NOT EXISTS identities(
    media_type TEXT NOT NULL, tmdb_id INTEGER NOT NULL, status TEXT NOT NULL, imdb_id TEXT,
    title TEXT, year INTEGER, runtime INTEGER, countries TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '', checked_at REAL NOT NULL, expires_at REAL NOT NULL,
    PRIMARY KEY(media_type, tmdb_id));
CREATE INDEX IF NOT EXISTS identities_imdb ON identities(imdb_id);
CREATE TABLE IF NOT EXISTS entities(
    kind TEXT NOT NULL, query TEXT NOT NULL, status TEXT NOT NULL, entity_id INTEGER,
    name TEXT, detail TEXT NOT NULL DEFAULT '', checked_at REAL NOT NULL, expires_at REAL NOT NULL,
    PRIMARY KEY(kind, query));
CREATE TABLE IF NOT EXISTS row_results(
    profile TEXT NOT NULL, grp TEXT NOT NULL, row_key TEXT NOT NULL, generation INTEGER NOT NULL,
    status TEXT NOT NULL, payload BLOB NOT NULL, generated_at REAL NOT NULL,
    PRIMARY KEY(profile, grp, row_key, generation));
"""


class DiscoveryStore:
    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._lock = threading.RLock()
        with self._lock:
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.executescript(_SCHEMA)
            found = self._conn.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
            if found is None:
                self._conn.execute("INSERT INTO meta VALUES('schema', ?)", (str(SCHEMA_VERSION),))
            elif int(found[0]) != SCHEMA_VERSION:
                raise RuntimeError(f"Unsupported discovery store schema {found[0]}")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @classmethod
    def frozen(cls, path):
        """An in-memory copy for a local forecast, isolated from later cache refreshes."""
        from contextlib import closing
        result = cls()
        try:
            if path.is_file():
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                    db.backup(result._conn)
            return result
        except Exception:
            result.close()
            raise

    def __del__(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    # ------------------------------------------------------------ http cache

    def cache_get(self, key: str, now: float) -> tuple[Any, float, float] | None:
        """Return (json, fetched_at, expires_at) or None. Never returns entries past HARD_MAX_AGE."""
        with self._lock:
            row = self._conn.execute(
                "SELECT body, fetched_at, expires_at, last_access FROM http_cache WHERE key=?", (key,)
            ).fetchone()
            if row is None or now - row[1] > HARD_MAX_AGE:
                return None
            if now - row[3] > 3600:  # bounded write amplification for LRU bookkeeping
                self._conn.execute("UPDATE http_cache SET last_access=? WHERE key=?", (now, key))
        return json.loads(zlib.decompress(row[0])), row[1], row[2]

    def cache_put(self, key: str, value: Any, now: float, ttl: float, alias: str | None = None) -> None:
        body = zlib.compress(json.dumps(value, separators=(",", ":"), sort_keys=True).encode(), 6)
        with self._tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO http_cache VALUES(?,?,?,?,?,?)",
                (key, body, now, now + ttl, now, len(body)),
            )
            if alias and alias != key:
                pointer = zlib.compress(json.dumps(key).encode())
                conn.execute(
                    "INSERT OR REPLACE INTO http_cache VALUES(?,?,?,?,?,?)",
                    ("alias:" + alias, pointer, now, now + ttl, now, len(pointer)),
                )

    def cache_alias(self, alias: str, now: float) -> str | None:
        found = self.cache_get("alias:" + alias, now)
        return found[0] if found else None

    def cache_stats(self) -> dict[str, int]:
        with self._lock:
            count, size = self._conn.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM http_cache").fetchone()
        return {"entries": count, "bytes": size}

    def inventory(self, now: float):
        """Read provider bodies and current identity checks together, including from a frozen store.

        A read transaction leaves LRU times, provider caches and exposure history untouched.
        """
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                bounds = (now - HARD_MAX_AGE, now)
                identities = [_identity_from_row(row)[0] for row in self._conn.execute(
                    "SELECT * FROM identities WHERE checked_at BETWEEN ? AND ? AND expires_at>?",
                    (*bounds, now))]
                pages = self._conn.execute(
                    "SELECT key,body FROM http_cache WHERE fetched_at BETWEEN ? AND ? AND key LIKE '/%' "
                    "ORDER BY fetched_at DESC, key", bounds).fetchall()
                return identities, pages
            finally:
                self._conn.execute("ROLLBACK")

    # ------------------------------------------------------------ identities

    def identities_get(self, keys: Iterable[MediaKey], now: float, *, include_expired: bool = False) -> dict[MediaKey, Identity]:
        keys = list(keys)
        found: dict[MediaKey, Identity] = {}
        with self._lock:
            for start in range(0, len(keys), 400):
                chunk = keys[start:start + 400]
                clause = " OR ".join("(media_type=? AND tmdb_id=?)" for _ in chunk)
                args = [v for k in chunk for v in (k.media_type.value, k.tmdb_id)]
                for row in self._conn.execute(f"SELECT * FROM identities WHERE {clause}", args):
                    identity, expires_at = _identity_from_row(row)
                    if now - identity.checked_at > HARD_MAX_AGE:
                        continue
                    if include_expired or expires_at > now:
                        found[identity.key] = identity
        return found

    def identities_put(self, identities: Iterable[tuple[Identity, float]]) -> None:
        with self._tx() as conn:
            for identity, expires_at in identities:
                conn.execute(
                    "INSERT OR REPLACE INTO identities VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (identity.key.media_type.value, identity.key.tmdb_id, identity.status.value, identity.imdb_id,
                     identity.title, identity.year, identity.runtime, ",".join(identity.countries),
                     identity.reason, identity.checked_at, expires_at),
                )

    def identities_by_imdb(self, imdb_id: str, media_type: MediaType) -> list[Identity]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM identities WHERE imdb_id=? AND media_type=?", (imdb_id, media_type.value)
            ).fetchall()
        return [_identity_from_row(row)[0] for row in rows]

    def identity_stats(self) -> dict[str, int]:
        with self._lock:
            return dict(self._conn.execute("SELECT status, COUNT(*) FROM identities GROUP BY status").fetchall())

    # ------------------------------------------------------------ entities

    def entity_get(self, kind: str, query: str, now: float, *, include_expired: bool = False) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM entities WHERE kind=? AND query=?", (kind, query)).fetchone()
        if row is None or now - row[6] > HARD_MAX_AGE or (not include_expired and row[7] <= now):
            return None
        return {"kind": row[0], "query": row[1], "status": row[2], "id": row[3], "name": row[4],
                "detail": row[5], "checked_at": row[6]}

    def entity_put(self, kind: str, query: str, status: str, entity_id: int | None, name: str | None,
                   detail: str, now: float, ttl: float) -> None:
        with self._tx() as conn:
            conn.execute("INSERT OR REPLACE INTO entities VALUES(?,?,?,?,?,?,?,?)",
                         (kind, query, status, entity_id, name, detail, now, now + ttl))

    # ------------------------------------------------------------ row results

    def row_put(self, result: RowResult) -> None:
        payload = zlib.compress(json.dumps(result.to_json(), separators=(",", ":")).encode())
        with self._tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO row_results VALUES(?,?,?,?,?,?,?)",
                (result.profile, result.group, result.row_key, result.generation, result.status.value,
                 payload, result.generated_at),
            )

    def row_get(self, profile: str, group: str, row_key: str, generation: int) -> RowResult | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload FROM row_results WHERE profile=? AND grp=? AND row_key=? AND generation=?",
                (profile, group, row_key, generation),
            ).fetchone()
        return RowResult.from_json(json.loads(zlib.decompress(row[0]))) if row else None

    def row_history(self, profile: str, group: str, row_key: str, before: int, limit: int) -> list[RowResult]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload FROM row_results WHERE profile=? AND grp=? AND row_key=? AND generation<? "
                "ORDER BY generation DESC LIMIT ?", (profile, group, row_key, before, limit),
            ).fetchall()
        return [RowResult.from_json(json.loads(zlib.decompress(r[0]))) for r in rows]

    def latest_rows(self, profile: str, exclude_group: str | None = None) -> list[RowResult]:
        """Most recent generation of every row (used for cross-group duplicate avoidance)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT r.payload FROM row_results r JOIN ("
                " SELECT grp, row_key, MAX(generation) g FROM row_results WHERE profile=? GROUP BY grp, row_key"
                ") m ON r.grp=m.grp AND r.row_key=m.row_key AND r.generation=m.g WHERE r.profile=?",
                (profile, profile),
            ).fetchall()
        results = [RowResult.from_json(json.loads(zlib.decompress(r[0]))) for r in rows]
        return [r for r in results if r.group != exclude_group]

    def latest_generation(self, profile: str, group: str) -> int | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT MAX(generation) FROM row_results WHERE profile=? AND grp=?", (profile, group)
            ).fetchone()
        return row[0]

    # ------------------------------------------------------------ maintenance

    def prune(self, now: float, *, max_cache_bytes: int = 64 * 1024 * 1024, stale_window: float = 14 * DAY,
              keep_generations: int = 12) -> dict[str, int]:
        removed = {"cache": 0, "identities": 0, "entities": 0, "rows": 0}
        with self._tx() as conn:
            removed["cache"] += conn.execute(
                "DELETE FROM http_cache WHERE expires_at < ? OR fetched_at < ?", (now - stale_window, now - HARD_MAX_AGE)
            ).rowcount
            removed["identities"] = conn.execute(
                "DELETE FROM identities WHERE checked_at < ?", (now - HARD_MAX_AGE,)).rowcount
            removed["entities"] = conn.execute(
                "DELETE FROM entities WHERE checked_at < ?", (now - HARD_MAX_AGE,)).rowcount
            removed["rows"] = conn.execute(
                "DELETE FROM row_results WHERE (profile, grp, row_key, generation) IN ("
                " SELECT profile, grp, row_key, generation FROM ("
                "  SELECT profile, grp, row_key, generation, ROW_NUMBER() OVER ("
                "   PARTITION BY profile, grp, row_key ORDER BY generation DESC) n FROM row_results)"
                " WHERE n > ?)", (keep_generations,)).rowcount
            total = conn.execute("SELECT COALESCE(SUM(size),0) FROM http_cache").fetchone()[0]
            if total > max_cache_bytes:
                for key, size in conn.execute("SELECT key, size FROM http_cache ORDER BY last_access").fetchall():
                    if total <= max_cache_bytes * 0.9:
                        break
                    conn.execute("DELETE FROM http_cache WHERE key=?", (key,))
                    total -= size
                    removed["cache"] += 1
        if self.path != ":memory:":
            with self._lock:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return removed

    def file_bytes(self) -> int:
        if self.path == ":memory:":
            with self._lock:
                pages = self._conn.execute("PRAGMA page_count").fetchone()[0]
                size = self._conn.execute("PRAGMA page_size").fetchone()[0]
            return pages * size
        base = Path(self.path)
        return sum(p.stat().st_size for p in (base, Path(self.path + "-wal")) if p.exists())


def _identity_from_row(row) -> tuple[Identity, float]:
    media_type, tmdb_id, status, imdb_id, title, year, runtime, countries, reason, checked_at, expires_at = row
    identity = Identity(
        key=MediaKey(MediaType(media_type), tmdb_id), status=IdentityStatus(status), imdb_id=imdb_id,
        title=title, year=year, runtime=runtime, countries=tuple(c for c in countries.split(",") if c),
        checked_at=checked_at, reason=reason,
    )
    return identity, expires_at
