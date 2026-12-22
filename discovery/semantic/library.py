"""Read side of a Curata discovery library (schema 1).

An installed library *version* is a directory holding ``manifest.json`` and the shard files it lists. Shards
are applied in manifest order: ``base`` (Essential), optional ``addon`` (Expanded adds depth to the same base)
and ``delta`` shards (incremental updates: upserts plus tombstones). A later shard's record for a QID replaces
an earlier one; a tombstone removes it. Files are immutable once installed, so a ``Snapshot`` opened at the
start of a preview or rotation stays consistent even if an update installs a newer version meanwhile.

Shard files:
  <id>.titles.db    SQLite: titles(row, qid, media, tmdb, imdb, year, label, kind, sitelinks, quality,
                    franchise, facts JSON, source_page, source_rev, text_sha1), tombstones(qid)
  <id>.vectors.npy  float16 [rows x dims] unit vectors (zero rows for facts-only records), or int8 with
  <id>.scales.npy   float32 per-row scales when the manifest says ``"vector_dtype": "int8"``

Memory: vectors are memory-mapped; only compact numpy columns (ids, media, year, franchise, quality, liveness)
are resident. Metadata rows are read from SQLite on demand.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from ..review_policy import variant
from .franchise import anthology
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping, Sequence

SCHEMA_VERSION = 1
MEDIA = {"movie": 0, "tv": 1}
QUALITY = {"facts": 0, "thin": 1, "lead": 2, "rich": 3}
CHUNK = 16384


class LibraryError(RuntimeError):
    pass


@dataclass
class Shard:
    id: str
    role: str
    db: sqlite3.Connection
    vectors: object            # numpy memmap [n, d] float16 or int8
    scales: object | None      # numpy float32 [n] for int8
    qid: list[str]
    tmdb: object               # int64 [n]
    media: object              # int8 [n]
    year: object               # int16 [n]
    quality: object            # int8 [n]
    franchise: object          # int32 [n] (index into Snapshot.franchises, -1 none)
    live: object               # bool [n]
    lock: threading.Lock = field(default_factory=threading.Lock)


@dataclass(frozen=True)
class Hit:
    shard: int
    row: int
    score: float


class Snapshot:
    """An immutable, consistent view of one installed library version."""

    def __init__(self, root: str | Path) -> None:
        import numpy as np
        self.root = Path(root)
        try:
            self.manifest = json.loads((self.root / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise LibraryError(f"unreadable manifest in {self.root}: {e}") from e
        if int(self.manifest.get("schema", 0)) != SCHEMA_VERSION:
            raise LibraryError(f"unsupported library schema {self.manifest.get('schema')}")
        self.version = str(self.manifest["version"])
        self.package = str(self.manifest["package"])
        self.model = dict(self.manifest["model"])
        self.dims = int(self.model["dims"])
        self.shards: list[Shard] = []
        self.franchises: list[str] = []
        self._series_labels = {}
        fr_index: dict[str, int] = {}
        owner: dict[str, tuple[int, int]] = {}       # qid -> (shard, row) of the live record
        dtype = self.manifest.get("vector_dtype", "float16")
        for s in self.manifest["shards"]:
            sid = s["id"]
            db = sqlite3.connect(f"file:{self.root / (sid + '.titles.db')}?mode=ro", uri=True,
                                 check_same_thread=False)
            n = db.execute("SELECT count(*) FROM titles").fetchone()[0]
            rows = db.execute("SELECT row, qid, media, COALESCE(tmdb, -1), COALESCE(year, 0), quality, "
                              "COALESCE(franchise, '') FROM titles ORDER BY row")
            vec_path = self.root / (sid + ".vectors.npy")
            vectors = np.load(vec_path, mmap_mode="r") if n else np.zeros((0, self.dims), dtype=np.float16)
            if vectors.shape != (n, self.dims):
                raise LibraryError(f"shard {sid}: vectors {vectors.shape} != ({n}, {self.dims})")
            scales = np.load(self.root / (sid + ".scales.npy"), mmap_mode="r") if dtype == "int8" and n else None
            franchise = np.full(n, -1, dtype=np.int32)
            ids = []
            media = np.empty(n, dtype=np.int8)
            tmdb = np.empty(n, dtype=np.int64)
            years = np.empty(n, dtype=np.int16)
            quality = np.empty(n, dtype=np.int8)
            for i, r in enumerate(rows):
                if r[0] != i:
                    raise LibraryError(f"shard {sid}: row numbering broken at {i}")
                if r[6]:
                    franchise[i] = fr_index.setdefault(r[6], len(fr_index))
                ids.append(r[1])
                media[i], tmdb[i], years[i], quality[i] = r[2:6]
            shard = Shard(
                id=sid, role=s.get("role", "base"), db=db, vectors=vectors, scales=scales,
                qid=ids, tmdb=tmdb, media=media, year=years, quality=quality, franchise=franchise,
                live=np.ones(n, dtype=bool))
            index = len(self.shards)
            for i, q in enumerate(shard.qid):
                prev = owner.get(q)
                if prev is not None:
                    self.shards[prev[0]].live[prev[1]] = False
                owner[q] = (index, i)
            for (q,) in db.execute("SELECT qid FROM tombstones"):
                prev = owner.pop(q, None)
                if prev is not None:
                    (self.shards[prev[0]].live if prev[0] < index else shard.live)[prev[1]] = False
            self.shards.append(shard)
        self.franchises = [k for k, _ in sorted(fr_index.items(), key=lambda kv: kv[1])]
        # (media, tmdb) -> (shard, row) through one sorted key array; ambiguous ids are stored as -1 and never join
        del owner
        keys, locs = [], []
        for si, sh in enumerate(self.shards):
            indices = np.flatnonzero(sh.live & (sh.tmdb >= 0))
            keys.append(sh.media[indices].astype(np.int64) * 10**10 + sh.tmdb[indices])
            locs.append(np.column_stack((np.full(indices.size, si, np.int32), indices.astype(np.int32))))
        flat = np.concatenate(keys) if keys else np.empty(0, np.int64)
        order = np.argsort(flat, kind="stable")
        self._keys = flat[order]
        self._locs = np.concatenate(locs)[order] if locs else np.empty((0, 2), np.int32)
        self._search_lock = threading.Lock()
        self._search_memo = {}
        self.titles = sum(int(sh.live.sum()) for sh in self.shards)
        self.searchable = sum(int((sh.live & (sh.quality > 0)).sum()) for sh in self.shards)

    # ---------------------------------------------------------------- lookup

    def locate(self, media: str, tmdb_id: int) -> tuple[int, int] | None:
        import numpy as np
        k = MEDIA[media] * 10**10 + int(tmdb_id)
        i = int(np.searchsorted(self._keys, k))
        if i < len(self._keys) and int(self._keys[i]) == k:
            si, row = self._locs[i]
            return int(si), int(row)
        return None

    def vector(self, loc: tuple[int, int]):
        import numpy as np
        sh = self.shards[loc[0]]
        v = np.asarray(sh.vectors[loc[1]], dtype=np.float32)
        if sh.scales is not None:
            v = v * float(sh.scales[loc[1]])
        return v

    def searchable_at(self, loc: tuple[int, int]) -> bool:
        sh = self.shards[loc[0]]
        return bool(sh.live[loc[1]] and sh.quality[loc[1]] > 0)

    def key_of(self, loc: tuple[int, int]) -> tuple[str, int]:
        sh = self.shards[loc[0]]
        return ("movie" if int(sh.media[loc[1]]) == 0 else "tv"), int(sh.tmdb[loc[1]])

    def franchise_of(self, loc: tuple[int, int]) -> str | None:
        f = int(self.shards[loc[0]].franchise[loc[1]])
        if f >= 0 and variant() != "legacy":
            if loc not in self._series_labels:
                labels = self.record(loc)["facts"].get("series") or ()
                self._series_labels[loc] = bool(labels and anthology(labels[0]))
            if self._series_labels[loc]:
                return None
        return self.franchises[f] if f >= 0 else None

    def year_of(self, loc: tuple[int, int]) -> int | None:
        y = int(self.shards[loc[0]].year[loc[1]])
        return y or None

    def record(self, loc: tuple[int, int]) -> dict:
        sh = self.shards[loc[0]]
        with sh.lock:
            r = sh.db.execute("SELECT qid, media, tmdb, imdb, year, label, kind, sitelinks, quality, franchise, "
                              "facts, source_page, source_rev FROM titles WHERE row = ?", (loc[1],)).fetchone()
        if r is None:
            return {}
        names = ("qid", "media", "tmdb", "imdb", "year", "label", "kind", "sitelinks", "quality", "franchise",
                 "facts", "source_page", "source_rev")
        out = dict(zip(names, r))
        out["facts"] = json.loads(out["facts"] or "{}")
        out["media"] = "movie" if out["media"] == 0 else "tv"
        return out

    # ---------------------------------------------------------------- search

    def search_many(self, queries, k: int = 100, *, media: str | None = None, min_quality: int = 1) -> list[list[Hit]]:
        """Top-k neighbours for several unit query vectors in ONE pass over the vectors (P11.10: the float16 ->
        float32 conversion of each block is paid once for all queries)."""
        import numpy as np
        Q = np.stack([np.asarray(q, dtype=np.float32) for q in queries], axis=1)
        want = k + 8
        m = MEDIA[media] if media else None
        best: list[list[tuple[float, int, int]]] = [[] for _ in queries]
        for si, sh in enumerate(self.shards):
            n = len(sh.qid)
            for start in range(0, n, CHUNK):
                end = min(n, start + CHUNK)
                block = np.asarray(sh.vectors[start:end], dtype=np.float32)
                scores = block @ Q
                if sh.scales is not None:
                    scores *= np.asarray(sh.scales[start:end], dtype=np.float32)[:, None]
                mask = sh.live[start:end] & (sh.quality[start:end] >= min_quality)
                if m is not None:
                    mask &= sh.media[start:end] == m
                scores = np.where(mask[:, None], scores, -2.0)
                top = min(want, end - start)
                for j in range(Q.shape[1]):
                    col = scores[:, j]
                    idx = np.argpartition(-col, top - 1)[:top] if top < end - start else np.arange(end - start)
                    best[j].extend((float(col[i]), si, start + int(i)) for i in idx if col[i] > -2.0)
            for b in best:
                b.sort(reverse=True)
                del b[want:]
        return [[Hit(si, row, sc) for sc, si, row in b][:k] for b in best]

    def search(self, query, k: int = 100, *, media: str | None = None, exclude: Iterable[tuple[int, int]] = (),
               min_quality: int = 1) -> list[Hit]:
        """Top-k cosine neighbours of a unit query vector among live, searchable records (chunked matmul)."""
        import numpy as np
        q = np.asarray(query, dtype=np.float32)
        exclude = tuple(exclude)
        memo = None
        if not exclude:          # P11.10: the same search within one library version is answered from memory
            memo = (q.tobytes(), k, media, min_quality)
            with self._search_lock:
                if memo in self._search_memo:
                    return list(self._search_memo[memo])
        skip = set(exclude)
        best: list[tuple[float, int, int]] = []
        want = k + len(skip) + 8
        m = MEDIA[media] if media else None
        for si, sh in enumerate(self.shards):
            n = len(sh.qid)
            for start in range(0, n, CHUNK):
                end = min(n, start + CHUNK)
                block = np.asarray(sh.vectors[start:end], dtype=np.float32)
                scores = block @ q
                if sh.scales is not None:
                    scores *= np.asarray(sh.scales[start:end], dtype=np.float32)
                mask = sh.live[start:end] & (sh.quality[start:end] >= min_quality)
                if m is not None:
                    mask &= sh.media[start:end] == m
                scores = np.where(mask, scores, -2.0)
                top = min(want, end - start)
                idx = np.argpartition(-scores, top - 1)[:top] if top < end - start else np.arange(end - start)
                best.extend((float(scores[i]), si, start + int(i)) for i in idx if scores[i] > -2.0)
            best.sort(reverse=True)
            del best[want:]
        out = [Hit(si, row, s) for s, si, row in best if (si, row) not in skip][:k]
        if memo is not None and len(out) <= 1500:
            with self._search_lock:
                if len(self._search_memo) >= 128:
                    self._search_memo.pop(next(iter(self._search_memo)))
                self._search_memo[memo] = tuple(out)
        return out

    def close(self) -> None:
        for sh in self.shards:
            try:
                sh.db.close()
            except sqlite3.Error:
                pass
            mm = getattr(sh.vectors, "_mmap", None)
            sh.vectors = sh.scales = None          # memory maps close once unreferenced (needed on Windows)
            del mm

    def summary(self) -> dict:
        return {"package": self.package, "version": self.version, "titles": self.titles,
                "searchable": self.searchable, "model": self.model.get("id"), "dims": self.dims,
                "shards": [s.id for s in self.shards]}
