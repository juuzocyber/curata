"""Connect dashboard proposals and cached discovery to the verified homepage publisher."""

from hashlib import sha256
import hmac
from pathlib import Path
import os
import re
import secrets
import time
from urllib.parse import urlsplit
from uuid import UUID

from config_api import ConfigClient, ConfigError, config_version
from rotation.homepage import HomepageStore
from rotation.publish import digest
from discovery.model import RowResult
from rotation.homepage_publish import HomepagePublisher
from rotation.server import CATALOG, not_found, respond
from rotation.store import Busy, RotationError, Row, validate_snapshot

from .catalog_access import CHECK_PREFIX, CatalogAccess
from .draft import InputError, art_url
from .production_check import compare, save_snapshot
from .preview import capacity_cost, decorate, discovery_source, fair_share
from .state import Conflict

LINK = re.compile(r"/s/([A-Za-z0-9_-]{43})(/[^?#]+)(\?[^#]*)?")
CONNECT_FIRST = "Connect and validate AIOMetadata in Integrations before publishing."
NOT_APPROVED = "External publication is disabled for this AIOMetadata configuration."


def test_target(url, uuid):
    ConfigClient(url, uuid, "validation")
    return _test_origin(url) + (sha256(str(UUID(uuid)).encode("ascii")).hexdigest(),)


def pinned_test_target(url, fingerprint):
    # Reuse the configuration client's origin validation without making a request.
    ConfigClient(url, "00000000-0000-0000-0000-000000000000", "validation")
    return _test_origin(url) + (fingerprint,)


def _test_origin(url):
    parsed = urlsplit(url)
    return parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)


def _binding_target(approved, credential):
    return sha256(repr((*approved[:3], str(UUID(credential["uuid"])))).encode()).hexdigest()


def _destination_hint(origin):
    scheme, host, port = origin[:3]
    if not re.fullmatch(r"[a-zA-Z0-9.:-]+", host or ""):
        return None
    if ":" in host:
        host = f"[{host}]"
    suffix = "" if port == (443 if scheme == "https" else 80) else f":{port}"
    return f"{scheme}://{host}{suffix}"


def verify_restored_target(state):
    """Operator recovery check. Never publish, retarget, or create a feed token."""
    store = HomepageStore(state.root / "homepage.sqlite3")
    owners = set(state.completed_owners())
    with store.db() as db:
        enabled = {row[0] for row in db.execute("SELECT profile FROM home_profiles WHERE sync_enabled=1")}
    if enabled - owners:
        raise InputError("A restored publication does not match a completed owner profile.")
    for profile in owners:
        binding = store.binding(profile)
        if store.open_batch(profile):
            raise InputError("Resolve the pending publication before resuming.")
        if not binding or not binding["sync_enabled"]:
            continue
        url = os.environ.get("CURATA_PUBLISH_TEST_URL")
        fingerprint = os.environ.get("CURATA_PUBLISH_TEST_FINGERPRINT")
        origin = os.environ.get("CURATA_CATALOG_ORIGIN", "").rstrip("/")
        if not url or not fingerprint or not origin:
            raise InputError("Restore the approved server, configuration fingerprint and catalog origin before resuming.")
        try:
            approved = pinned_test_target(url, fingerprint)
            publication = Publication(state, None, store, approved=approved, origin=origin)
            credential = publication.connection(profile)
            if (not credential or binding["target"] != _binding_target(approved, credential)
                    or binding["origin"] not in (origin + "/s", origin + f"/profiles/{profile}")
                    or binding["active"] != binding["remote_release"]):
                raise InputError("The restored publication binding differs from the approved target.")
            if binding["origin"] == origin + "/s":
                link = store.link(profile, "s")
                token = link and state.vault.open(profile, "homepage-link-s", link[0])
                if not token or store.linked_profile("s", sha256(token.encode("ascii")).digest()) != profile:
                    raise InputError("The restored catalog link could not be verified.")
            with store.db() as db:
                batch = db.execute("""SELECT saved_version, after_digest FROM home_batches
                    WHERE profile=? AND status='published' AND next_snapshot=? AND saved_version IS NOT NULL
                    ORDER BY id DESC LIMIT 1""", (profile, binding["remote_release"])).fetchone()
            latest = ConfigClient(credential["url"], credential["uuid"], credential["password"], timeout=12).load()
            if (not batch or batch["saved_version"] != config_version(latest)
                    or batch["after_digest"] != digest(latest)):
                raise InputError("The remote configuration differs from this backup. Keep schedules paused.")
        except (ConfigError, OSError) as exc:
            raise InputError("Could not verify the restored AIOMetadata configuration.") from exc


