from __future__ import annotations

import json
import math

from discovery.net import SystemClock

from .http import TrackerError
from .model import Feed
from .preferences import DAY, build_profile
from .store import FeedUpdate


class TrackerSync:
    """Perform one background cycle, committing all feeds and preferences together."""

    def __init__(self, store, provider, resolver, *, clock=None, min_interval=600,
                 overlap=7 * DAY, reconcile_interval=7 * DAY):
        if min_interval < 0 or overlap <= 0 or reconcile_interval <= 0:
            raise ValueError("Invalid tracker synchronization interval.")
        self.store = store
        self.provider = provider
        self.resolver = resolver
        self.clock = clock or SystemClock()
        self.min_interval = min_interval
        self.overlap = overlap
        self.reconcile_interval = reconcile_interval

    def _check_cancelled(self):
        token = getattr(self.resolver, "cancel", None)
        if token:
            token.raise_if_cancelled()

    def enrich(self, profile, *, expected_digest):
        """One explicit metadata pass. Keep the tracker watermark, feed cursors and sync date unchanged."""
        self.store.initialize()
        with self.store.lock(profile):
            self._check_cancelled()
            previous = self.store.binding(profile)
            if not previous or not previous["preferences"] or previous["account_digest"] != expected_digest:
                raise TrackerError("A synchronized tracker account is required for enrichment.")
            now = self.clock.time()
            if now < previous["updated_at"]:
                raise TrackerError("The local clock moved backwards since the last successful sync.")
            return self._project(profile, previous, previous["provider"], expected_digest,
                                 self.store.records(profile), {}, now, previous["updated_at"])

    def _project(self, profile, previous, provider, digest, feeds, updates, now, as_of):
        prior = json.loads(previous["preferences"]) if previous and previous["preferences"] else {}
        snapshot = build_profile(provider, feeds, self.resolver, now, previous=prior)
        if prior.get("favorites"):
            from .favorites import applicable
            favorites = applicable(snapshot | {"favorites": prior["favorites"]}, now)
            if favorites:
                snapshot["favorites"] = favorites
        snapshot["as_of"] = as_of
        self._check_cancelled()
        self.store.save(profile, provider, digest, updates, snapshot, as_of, expected=previous)
        return {"profile": profile, "as_of": as_of, "fetched": list(updates), "cached": False,
                "unresolved_records": snapshot["unresolved_records"], "coverage": snapshot["coverage"]}

    def run(self, profile, *, force=False):
        self.store.initialize()
        with self.store.lock(profile):
            self._check_cancelled()
            previous = self.store.binding(profile)
            now = math.floor(self.clock.time() * 1000) / 1000
            if previous and previous["updated_at"] is not None:
                if previous["provider"] != self.provider.name:
                    raise TrackerError("This local profile is already bound to another tracker.")
                elapsed = now - previous["updated_at"]
                if elapsed < 0:
                    raise TrackerError("The local clock moved backwards since the last successful sync.")
                if elapsed < self.min_interval and not force:
                    if getattr(self.provider, "verify_cached_account", False):
                        self.store.account_check(profile, self.provider.name, self.provider.account())
                    prior = json.loads(previous["preferences"] or "{}")
                    return {"profile": profile, "as_of": previous["updated_at"], "fetched": [], "cached": True,
                            "coverage": prior.get("coverage", {})}

            digest = self.store.account_check(profile, self.provider.name, self.provider.account())
            cursors = self.store.cursors(profile)
            feeds = self.store.records(profile)
            updates = {}
            if callable(getattr(type(self.provider), "sync_changes", None)):
                # SIMKL changes whole titles across several feeds at once. Commit the merged
                # records and the pre-fetch activity snapshot in the same SQLite transaction.
                prior = cursors[Feed.HISTORY]["revision"] if Feed.HISTORY in cursors else None
                if cursors and (set(cursors) != set(Feed) or not prior or
                                any(c["revision"] != prior for c in cursors.values())):
                    raise TrackerError("The tracker activity snapshot is incomplete.")
                revision, merged = self.provider.sync_changes(feeds, prior, self._check_cancelled)
                if revision != prior:
                    if any(row.at > now for row in merged[Feed.HISTORY]):
                        raise TrackerError("The tracker returned future viewing activity.")
                    for feed in Feed:
                        updates[feed] = FeedUpdate(merged[feed], None, revision, now, now)
                return self._project(profile, previous, self.provider.name, digest, merged, updates, now, now)

            revisions = self.provider.revisions()
            supported = getattr(self.provider, "supported_feeds", Feed)
            for feed in Feed:
                self._check_cancelled()
                if feed not in supported:
                    # No evidence for this projection, no authoritative replacement or cursor.
                    feeds[feed] = []
                    continue
                cursor = cursors.get(feed)
                revision = revisions.get(feed)
                full = force or cursor is None or now - cursor["reconciled_at"] >= self.reconcile_interval
                if not full and revision is not None and revision == cursor["revision"]:
                    continue
                # A provider without windowed history must replace the entire bucket when
                # its revision changes, including backdated edits and old removals.
                windowed = feed is Feed.HISTORY and getattr(self.provider, "windowed_history", True)
                start = cursor["watermark"] - self.overlap if not full and windowed else None
                end = now if feed is Feed.HISTORY else None
                incoming = {row.key: row for row in self.provider.read(feed, start=start, end=end)}
                if end is not None and any(row.at > end or (start is not None and row.at < start)
                                           for row in incoming.values()):
                    raise TrackerError("The tracker returned history outside the requested sync window.")
                retained = (row for row in feeds[feed] if start is not None and row.at < start and row.key not in incoming)
                feeds[feed] = sorted([*retained, *incoming.values()], key=lambda row: (-row.at, row.key))
                reconciled = now if start is None else cursor["reconciled_at"]
                updates[feed] = FeedUpdate(list(incoming.values()), start, revision, now, reconciled)

            return self._project(profile, previous, self.provider.name, digest, feeds, updates, now, now)
