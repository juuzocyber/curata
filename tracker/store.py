from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3

from .http import TrackerError
from discovery.model import MediaType

from .model import Feed, Record


SCHEMA = """
CREATE TABLE IF NOT EXISTS tracker_profiles (
    profile TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    account_digest TEXT NOT NULL,
    updated_at REAL,
    preferences TEXT
);
CREATE TABLE IF NOT EXISTS feed_cursor (
    profile TEXT NOT NULL REFERENCES tracker_profiles(profile) ON DELETE CASCADE,
    feed TEXT NOT NULL,
    revision TEXT,
    watermark REAL NOT NULL,
    reconciled_at REAL NOT NULL,
    PRIMARY KEY(profile, feed)
);
CREATE TABLE IF NOT EXISTS tracker_records (
    profile TEXT NOT NULL REFERENCES tracker_profiles(profile) ON DELETE CASCADE,
    feed TEXT NOT NULL,
    event TEXT NOT NULL,
    observed_at REAL NOT NULL,
    payload TEXT NOT NULL CHECK(json_valid(payload)),
    PRIMARY KEY(profile, feed, event)
);
CREATE INDEX IF NOT EXISTS records_by_window ON tracker_records(profile, feed, observed_at);
"""


def profile_key(profile):
    if not isinstance(profile, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", profile):
        raise TrackerError("A profile key must use lowercase letters, numbers, or hyphens.")
    return profile


@dataclass(frozen=True)
class FeedUpdate:
    records: list[Record]
    start: float | None
    revision: str | None
    watermark: float
    reconciled_at: float


class TrackerStore:
    def __init__(self, path):
        self.path = Path(path).expanduser().resolve()

    def initialize(self):
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def db(self, *, write=False):
        db = sqlite3.connect(self.path if write else f"{self.path.as_uri()}?mode=rw", timeout=5, uri=not write)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db
        finally:
            db.close()

    @contextmanager
    def lock(self, profile):
        prefix = profile_key(profile)
        lock = sqlite3.connect(self.path.with_name(f"{self.path.name}.lock-{prefix}"), timeout=0)
        try:
            try:
                lock.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as error:
                if error.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                    raise
                raise TrackerError("A tracker operation is already running for this profile.") from None
            yield
        finally:
            lock.close()

    def account_check(self, profile, provider, account):
        digest = sha256(f"{provider}\0{account}".encode()).hexdigest()
        existing = self.binding(profile)
        if existing and (existing["provider"], existing["account_digest"]) != (provider, digest):
            raise TrackerError("This local profile is already bound to another tracker account.")
        return digest

    def bind(self, profile, provider, account):
        digest = self.account_check(profile, provider, account)
        with self.db(write=True) as db:
            db.execute("INSERT OR IGNORE INTO tracker_profiles(profile, provider, account_digest) VALUES (?, ?, ?)",
                       (profile, provider, digest))
        return digest

    def binding(self, profile):
        profile_key(profile)
        if not self.path.is_file():
            return None
        with self.db() as db:
            return db.execute("SELECT * FROM tracker_profiles WHERE profile=?", (profile,)).fetchone()

    def cursors(self, profile):
        profile_key(profile)
        with self.db() as db:
            return {Feed(row["feed"]): row for row in db.execute("SELECT * FROM feed_cursor WHERE profile=?", (profile,))}

    def records(self, profile):
        profile_key(profile)
        feeds = {feed: [] for feed in Feed}
        with self.db() as db:
            for row in db.execute("SELECT feed,payload FROM tracker_records WHERE profile=? ORDER BY observed_at DESC,event", (profile,)):
                feeds[Feed(row["feed"])].append(Record.from_json(json.loads(row["payload"])))
        return feeds

    def snapshot(self, profile):
        row = self.binding(profile)
        return json.loads(row["preferences"]) if row and row["preferences"] else None

    def watched_titles(self, profile):
        """Read names from the local history cache, including titles outside snapshot seed limits."""
        profile_key(profile)
        with self.db() as db:
            return frozenset(row[0] for row in db.execute(
                "SELECT DISTINCT json_extract(payload, '$.media.title') FROM tracker_records WHERE profile=? AND feed=?",
                (profile, Feed.HISTORY.value)) if row[0])

    def titles_by_key(self, profile):
        """Local names of every cached title, keyed like discovery media keys ("movie/603", "series/95396").

        0.13.1: the experimental editorial privacy check uses these to recognise watched titles that the identity
        cache, library and story archive do not name. Read from the local cache only; nothing is fetched."""
        profile_key(profile)
        names = {}
        with self.db() as db:
            for kind, tmdb, title in db.execute(
                    "SELECT DISTINCT json_extract(payload, '$.media.type'), json_extract(payload, '$.media.tmdb'), "
                    "json_extract(payload, '$.media.title') FROM tracker_records WHERE profile=?", (profile,)):
                if not title or not isinstance(tmdb, int):
                    continue
                try:
                    key = f"{MediaType.parse(kind).value}/{tmdb}"
                except ValueError:
                    continue
                names.setdefault(key, set()).add(title)
        return {key: frozenset(values) for key, values in names.items()}

    def save(self, profile, provider, digest, updates, snapshot, now, *, expected=None):
        with self.db(write=True) as db:
            if expected is not None:
                current = db.execute("SELECT * FROM tracker_profiles WHERE profile=?", (profile,)).fetchone()
                if current != expected:
                    raise TrackerError("The tracker binding or snapshot changed during synchronization.")
            db.execute("INSERT OR IGNORE INTO tracker_profiles(profile, provider, account_digest) VALUES (?, ?, ?)",
                       (profile, provider, digest))
            owner = db.execute("SELECT provider,account_digest FROM tracker_profiles WHERE profile=?", (profile,)).fetchone()
            if tuple(owner) != (provider, digest):
                raise TrackerError("The tracker binding changed during synchronization.")
            for feed, update in updates.items():
                if update.start is None:
                    db.execute("DELETE FROM tracker_records WHERE profile=? AND feed=?", (profile, feed))
                else:
                    db.execute("DELETE FROM tracker_records WHERE profile=? AND feed=? AND observed_at>=?",
                               (profile, feed, update.start))
                db.executemany("INSERT OR REPLACE INTO tracker_records VALUES (?, ?, ?, ?, ?)", (
                    (profile, feed, item.key, item.at, json.dumps(item.to_json(), allow_nan=False)) for item in update.records
                ))
                db.execute("INSERT OR REPLACE INTO feed_cursor VALUES (?, ?, ?, ?, ?)",
                           (profile, feed, update.revision, update.watermark, update.reconciled_at))
            db.execute("UPDATE tracker_profiles SET preferences=?, updated_at=? WHERE profile=?",
                       (json.dumps(snapshot, ensure_ascii=False, allow_nan=False), now, profile))