def rotation_budget(due):
    """Provider requests one scheduled rotation preparation may use for the groups that are due: the same
    capacity-aware allowance as a Studio preview (P11.7). It is a ceiling, not a target: warming stops as soon as
    every shelf is verified, and cached responses cost nothing."""
    extra = sum(capacity_cost(g["settings"] | r["overrides"]) for g in due for r in g["rows"])
    rows = sum(len(g["rows"]) for g in due)
    return max(180, min(520 + extra, 52 * rows + extra))


def materialize(config, result, history):
    if not config["rows"]:
        raise InputError(f"{config['name']} needs at least one catalog.")
    if not result or result["id"] != config["id"]:
        raise InputError(f"{config['name']} has no prepared preview.")
    definitions = config["rows"]
    if [row["id"] for row in definitions] != [row["id"] for row in result["rows"]]:
        raise InputError(f"{config['name']} changed since this preview. Generate it again.")
    group = {key: result[key] for key in ("id", "name", "policy", "hours", "generation")}
    if result.get("source"):
        group["source"] = result["source"]            # P11.9: which release and library generated it
    if config.get("standalone"):
        group["standalone"] = True
    if result.get("ai"):
        group["ai"] = result["ai"]
    group["rows"] = []
    group["notices"] = {}
    group["explanations"] = {}
    for definition, row in zip(definitions, result["rows"]):
        options = config["settings"] | definition["overrides"]
        items = row["items"]
        # Best effort: a partially filled shelf is a valid result. Only a shelf without any title, or one that is not
        # a complete preview result, waits for another preview.
        if (row["type"] != definition["type"] or row["status"] not in {"fresh", "fallback", "manual", "snapshot", "last_good"}
                or not items):
            if row.get("attribution", {}).get("status") in {
                "minimum_unmet", "minimum_unreachable", "theme_unverified", "ai_unavailable", "no_verified_core",
            }:
                raise InputError(f"{row['name']} is held. {row['message']}")
            raise InputError(f"{row['name']} has no verified titles yet. Generate the preview again or broaden its filters.")
        metas = []
        for item in items:
            identifier, kind = item["id"], item["type"]
            meta = {"id": identifier, "type": kind, "name": item["name"], "posterShape": "poster"}
            if item.get("year"):
                meta["releaseInfo"] = str(item["year"])
            artwork = art_url(item.get("poster"))
            if artwork.startswith("/assets/posters/"):
                meta["previewPoster"] = artwork
            if not artwork.startswith("https://"):
                artwork = decorate({"id": identifier, "poster": ""})["poster"]
            if artwork:
                meta["poster"] = artwork
            metas.append(meta)
        try:
            validate_snapshot((Row(row["id"], row["type"], True),), {row["id"]: {"name": row["name"], "metas": metas}})
        except RotationError as error:
            raise InputError(str(error)) from None
        group["rows"].append({key: row[key] for key in ("id", "type", "name", "mode")} | {"metas": metas})
        if row.get("standard_auto") is True:
            group["rows"][-1]["standard_auto"] = True
        if row.get("message"):
            group["notices"][row["id"]] = row["message"]
        if row.get("explanation") or row.get("why"):
            # Per-item tracker links are private to the owner's preview.
            explanation = row.get("explanation") or {"reason": row["why"]}
            group["explanations"][row["id"]] = {k: v for k, v in explanation.items() if k != "simkl_links"}
    group["history"] = [entry for entry in history if entry["group"] == config["id"]
                        and entry["generation"] <= group["generation"]]
    for row in result["rows"]:
        attribution = (row.get("explanation") or {}).get("attribution") or {}
        records = [entry for entry in group["history"] if entry["row_key"] == row["id"]]
        record = max(records, key=lambda entry: entry["generation"], default=None)
        proof = (record or {}).get("provenance", {}).get("editorial_snapshot")
        ids = [item["id"] for item in row["items"]]
        if not attribution.get("ai_selected") and not (
                proof and (proof["ids"] == ids or record["generation"] == group["generation"])):
            continue
        expected = {"name": row["name"], "ids": ids, "reason": (row.get("explanation") or {}).get("reason")}
        if proof != expected or record["provenance"]["editorial"] != attribution:
            raise InputError(f"{row['name']} changed after editorial verification. Generate a new preview.")
    return group


