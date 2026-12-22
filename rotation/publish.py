from __future__ import annotations

from hashlib import sha256
import json
import time
from urllib.parse import urlsplit

from config_api import SERVER_FIELDS, ConfigError, VersionConflict, config_version, differences

from .store import Busy, RotationError, managed_id


class PublicationBlocked(RotationError):
    pass


def digest(config):
    content = {field: value for field, value in config.items() if field not in SERVER_FIELDS}
    serialized = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return sha256(serialized.encode("utf-8")).hexdigest()


class Publisher:
    def __init__(self, store, profile, origin, client, generator, clock=time.time, *, not_ready=(),
                 prepared_only=False, target=None):
        parsed = urlsplit(origin)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None
                or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
            raise RotationError("Catalog origin must be an HTTP(S) origin reachable from AIOMetadata.")
        self.store = store
        self.profile = profile
        self.origin = f"{origin.rstrip('/')}/profiles/{profile}"
        self.client = client
        self._target = target
        self.generator = generator
        self.before_write = None
        self.verified_config = None
        self.clock = clock
        self.not_ready = not_ready
        self.prepared_only = prepared_only

    @property
    def target(self):
        return self.client.target_fingerprint if self._target is None else self._target

    def run(self, operation, group=None):
        if operation not in {"sync", "tick", "rotate", "reconcile", "abandon"}:
            raise RotationError("Unknown publication operation.")
        try:
            with self.store.worker_lock():
                return self._run(operation, group)
        except Busy:
            return "busy"

    def _run(self, operation, group):
        profile = self.store.profile(self.profile)
        target = self.target
        if profile["target"] is not None and profile["target"] != target:
            raise RotationError("This profile is bound to a different AIOMetadata configuration.")
        batch = self.store.open_batch(self.profile)
        if operation == "abandon":
            return self._abandon(batch)
        if batch and batch["status"] != "ready":
            return self._reconcile(batch)
        if operation == "reconcile":
            return "ready" if batch else "idle"
        if batch:
            if operation == "rotate":
                raise RotationError("Another batch is ready. Let the worker resume it before rotating manually.")
            return self._dispatch(batch)

        now = int(self.clock())
        if operation == "sync" and profile["synced"]:
            return "idle"
        if operation != "sync" and not profile["synced"]:
            raise RotationError("Import and sync this profile before rotating it.")
        groups = self.store.groups(self.profile)
        if operation == "tick":
            groups = [g for g in groups if g.policy == "interval" and g.due is not None and g.due <= now]
        if operation == "rotate":
            groups = [g for g in groups if g.key == group and g.policy != "static"]
            if not groups:
                raise RotationError("Manual rotation requires a known manual or interval group.")
        if not groups:
            return "idle"
        mode = "sync" if operation == "sync" else "rotate"
        if not self.store.prepare(self.profile, mode, groups, self.generator, now, not_ready=self.not_ready,
                                  prepared_only=self.prepared_only or profile["prepared_only"]):
            return "deferred"
        return self._dispatch(self.store.open_batch(self.profile))

    def _catalog_url(self, row, media_type, version=None):
        prefix = f"{self.origin}/versions/{version}" if version is not None else self.origin
        return f"{prefix}/catalog/{media_type}/{row}.json"

    def _expected(self, batch, latest):
        catalogs = latest.get("catalogs")
        if not isinstance(catalogs, list):
            raise RotationError("The configuration has no catalog list.")
        changes = self.store.changes(batch["id"])
        selected = {managed_id(change["key"], change["media_type"]): change for change in changes}
        matched = set()
        updated = []
        for catalog in catalogs:
            key = catalog.get("id") if isinstance(catalog, dict) else None
            if not isinstance(key, str) or key not in selected:
                updated.append(catalog)
                continue
            if key in matched:
                raise RotationError("The selected configuration contains duplicate managed catalog IDs.")
            matched.add(key)
            change = selected[key]
            row = change["key"]
            media_type = change["media_type"]
            initial_sync = batch["mode"] == "sync"
            previous = self._catalog_url(row, media_type, None if initial_sync else change["previous_snapshot"])
            ttl = catalog.get("cacheTTL")
            if (catalog.get("type") != media_type or catalog.get("source") != "custom"
                    or catalog.get("sourceUrl") != previous or catalog.get("name") != change["old_name"]
                    or (not initial_sync and (type(ttl) is not int or ttl != 0))):
                raise RotationError(f"Managed catalog {row} has an unexpected identity, name, source or TTL.")
            self._check_title_override(latest, key, row)
            updated.append({**catalog, "name": change["new_name"],
                            "sourceUrl": self._catalog_url(row, media_type, change["next_snapshot"]), "cacheTTL": 0})
        if matched != selected.keys():
            raise RotationError("One or more managed catalogs are missing from the selected configuration.")
        return {**latest, "catalogs": updated}

    @staticmethod
    def _check_title_override(config, identity, row):
        for entry in config.get("collections") or []:
            if not isinstance(entry, dict) or entry.get("kind") != "classicRow":
                continue
            source = entry.get("source") or {}
            if isinstance(source, dict) and source.get("catalogId") == identity and str(entry.get("title") or "").strip():
                raise RotationError(f"Managed catalog {row} has a collection-builder title override.")

    def _dispatch(self, batch):
        for attempt in range(2):
            latest = self.client.load()
            version = config_version(latest)
            try:
                expected = self._expected(batch, latest)
                # Every conflict retry has a different base. Back up that exact version before arming.
                if self.before_write is not None:
                    self.before_write(latest)
                self.store.arm(batch, self.target, version, digest(latest), digest(expected))
            except RotationError:
                self.store.mark(batch["id"], "failed")
                raise
            try:
                saved = self.client.update(expected, version)
            except VersionConflict:
                self.store.mark(batch["id"], "failed" if attempt else "ready")
                if attempt:
                    raise
                continue
            except ConfigError:
                self.store.mark(batch["id"], "blocked")
                raise PublicationBlocked("The write outcome is uncertain. A read-only reconciliation is required.") from None
            self.store.mark(batch["id"], "sending", saved)
            return self._reconcile(self.store.open_batch(self.profile), expected)

    def _reconcile(self, batch, expected=None):
        try:
            latest = self.client.load()
            current = config_version(latest)
        except ConfigError:
            self.store.mark(batch["id"], "blocked", batch["saved_version"])
            raise PublicationBlocked("Unable to reload the configuration for verification.") from None
        saved = batch["saved_version"]
        if current > batch["base_version"] and (saved is None or current == saved) and digest(latest) == batch["after_digest"]:
            self.store.finish(batch, current, int(self.clock()))
            self.verified_config = latest
            return "published"
        self.store.mark(batch["id"], "blocked", saved)
        changed = differences(expected, latest) if expected is not None else []
        paths = ", ".join(dict.fromkeys(changed))
        detail = f" Unexpected differences at {paths}." if paths else ""
        raise PublicationBlocked("Remote state does not verify the pending batch. No retry was sent." + detail)

    def _abandon(self, batch):
        if not batch or batch["status"] not in {"sending", "blocked"} or batch["saved_version"] is not None:
            raise RotationError("Only an unacknowledged write can be abandoned after quiescence is confirmed.")
        latest = self.client.load()
        if config_version(latest) != batch["base_version"] or digest(latest) != batch["before_digest"]:
            raise PublicationBlocked("The remote configuration does not match its pre-write state.")
        self.store.mark(batch["id"], "failed")
        return "abandoned"
