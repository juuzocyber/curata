"""Process-wide access to the installed discovery library (P11.3).

``LibraryRuntime.session()`` returns a SemanticSession over the *current* installed version, or None when no
usable library exists (the engine then runs the deterministic sources only). Snapshots are opened once per
version and reused; a newly installed version is picked up by the next operation, while running operations
keep the snapshot they started with. The query model loads on first use with bounded threads and is released
after it has been idle for ``ENCODER_IDLE`` seconds.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

from .hybrid import SemanticSession

ENCODER_IDLE = 900.0
ENCODER_THREADS = int(os.environ.get("CURATA_LIBRARY_THREADS", "2"))

_default: "LibraryRuntime | None" = None


def set_default(runtime: "LibraryRuntime | None") -> None:
    global _default
    _default = runtime


def default() -> "LibraryRuntime | None":
    return _default


class QueryStore:
    """Query vectors of shelf texts, persisted beside the library (``<library>/query-vectors.json``).

    Text queries come from a small, stable set (concept and theme descriptions, composed concept texts), so after
    the first refresh the ~460 MB query model is not loaded again until a new text appears. Keyed by model id and
    revision: a library built with another model starts a new cache. Losing the file only costs re-encoding."""

    MAX = 2000

    def __init__(self, path: Path, model_key: str) -> None:
        self.path, self.model_key = path, model_key
        self._lock = threading.Lock()
        self._vectors: dict[str, list[float]] = {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("model") == model_key:
                self._vectors = data.get("vectors") or {}
        except (OSError, ValueError):
            pass

    @staticmethod
    def _key(text: str) -> str:
        return hashlib.sha1(text.encode("utf-8")).hexdigest()

    def get(self, text: str):
        v = self._vectors.get(self._key(text))
        if v is None:
            return None
        import numpy as np
        return np.asarray(v, dtype=np.float32)

    def put(self, text: str, vector) -> None:
        with self._lock:
            if len(self._vectors) >= self.MAX:
                return
            self._vectors[self._key(text)] = [round(float(x), 6) for x in vector]
            try:
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps({"model": self.model_key, "vectors": self._vectors}), encoding="utf-8")
                os.replace(tmp, self.path)
            except OSError:
                pass                       # read-only or full disk: the in-memory cache still works


class LibraryRuntime:
    def __init__(self, store, *, enabled: bool = True) -> None:
        self.store = store
        self.enabled = enabled
        self._lock = threading.Lock()
        self._snap = None
        self._snap_dir: Path | None = None
        self._encoder = None
        self._encoder_dir: Path | None = None
        self._encoder_used = 0.0
        self.last_error: str | None = None
        self.open_seconds: float | None = None
        self._queries: QueryStore | None = None

    def query_store(self, snap) -> QueryStore:
        model = snap.model or {}
        key = f"{model.get('id')}@{model.get('revision') or ''}"
        with self._lock:
            if self._queries is None or self._queries.model_key != key:
                self._queries = QueryStore(Path(self.store.root) / "query-vectors.json", key)
            return self._queries

    def snapshot(self):
        if not self.enabled:
            return None
        current = self.store.current_dir()
        if current is None:
            self.forget()                   # removed library: do not keep its files mapped
            return None
        with self._lock:
            if self._snap is not None and self._snap_dir == current:
                return self._snap
            from .library import Snapshot
            t0 = time.perf_counter()
            try:
                snap = Snapshot(current)
            except Exception as e:  # noqa: BLE001 - an unreadable library means deterministic discovery
                self.last_error = f"{type(e).__name__}: {e}"
                return None
            self.open_seconds = time.perf_counter() - t0
            self._snap, self._snap_dir, self.last_error = snap, current, None   # old snapshot: freed when unused
            return snap

    def forget(self) -> None:
        """Drop the cached snapshot and query model, so a version that stopped being current is unmapped as soon
        as running operations finish with it (its files can then be deleted; on Linux, deleted files that are
        still mapped keep their disk space)."""
        with self._lock:
            self._snap, self._snap_dir = None, None
            self._encoder, self._encoder_dir = None, None
        import gc
        gc.collect()

    def _encoder_for(self, snap):
        model_dir = snap.root / "model"
        with self._lock:
            if self._encoder is None or self._encoder_dir != model_dir:
                from .encoder import Encoder
                self._encoder = Encoder(model_dir, threads=ENCODER_THREADS,
                                        model_file=snap.model.get("query_file"))
                self._encoder_dir = model_dir
            self._encoder_used = time.monotonic()
            return self._encoder

    def release_idle(self) -> bool:
        with self._lock:
            if self._encoder is not None and time.monotonic() - self._encoder_used > ENCODER_IDLE:
                self._encoder = None
                return True
        return False

    def session(self) -> SemanticSession | None:
        snap = self.snapshot()
        if snap is None:
            return None
        return SemanticSession(snapshot=snap, encoder_factory=lambda: self._encoder_for(snap),
                               query_store=self.query_store(snap))

    def status(self) -> dict:
        snap = self.snapshot()
        return {"enabled": self.enabled, "ready": snap is not None,
                "library": snap.summary() if snap is not None else None, "error": self.last_error,
                "encoder_loaded": self._encoder is not None,
                "open_seconds": None if self.open_seconds is None else round(self.open_seconds, 2)}