class Publication:
    def __init__(self, state, preview, store, *, approved=None, origin=None, clock=time.time):
        self.state, self.preview, self.clock = state, preview, clock
        self.store = store
        self.approved = approved
        self.origin = origin
        self.catalog_access = CatalogAccess(lambda: self.origin)
        self._review_key = secrets.token_bytes(32)

    def _destination(self, profile):
        credential = self.state.secret(profile, "aiometadata") if self.connected(profile) else None
        try:
            current = test_target(credential["url"], credential["uuid"]) if credential else None
        except ConfigError:
            # A previously valid Docker origin can be disabled by the operator.
            # Keep the Studio usable while requiring validation before any writes.
            current = None
        return credential, current

    def connection(self, profile):
        if self.approved is None or not self.origin:
            return None
        credential, current = self._destination(profile)
        return credential if current == self.approved else None

    def not_approved(self, profile):
        """Connected but not the operator-approved configuration: say which one is waiting (fingerprint prefix)."""
        identity = self.state.integrations(profile).get("aiometadata", {}).get("fingerprint")
        if identity and self.approved is None:
            return f"This AIOMetadata configuration is awaiting operator approval (fingerprint {identity[:12]}…)."
        if identity and self.approved is not None and identity != self.approved[3]:
            return (f"This AIOMetadata configuration (fingerprint {identity[:12]}…) is not the one approved for "
                    "publication.")
        return NOT_APPROVED

    def connected(self, profile):
        return self.state.integrations(profile).get("aiometadata", {}).get("connected") is True

    def can_sync(self, profile):
        binding = self.store.binding(profile)
        if not binding or not binding["sync_enabled"] or self.state.recovery_pending():
            return False
        credential = self.connection(profile)
        return bool(credential and binding["target"] == _binding_target(self.approved, credential)
                    and self._same_catalog_origin(profile, binding))

    def _same_catalog_origin(self, profile, binding):
        base = (self.origin or "").rstrip("/")
        return bool(base and binding["origin"] in (base + "/s", base + f"/profiles/{profile}"))

    def destination(self, profile):
        """Expose review information, never a feed capability, full UUID or operator credentials."""
        binding = self.store.binding(profile)
        pending = self.store.open_batch(profile)
        switching = bool(pending and pending["mode"] == "switch")
        staged = self.store.pending_switch(profile) if switching else None
        credential, current = self._destination(profile)
        target = _binding_target(current, credential) if current else None
        approved = bool(current and current == self.approved and self.origin)
        changed = bool(current and binding and binding["target"] and binding["target"] != target)
        origin_ok = not binding or not binding["origin"] or self._same_catalog_origin(profile, binding)
        recovery = self.state.recovery_pending()
        direct = approved and not changed and origin_ok and not switching and not recovery
        can_reconcile = bool(pending and approved and origin_ok and (
            (switching and staged and staged["target"] == target and staged["previous_target"] == binding["target"]
             and staged["origin"] == self.origin.rstrip("/") + "/s") or (not switching and not changed)))
        result = {"enabled": direct, "direct_active": bool(direct and binding and binding["sync_enabled"]),
                  "catalog_check": self.catalog_access.status(profile) if current else None,
                  "configuration_approved": approved, "configuration_hint": current[3][:12] if current else None,
                  "destination_hint": _destination_hint(current) if current else None,
                  "switch_required": changed, "switch_pending": switching, "can_reconcile": can_reconcile}
        if credential and not current:
            reason = "This AIOMetadata address is no longer allowed. Check the server settings or disconnect it."
        elif not approved:
            reason = self.not_approved(profile) if credential else CONNECT_FIRST
        elif not origin_ok:
            reason = "Restore the original Curata catalog address before changing this homepage."
        elif switching:
            reason = "Check the pending switch before changing the published homepage."
        elif recovery:
            reason = "The restored workspace is paused for reconciliation."
        elif not changed:
            reason = None
        elif pending:
            reason = "Resolve the pending publication with the original configuration first."
        elif not result["destination_hint"]:
            reason = "Use a server address that can be displayed for review before switching configurations."
        elif binding["sync_enabled"] or not binding["active"] or binding["active"] != binding["remote_release"]:
            reason = "Disconnect and validate the new configuration after verifying the last publication."
        else:
            reason = "Review the switch in Integrations before publishing to this configuration."
            # A confirmation only applies to this connection, owner, release and binding.
            # Revalidating credentials, restarting or preparing another write invalidates it.
            with self.store.db() as db:
                journal = db.execute("SELECT max(id) FROM home_batches WHERE profile=?", (profile,)).fetchone()[0]
            revision = self.state.connection_revision(profile, "aiometadata")
            review = (profile, target, binding["target"], binding["origin"], binding["active"], journal, revision)
            result["switch_token"] = hmac.digest(self._review_key, repr(review).encode(), "sha256").hex()
        return result | {"block_reason": reason}

    def check_destination(self, profile, mode, active, switch_token=None):
        """Verify once before enqueueing, then again under the publication worker lock."""
        destination = self.destination(profile)
        if mode == "switch":
            if active is None or not isinstance(switch_token, str) or not switch_token:
                raise InputError("Review and confirm the switch from Integrations.")
            binding = self.store.binding(profile)
            expected = destination.get("switch_token")
            if (not expected or not re.fullmatch("[0-9a-f]{64}", switch_token)
                    or not secrets.compare_digest(switch_token, expected)
                    or not binding or active != binding["active"] or profile not in self.state.completed_owners()):
                raise Conflict("This switch is no longer available. Refresh Integrations and review it again.")
        elif mode in {"reconcile", "abandon"} and destination["can_reconcile"]:
            return
        elif not destination["enabled"]:
            raise Conflict(destination["block_reason"])

    def _token(self, profile):
        label = "homepage-link-s"
        stored = self.store.link(profile, "s")
        if stored is not None:
            return self.state.vault.open(profile, label, stored[0])
        token = secrets.token_urlsafe(32)
        digest = sha256(token.encode("ascii")).digest()
        sealed = self.state.vault.seal(profile, label, token)
        saved = self.store.save_link(profile, "s", digest, sealed)
        return self.state.vault.open(profile, label, saved)

    def catalog_response(self, raw_path):
        if raw_path.startswith(CHECK_PREFIX):
            return self.catalog_access.response(raw_path)
        if raw_path == "/health":
            return respond(self.store, raw_path)
        match = LINK.fullmatch(raw_path)
        if match:
            token, path, query = match.groups()
            link_digest = sha256(token.encode("ascii")).digest()
            profile = self.store.linked_profile("s", link_digest)
            if profile is None:
                version = re.match(r"/versions/([1-9][0-9]{0,17})/", path)
                if version:
                    profile = self.store.staged_profile(link_digest, int(version[1]))
            if profile is None:
                return not_found()
            route = f"/profiles/{profile}{path}"
            catalog = CATALOG.fullmatch(route)
            if catalog and catalog[2] is not None:
                return respond(self.store, route + (query or ""))
            return not_found()
        # Keep earlier direct registrations working through their immutable catalog URLs.
        path, _, _ = raw_path.partition("?")
        legacy = CATALOG.fullmatch(path)
        if legacy and legacy[2] is not None:
            binding = self.store.binding(legacy[1])
            if binding and binding["target"] and (binding["origin"] or "").endswith(f"/profiles/{legacy[1]}"):
                return respond(self.store, raw_path)
        return not_found()

    def disconnect(self, profile):
        try:
            with self.store.worker_lock():
                if self.state.recovery_pending():
                    raise InputError("Verify the restored workspace before disconnecting AIOMetadata.")
                running = self.state.latest(profile, "publication")
                if running and running["status"] in {"running", "queued"}:
                    raise InputError("Wait for the current publication before disconnecting AIOMetadata.")
                self.store.disable_sync(profile)
                self.state.set_integration(profile, "aiometadata", {}, remove=True)
                self.catalog_access.clear(profile)
        except (Busy, RotationError) as error:
            raise InputError(str(error)) from None

    def proposed(self, draft, job, active):
        if not job or job["revision"] != draft["revision"] or not job["payload"].get("draft"):
            raise InputError("Generate a proposed homepage from the current saved draft.")
        if job["payload"].get("release") != active:
            raise InputError("The published homepage changed. Generate a new proposed preview.")
        snapshot = job["payload"]["draft"]
        configs = draft["draft"]["groups"]
        if not configs:
            raise InputError("Add a group and catalog before publishing.")
        if [item["id"] for item in configs] != [item["id"] for item in snapshot["groups"]]:
            raise InputError("The proposed homepage does not match the current draft.")
        if getattr(self.preview, "editorial_operator", {}).get("publish") is not True and (snapshot.get("experimental") or any(
                (row.get("explanation") or {}).get("attribution", {}).get("ai_selected") or row.get("ai_request")
                for group in snapshot["groups"] for row in group["rows"])):
            raise InputError("Experimental editorial shelves are available for private preview only. "
                             "Generate a Standard preview to publish.")
        groups = [materialize(config, result, job["payload"].get("history", ()))
                  for config, result in zip(configs, snapshot["groups"])]
        return list(zip(groups, configs))

    def status(self, profile, draft, job):
        current = self.store.read(profile, cards=False)
        error = None
        try:
            self.proposed(draft, job, current["release"])
        except InputError as problem:
            error = str(problem)
        return {key: value for key, value in current.items() if key not in {"groups", "prepared"}} | self.destination(profile) | {
            "next_refresh": min((row["due"] for row in current["rotations"].values()
                                 if row["due"] is not None and not row.get("hold")), default=None),
            "proposed": job["id"] if not error else None, "reason": error,
        }

    def _stage_switch(self, profile, binding, target):
        old_link = self.store.link(profile, "s")
        previous = None
        legacy = binding["origin"].endswith(f"/profiles/{profile}")
        if legacy or old_link:
            old_token = None if legacy else self.state.vault.open(profile, "homepage-link-s", old_link[0])
            former = HomepagePublisher(self.store, profile, self.origin, None, self.clock,
                                       target=binding["target"], private_token=old_token)
            previous = former.registration_digest(binding["remote_release"])
        token = secrets.token_urlsafe(32)
        return token, {"previous_target": binding["target"], "previous_digest": previous, "target": target,
                       "digest": sha256(token.encode("ascii")).digest(),
                       "sealed": self.state.vault.seal(profile, "homepage-link-s", token)}

    def execute(self, profile, mode, active, report, *, revision=None, groups=(), group=None, switch_token=None):
        with self.store.worker_lock():
            return self._execute(profile, mode, active, report, revision, groups, group, switch_token)

    def _execute(self, profile, mode, active, report, revision, groups, group, switch_token):
        if mode not in {"reconcile", "abandon"} and self.state.recovery_pending():
            raise InputError("The restored workspace is paused for reconciliation.")
        if mode == "publish":
            current = self.preview.selection_source(profile, discovery_source())
            if any((g.get("source") or {}).get("library", "built-in") != current["library"]
                   or (g.get("source") or {}).get("retrieval") != current.get("retrieval")
                   or (g.get("source") or {}).get("page_selection") != current.get("page_selection")
                   or (g.get("source") or {}).get("tracker_revision") != current.get("tracker_revision")
                   for g, _ in groups):
                raise InputError("Discovery changed since the proposed homepage. Generate a new preview.")
        credential = self.connection(profile)
        binding = self.store.binding(profile)
        if not credential:
            raise InputError(self.not_approved(profile) if self.connected(profile) else CONNECT_FIRST)
        self.check_destination(profile, mode, active, switch_token)
        if mode in {"rotate", "tick", "rollback"} and not (binding and binding["sync_enabled"]):
            raise InputError("Resume automatic synchronization before changing the published homepage.")
        report(25, "Checking the AIOMetadata configuration")
        client = ConfigClient(credential["url"], credential["uuid"], credential["password"], timeout=12)
        # A receiver update can change outbound policy after setup. Check before staging a
        # link or a batch, but keep recovery of an existing, uncertain write independent.
        check = None
        if mode not in {"reconcile", "abandon"}:
            check = self.catalog_access.check(profile, client)
            if check["status"] == "blocked":
                raise InputError("No change sent. " + check["message"])
        # Keep the same local binding when approval comes from a UUID or a previously verified fingerprint.
        target = _binding_target(self.approved, credential)
        legacy = binding and (binding["origin"] or "").endswith(f"/profiles/{profile}")
        switch = None
        if mode == "switch":
            private_token, switch = self._stage_switch(profile, binding, target)
        elif mode in {"reconcile", "abandon"}:
            # Recovery never mints a link. A switch may still be staged with the
            # previous target and capability intact while we verify the candidate.
            staged = self.store.pending_switch(profile)
            stored = staged or self.store.link(profile, "s")
            private_token = self.state.vault.open(profile, "homepage-link-s", stored["sealed"]) if stored else None
            if staged and sha256(private_token.encode("ascii")).digest() != staged["digest"]:
                raise InputError("The pending switch's private feed could not be verified.")
        else:
            private_token = None if legacy else self._token(profile)
        publisher = HomepagePublisher(self.store, profile, self.origin, client, self.clock, target=target,
                                      private_token=private_token)
        configured = os.environ.get("CURATA_SNAPSHOT_DIR")
        snapshots = Path(configured) if configured else self.state.root / "publication-backups"
        before = None

        def checkpoint(config):
            nonlocal before
            if mode == "publish" and any(self.preview.selection_source(profile, discovery_source()).get(k) != current.get(k)
                                         for k in ("library", "retrieval", "page_selection", "tracker_revision")):
                raise RotationError("Discovery changed during publication. Generate a new preview.")
            try:
                if not configured:
                    snapshots.mkdir(mode=0o700, exist_ok=True)
                if not save_snapshot(config, snapshots, f"before-{mode}"):
                    raise OSError("Backup directory unavailable")
                before = config
            except (OSError, ValueError, TypeError) as exc:
                raise RotationError("No change sent. Check the private AIOMetadata backup directory.") from exc

        publisher.before_write = checkpoint
        result = publisher.execute(mode, expected=active, revision=revision, groups=groups, group=group, switch=switch)
        outcome = {"publication": result}
        if result == "published":
            # Reuse the verified response. An audit failure after commit must never invite another write.
            try:
                after = publisher.verified_config
                extra = {}
                if before is not None:
                    problems, added, removed = compare(before, after)
                    if configured or problems:
                        outcome["unrelated_unchanged"] = not problems
                    extra = {"unrelated_unchanged": not problems, "problems": problems,
                             "curata_added": len(added), "curata_removed": len(removed)}
                elif not configured:
                    snapshots.mkdir(mode=0o700, exist_ok=True)
                if not save_snapshot(after, snapshots, f"after-{mode}", extra):
                    raise OSError("Backup directory unavailable")
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                outcome["warning"] = "Published and verified. Check the post-publication backup before continuing."
                print(f"Post-publication audit failed after commit ({type(exc).__name__}).", flush=True)
            if check and check["status"] != "verified":
                outcome["warning"] = (outcome.get("warning", "Configuration published.") + " " + check["message"])
        return outcome

    def prepare(self, profile, report, *, group=None, force=False):
        selection = getattr(self.preview, "selection_library", None) is not None
        if selection and self.state.recovery_pending():
            raise InputError("The restored workspace is paused for reconciliation.")
        tasks = self.store.work(profile, int(self.clock()), group=group, force=force,
                                **({"include_peers": True} if selection else {}))
        if not tasks:
            raise InputError("Publish a homepage before preparing rotations, or resolve the pending publication.")
        configs = {item["id"]: item for item in self.state.draft_at(profile, tasks["revision"])["groups"]}
        history = {key: [RowResult.from_json(row) for row in values] for key, values in tasks["histories"].items()}
        work = sorted(tasks["groups"], key=lambda entry: (entry[1]["due"] is None, entry[1]["due"] or 0))
        # P11.7: the same capacity-aware budget as a Studio preview. A fixed 180 requests could not verify a new
        # 50-title theme, so every new theme came out short and the previous shelf was kept again and again.
        due = [configs[baseline["id"]] for _current, baseline in work if baseline["id"] in configs]
        requests = [rotation_budget(due)]
        for index, (current, baseline) in enumerate(work):
            key = baseline["id"]
            report(5 + int(90 * index / len(work)), f"Preparing {baseline['name']}")
            config = configs[key]
            try:
                options = {}
                references = history
                if selection:
                    # Use the reviewed release, including static selections. A later
                    # or held preparation cannot displace an earlier visible peer.
                    visible = tasks["visible"].copy()
                    references = history.copy()
                    for peer, planned in tasks["ready"].items():
                        if (baseline.get("due") is not None and planned.get("due") is not None
                                and planned["due"] <= baseline["due"]):
                            visible[peer] = planned
                            # A group prepared in an earlier job can be due on
                            # this tick. Reserve its actual headings and members
                            # in the native selector as well as the page editor.
                            if peer in tasks["ready_histories"]:
                                references[peer] = [RowResult.from_json(r) for r in tasks["ready_histories"][peer]]
                    options["visible_groups"] = list(visible.values())
                with fair_share(requests, config, due[index+1:]):
                    result, records = self.preview.prepare_group(profile, config, baseline, references, requests,
                                                                  self.clock(), **options)
                snapshot = materialize(config, result, [row.to_json() for row in records])
                if self.store.record_preparation(profile, current, snapshot, config, int(self.clock())):
                    history[key] = records
                    if selection:
                        tasks["ready"][key] = result
            except InputError as error:
                self.store.record_preparation(profile, current, baseline, config, int(self.clock()), error=str(error))
        return {"prepared": self.store.read(profile, cards=False)["rotations"]}
