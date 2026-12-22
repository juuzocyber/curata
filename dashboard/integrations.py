"""Provider connections for the dashboard. Tracker writes are limited to OAuth."""

from contextlib import contextmanager, nullcontext
from dataclasses import asdict
from hashlib import sha256
import os
import re
import sqlite3
import threading
import time

from config_api import ConfigClient, ConfigError, config_version
from discovery.ai.openrouter import AIError, OpenRouterClient, UrllibPostTransport
from discovery.ai.presets import DEFAULT_PRESET, PRESETS, PresetError, custom_model, from_dashboard
from discovery.credentials import CredentialError, classify, classify_openrouter
from discovery.model import MediaType
from discovery.net import CancelToken, ProviderError, RequestBudget, RetryPolicy, SystemClock, UrllibTransport
from discovery.storage import DiscoveryStore
from discovery.tmdb import TMDBClient
from rotation.store import RotationError
from tracker.enrichment import CachedTMDB
from tracker.http import TrackerError
from tracker.mdblist import MDBListProvider, MDBListRateLimited, MDBListUnauthorized
from tracker.oauth import AuthorizationExpired, Tokens, TraktOAuth, TraktSession
from tracker.pmdb import PublicMetaDBProvider, PublicMetaDBRateLimited, PublicMetaDBUnauthorized, key_identity
from tracker.simkl import SimklProvider, SimklRateLimited, SimklUnauthorized
from tracker.simkl_oauth import CLIENT_ID as SIMKL_CLIENT, SimklOAuth, verified_account
from tracker.store import TrackerStore
from tracker.sync import TrackerSync
from tracker.trakt import TraktProvider

from .draft import ART_PATH, InputError, choice, number, string
from .production_check import fingerprint, save_snapshot
from .state import Conflict


MODEL_ID = re.compile(r"[A-Za-z0-9_.:-]+/[A-Za-z0-9_.:/-]+\Z")
AI_CHOICE = ("preset", "model", "custom_model", "fallback", "notes")
KEY_TRACKERS = {"mdblist": "MDBList", "pmdb": "PublicMetaDB"}
ISOLATED_TRACKERS = {**KEY_TRACKERS, "simkl": "SIMKL"}
TRACKERS = frozenset({"trakt", *ISOLATED_TRACKERS})


def simkl_item_url(snapshot, key):
    """Expose only canonical SIMKL title links, including after restoring a local snapshot."""
    if snapshot and snapshot.get("provider") == "simkl":
        url = snapshot.get("simkl_urls", {}).get(str(key))
        if isinstance(url, str) and re.fullmatch(r"https://simkl\.com/(movies|tv|anime)/[1-9][0-9]*(/[a-z0-9-]+)?", url):
            return url
    return None


def _model_ids(node, found):
    """Model ids anywhere in OpenRouter's ZDR endpoint listing (its shape is not fixed)."""
    if isinstance(node, dict):
        for key in ("model_id", "model", "id", "slug"):
            if isinstance(node.get(key), str) and "/" in node[key]:
                found.add(node[key].split(":")[0])
        for value in node.values():
            _model_ids(value, found)
    elif isinstance(node, list):
        for value in node:
            _model_ids(value, found)


class EncryptedTokens:
    def __init__(self, state, profile):
        self.state, self.profile = state, profile

    def load(self):
        data = self.state.secret(self.profile, "trakt")
        return Tokens(**data) if data else None

    def save(self, tokens):
        # One sealed write, straight after Trakt answers: the refresh token that produced these is already spent.
        if not self.state.update_secret(self.profile, "trakt", asdict(tokens)):
            raise TrackerError("Trakt was disconnected while its authorization was being renewed.")

    @contextmanager
    def renewal(self):
        """Serialize renewals for this profile across threads and processes (a maintenance command included)."""
        lock = sqlite3.connect(self.state.private_dir(self.profile) / "trakt-renewal.lock", timeout=60)
        try:
            lock.execute("BEGIN IMMEDIATE")
            yield
        finally:
            lock.close()


class PendingTokens:
    def __init__(self, tokens):
        self.tokens = tokens

    def load(self):
        return self.tokens

    def save(self, tokens):
        self.tokens = tokens


APP_KEY = re.compile(r"[A-Za-z0-9_-]+")
RENEW_BEFORE = 86400


class DeviceClock(SystemClock):
    def __init__(self, cancelled):
        self.cancelled = cancelled

    def sleep(self, seconds):
        if self.cancelled.wait(seconds):
            raise TrackerError("Device authorization was cancelled.")


_PROVIDER_GUARDS = {}
_PROVIDER_GUARDS_LOCK = threading.Lock()


def _provider_guard(credential):
    """One rate limiter and one circuit breaker per TMDB credential for the whole process (rc.2).

    Previews, scheduled rotations and Trakt enrichment each build their own client; before rc.2 each also had its
    own limiter, so two concurrent jobs could send twice the intended rate, and an outage seen by one job did not
    pause the others. The limiter keeps the client's rate (4/s, burst 8); a 429 pauses every job."""
    identity = sha256(repr(sorted((credential or {}).items())).encode()).hexdigest()
    with _PROVIDER_GUARDS_LOCK:
        if identity not in _PROVIDER_GUARDS:
            probe = TMDBClient(None, None, SystemClock(), offline=True)
            _PROVIDER_GUARDS[identity] = (probe.limiter, probe.breaker)
        return _PROVIDER_GUARDS[identity]


def tmdb_client(cache, credential=None, *, budget=180, online=True):
    client = TMDBClient(cache, UrllibTransport() if online else None, SystemClock(),
                        budget=RequestBudget(budget), timeout=7, retry=RetryPolicy(max_attempts=2),
                        offline=not online, **(credential or {}))
    if online:
        client.limiter, client.breaker = _provider_guard(credential)
    return client


def poster_url(path):
    return f"https://image.tmdb.org/t/p/w500{path}" if isinstance(path, str) and ART_PATH.fullmatch(path) else ""


class Connections:
    def __init__(self, state, homepage=None):
        self.state = state
        self.homepage = homepage
        self.catalog_access = None
        self.devices = {}
        self.pmdb_retry = {}
        self.simkl = SimklOAuth()
        self.simkl_devices = {}
        self.simkl_retry = {}
        self.closing = False
        self.guard = threading.RLock()

    def status(self, profile):
        options = {name: {} for name in ("tmdb", *TRACKERS, "trakt_app", "openrouter", "aiometadata")}
        options.update(self.state.integrations(profile))
        if self.catalog_access and options["aiometadata"].get("connected"):
            check = self.catalog_access.status(profile)
            if check:
                options["aiometadata"]["catalog_check"] = check
        # Legacy workspaces had only Trakt. An explicit empty selection disables automatic fallback.
        options.setdefault("active_tracker", "trakt" if options["trakt"] else "")
        options.pop("tracker_revision", None)
        options.pop("questionnaire_revision", None)
        for name in ISOLATED_TRACKERS:
            options[name].pop("account_digest", None)
        retry = self.simkl_retry.get(profile, 0)
        if retry > time.time():
            options["simkl"]["retry_at"] = retry
        return options

    def tracker_revision(self, profile):
        with self.state.db() as db:
            row = db.execute("SELECT json_extract(settings, '$.tracker_revision') FROM profiles WHERE id=?",
                             (profile,)).fetchone()
            return row[0] if row else None

    def has_synced_tracker(self, profile):
        status = self.status(profile)
        tracker = status.get(status["active_tracker"], {})
        return bool(tracker.get("synced_at") and (tracker.get("connected") or tracker.get("cached")))

    def _connect_aiometadata(self, profile, form):
        from .publication import _binding_target, _test_origin

        base = string(form.get("url"), "AIOMetadata server URL", 400, minimum=1)
        uuid = string(form.get("uuid"), "configuration UUID", 36, minimum=1)
        password = form.get("password")
        if not isinstance(password, str) or not 1 <= len(password) <= 512:
            raise InputError("Enter the configuration password.")
        credential = {"url": base, "uuid": uuid, "password": password}
        try:
            client = ConfigClient(base, uuid, password, timeout=8)
            identity = fingerprint(uuid)
            target = _binding_target(_test_origin(base), credential)
            # Serialize credential replacement with publication, including its read-back.
            # A password refresh must remain possible for the exact pending destination.
            with self.homepage.worker_lock() if self.homepage else nullcontext():
                running = self.state.latest(profile, "publication")
                if running and running["status"] in {"queued", "running"}:
                    raise InputError("Wait for the current publication before validating AIOMetadata.")
                pending = self.homepage and self.homepage.open_batch(profile)
                binding = self.homepage and self.homepage.binding(profile)
                previous = self.state.secret(profile, "aiometadata")
                current = _binding_target(_test_origin(previous["url"]), previous) if previous else None
                if pending:
                    staged = self.homepage.pending_switch(profile)
                    expected = staged["target"] if staged else binding["target"] or current
                    if target != expected:
                        raise InputError("Resolve the pending publication before changing configurations.")
                elif self.state.recovery_pending():
                    if current != target or (binding and binding["target"] not in (None, target)):
                        raise InputError("Verify the restored workspace before changing configurations.")
                elif ((current and current != target)
                      or (binding and binding["sync_enabled"] and binding["target"] != target)):
                    raise InputError("Disconnect AIOMetadata first to pause rotations before changing configurations.")
                config = client.load()
                config_version(config)
                save_snapshot(config, os.environ.get("CURATA_SNAPSHOT_DIR"), "connected", {"fingerprint": identity})
                self.state.set_integration(profile, "aiometadata", {"connected": True, "fingerprint": identity},
                                           credential)
                if self.catalog_access:
                    self.catalog_access.check(profile, client)
        except (ConfigError, RotationError, ValueError) as error:
            if str(error) == "Configuration load returned HTTP 403.":
                raise InputError("The server refused validation (HTTP 403). Check the AIOMetadata address Curata "
                                 "can reach and the configuration credentials. No changes were saved.") from None
            raise InputError(str(error)) from None

    def test_catalog(self, profile):
        """Recheck the saved destination without replacing credentials or unpausing schedules."""
        try:
            with self.homepage.worker_lock():
                credential = self.state.secret(profile, "aiometadata")
                if not credential or not self.state.integrations(profile).get("aiometadata", {}).get("connected"):
                    raise InputError("Validate AIOMetadata before testing catalog access.")
                client = ConfigClient(credential["url"], credential["uuid"], credential["password"], timeout=8)
                self.catalog_access.check(profile, client)
        except (ConfigError, RotationError) as error:
            raise InputError(str(error)) from None
        return self.status(profile)

    def connect(self, profile, name, form):
        if name == "tmdb":
            value = string(form.get("credential"), "TMDB credential", 4096, minimum=1)
            try:
                credential = classify(value, "this form")
                cache = DiscoveryStore(":memory:")
                try:
                    payload = tmdb_client(cache, credential.client_kwargs(), budget=2).get(
                        "/authentication", ttl=None).data
                    if not isinstance(payload, dict) or payload.get("success") is not True:
                        raise InputError("TMDB did not accept this credential.")
                finally:
                    cache.close()
            except (ProviderError, CredentialError):
                raise InputError("TMDB could not validate this credential. Check it and try again.") from None
            with self.guard:
                self._idle_tracker(profile)
                self.state.set_integration(profile, name, {"connected": True, "kind": credential.kind},
                                           credential.client_kwargs())
        elif name == "aiometadata":
            self._connect_aiometadata(profile, form)
        elif name == "openrouter":
            self.openrouter(profile, form)
        else:
            raise InputError("Choose a supported integration.")
        return self.status(profile)

    def openrouter(self, profile, form):
        mode = choice(form.get("mode"), ("standard", "ai", "editorial"), "discovery mode")
        previous = self.status(profile)["openrouter"]
        privacy = choice(form.get("privacy", previous.get("privacy", "minimal")), ("minimal", "aggregate", "titles"),
                         "privacy level")
        budget = number(form.get("budget", previous.get("budget", 2.0)), "Monthly budget", 0, 1000, integer=False)
        options = {"mode": mode, "privacy": privacy, "budget": budget, "connected": bool(previous.get("connected"))}
        new_secret = None
        if mode != "ai":
            # Keep the last AI choice so switching back does not lose it; standard discovery ignores it.
            options |= {k: previous[k] for k in AI_CHOICE if k in previous}
        if mode == "editorial":
            options["privacy"] = "minimal"
        elif mode == "ai":
            preset = choice(form.get("preset", DEFAULT_PRESET), tuple(PRESETS), "AI preset")
            fallback = form.get("fallback", True)
            if type(fallback) is not bool:
                raise InputError("Choose whether to keep the fallback model.")
            options |= {"preset": preset, "fallback": fallback if PRESETS[preset].fallback else True}
            if preset == "custom":
                model = string(form.get("model", ""), "OpenRouter model ID", 160, minimum=1, pattern=MODEL_ID)
                entry, notes = self.price_model(model)
                options |= {"model": model, "custom_model": entry, "notes": notes}
            else:
                options["model"] = PRESETS[preset].primary
            try:
                from_dashboard(options)
            except PresetError as error:
                raise InputError(str(error)) from None
        if mode != "standard":
            supplied = string(form.get("credential", ""), "OpenRouter key", 300)
            if supplied:
                try:
                    credential = classify_openrouter(supplied, "this form")
                    client = OpenRouterClient(UrllibPostTransport(), credential.secret(), SystemClock(), timeout=8)
                    if not isinstance(client.get_json("/key", authorized=True).get("data"), dict):
                        raise ValueError("Invalid provider response")
                except (AIError, CredentialError, ValueError, OSError, AttributeError):
                    raise InputError("OpenRouter could not validate this key. Check it and try again.") from None
                new_secret = {"credential": credential.secret()}
                options["connected"] = True
            elif not options["connected"]:
                raise InputError("Enter an OpenRouter API key to validate the connection.")
        self.state.set_integration(profile, "openrouter", options, new_secret)

    @staticmethod
    def price_model(model):
        """Prices a custom model from OpenRouter's public listings (no key, no prompt content)."""
        client = OpenRouterClient(UrllibPostTransport(), "", SystemClock(), timeout=8)
        try:
            listing = client.get_json("/models").get("data")
            if not isinstance(listing, list):
                raise ValueError("Invalid provider response")
        except (AIError, ValueError, OSError, AttributeError):
            raise InputError("OpenRouter's model list is unavailable. Try again shortly.") from None
        try:
            zdr = set()
            _model_ids(client.get_json("/endpoints/zdr"), zdr)
        except (AIError, ValueError, OSError, AttributeError):
            zdr = set()
        try:
            return custom_model(model, listing, zdr or None)
        except PresetError as error:
            raise InputError(str(error)) from None

    def trakt_app(self, profile):
        """The owner's own Trakt application (Integrations › Trakt), sealed in the vault; None when not set."""
        return self.state.secret(profile, "trakt_app") if profile else None

    def tracker_available(self, profile=None):
        """A Trakt application is configured: the owner's own, else an operator default (TRAKT_CLIENT_ID)."""
        return bool(self.trakt_app(profile)) or bool(os.environ.get("TRAKT_CLIENT_ID"))

    def tracker_store(self, profile, name=None, *, provider=None):
        """Select only a provider's own file, with legacy Trakt paths kept intact."""
        settings = self.state.integrations(profile)
        selected = provider is None
        provider = provider or settings.get("active_tracker", "trakt")
        if provider in ISOLATED_TRACKERS:
            name = f"tracker-{provider}.sqlite3"
        elif not provider and settings.get("trakt"):
            # No selected tracker after disconnect. Never expose the inactive Trakt cache.
            name = "tracker-empty.sqlite3"
        else:
            name = name or settings.get("trakt", {}).get("store") or "tracker.sqlite3"
            if not re.fullmatch(r"tracker(?:-[0-9a-f]{12})?\.sqlite3", name):
                raise InputError("Unexpected tracker history location.")
        path = self.state.private_dir(profile) / name
        if path.is_symlink():
            raise InputError("Unexpected tracker history location.")
        store = TrackerStore(path)
        if selected and provider in ISOLATED_TRACKERS:
            # A restore must not pair one account's credential with another's local snapshot.
            binding = store.binding(profile)
            expected = settings.get(provider, {}).get("account_digest")
            if (not binding or binding["provider"] != provider
                    or not expected or binding["account_digest"] != expected):
                raise InputError(f"Check the {ISOLATED_TRACKERS[provider]} connection and refresh before using its history.")
        return store

    def oauth(self, clock=None, profile=None):
        app = self.trakt_app(profile)
        if app:
            return TraktOAuth(app["client_id"], app.get("client_secret") or None,
                              redirect_uri="urn:ietf:wg:oauth:2.0:oob", clock=clock)
        return TraktOAuth(os.environ.get("TRAKT_CLIENT_ID"), os.environ.get("TRAKT_CLIENT_SECRET"),
                          redirect_uri=os.environ.get("TRAKT_REDIRECT_URI", "urn:ietf:wg:oauth:2.0:oob"), clock=clock)

    def session(self, profile):
        """The stored authorization; renewed a day before it expires (background syncs run every 30 minutes)."""
        return TraktSession(self.oauth(profile=profile), EncryptedTokens(self.state, profile), renew_before=RENEW_BEFORE)

    def app_identity(self, profile):
        app = self.trakt_app(profile)
        client = app["client_id"] if app else os.environ.get("TRAKT_CLIENT_ID") or ""
        return sha256(client.encode()).hexdigest()[:12] if client else None

    def save_trakt_app(self, profile, form):
        """Save the owner's Trakt application. The client secret is optional and never returned; leaving it blank keeps
        the saved one for the same client ID. A different application invalidates the current authorization (tokens
        belong to the application that issued them): Curata forgets its tokens, never revokes anything, and keeps the
        saved preferences until a new authorization and a fresh sync succeed."""
        client_id = string(form.get("client_id"), "Trakt client ID", 128, minimum=20, pattern=APP_KEY)
        secret = form.get("client_secret") or ""
        if secret:
            secret = string(secret, "Trakt client secret", 128, minimum=20, pattern=APP_KEY)
        with self.guard:
            self._idle_tracker(profile)
            previous = self.trakt_app(profile) or {}
            if not secret and previous.get("client_id") == client_id:
                secret = previous.get("client_secret") or ""
            before = self.app_identity(profile)
            self.state.set_integration(profile, "trakt_app", {"configured": True, "client_hint": client_id[-4:],
                                                              "has_secret": bool(secret)},
                                       {"client_id": client_id, "client_secret": secret})
            trakt = self.status(profile)["trakt"]
            issued_by = trakt.get("app") or before          # the application that issued the current tokens
            if trakt.get("connected") and issued_by != self.app_identity(profile):
                self.state.delete_secret(profile, "trakt")
                self.state.set_integration(profile, "trakt", trakt | {"reauthorize": True})
        return self.status(profile)

    def authorize(self, profile, job, report):
        with self.guard:
            self._idle_tracker(profile)
            current = self.state.job(profile, job)
            if not current or current["status"] != "running":
                raise TrackerError("Device authorization was cancelled.")
            if not self.tracker_available(profile):
                raise InputError("Add your Trakt application in Integrations › Trakt before connecting.")
            previous = self.status(profile)["trakt"]
            if previous.get("connected") and not previous.get("reauthorize"):
                raise Conflict("Trakt is already connected. Use Refresh, or Disconnect to change accounts.")
            cancelled = threading.Event()
            self.devices[profile] = cancelled
        try:
            oauth = self.oauth(DeviceClock(cancelled), profile)
            tokens = PendingTokens(oauth.authorize(lambda url, code: report(
                25, "Waiting for device approval", {"url": url, "code": code})))
            if cancelled.is_set():
                raise TrackerError("Device authorization was cancelled.")
            account, username = TraktProvider(TraktSession(oauth, tokens)).account_details()
            with self.guard:
                if cancelled.is_set():
                    raise TrackerError("Device authorization was cancelled.")
                tracker = self.tracker_store(profile, provider="trakt")
                tracker.initialize()
                # Cached preferences stay in use (and keep their date) until a fresh sync succeeds; the background
                # sync starts within a minute because the saved preferences are older than 30 minutes.
                kept = {key: previous[key] for key in ("cached", "synced_at", "store") if key in previous}
                settings = kept | {"connected": True, "authorized_at": int(time.time()), "username": username,
                                   "app": self.app_identity(profile)}
                try:
                    tracker.bind(profile, TraktProvider.name, account)     # the same account: preferences continue
                except TrackerError:
                    # Another Trakt account than the saved preferences came from: its first sync goes to its own file,
                    # and Curata switches to it only when that sync succeeds (the saved preferences stay until then).
                    settings["pending_store"] = f"tracker-{sha256(account.encode()).hexdigest()[:12]}.sqlite3"
                self.state.set_integration(profile, "trakt", settings, asdict(tokens.tokens))
            return None
        finally:
            with self.guard:
                if self.devices.get(profile) is cancelled:
                    self.devices.pop(profile, None)

    def sync(self, profile, report, name=None, *, api_key=None, simkl_device=None):
        """A background job follows the active connection. Explicit sync selects a source on success."""
        with self.guard:
            status = self.status(profile)
            background = name is None
            name = name or status["active_tracker"]
            if self.state.recovery_pending():
                raise InputError("Complete recovery before updating tracker preferences.")
            if profile in self.devices:
                raise Conflict("Finish connecting Trakt before updating preferences.")
            if name not in TRACKERS:
                raise InputError("Connect a tracker before syncing preferences.")
            current = self.state.integrations(profile).get(name, {})
            if api_key is None and simkl_device is None and (not current.get("connected") or current.get("reauthorize")):
                raise InputError("Connect your tracker before syncing preferences.")
            switching = (name != status["active_tracker"] or not current.get("synced_at")
                         or bool(current.get("pending_store")))
        if name in KEY_TRACKERS:
            return self._sync_by_key(profile, report, name, current, api_key, switching)
        if name == "simkl":
            if background:
                # A queued automatic job may have been overtaken by a tracker change.
                return
            return self._sync_simkl(profile, report, current, simkl_device, switching)
        report(15, "Reading Trakt history and preferences")
        pending = current.get("pending_store")
        store = self.tracker_store(profile, pending, provider="trakt")
        try:
            provider = TraktProvider(self.session(profile), max_pages=120)
            result = self._read_tracker(profile, provider, store, force=switching)
        except AuthorizationExpired:
            with self.guard:
                self.state.set_integration(profile, "trakt", current | {"reauthorize": True})
            raise
        with self.guard:
            kept = {key: current[key] for key in ("authorized_at", "username", "app", "store") if key in current}
            if pending:
                kept["store"] = pending
            self._save_tracker(profile, name, kept | {"connected": True, "synced_at": result["as_of"]}, switching)

    def _read_tracker(self, profile, provider, store, *, force):
        cache = DiscoveryStore(self.state.private_dir(profile) / "discovery.sqlite3")
        try:
            credential = self.state.secret(profile, "tmdb")
            client = tmdb_client(cache, credential, online=bool(credential), budget=120)
            # Check current markers on explicit refresh, even immediately after onboarding.
            options = {"min_interval": 0} if provider.name in ("mdblist", "simkl") else {}
            return TrackerSync(store, provider, CachedTMDB(client), **options).run(profile, force=force)
        finally:
            cache.close()

    def simkl_client_id(self, profile, form):
        if "client_secret" in form:
            raise InputError("Use a public SIMKL AUTH V2 client ID only.")
        current = self.status(profile)["simkl"]
        if current.get("connected") and not current.get("reauthorize"):
            raise Conflict("SIMKL is already connected. Use Refresh, or Disconnect to change accounts.")
        value = form.get("client_id", "")
        if not value and current.get("connected"):
            value = (self.state.secret(profile, "simkl") or {}).get("client_id")
        return string(value, "SIMKL client ID", 128, minimum=1, pattern=SIMKL_CLIENT)

    def cancel_simkl(self, profile, job):
        with self.guard:
            waiting = self.simkl_devices.get(profile)
            if not waiting or waiting[0] != job:
                return {"requested": False}
            waiting[1].cancel("SIMKL approval was cancelled.")
            self.state.update_job(job, "running", "Cancelling SIMKL approval")
            return {"requested": True}

    def _authorize_simkl(self, profile, device, report):
        job, client_id = device
        cancel = CancelToken()

        def display(pin):
            with self.guard:
                cancel.raise_if_cancelled()
                report(10, "Waiting for SIMKL approval", pin)

        with self.guard:
            if self.closing:
                raise TrackerError("SIMKL approval was cancelled.")
            self.simkl_devices[profile] = job, cancel
        try:
            grant = self.simkl.authorize(client_id, display, cancel)
        finally:
            with self.guard:
                self.simkl_devices.pop(profile, None)
        if cancel.cancelled:
            self.simkl.revoke(grant)
            cancel.raise_if_cancelled()
        return grant

    def _renew_simkl(self, profile, secret):
        # Every SIMKL request runs under the profile's exclusive sync job. Refresh invalidates
        # the previous access token immediately, even if a following history read fails.
        renewed = self.simkl.refresh(secret)
        if not self.state.update_secret(profile, "simkl", renewed):
            raise TrackerError("SIMKL was disconnected while renewing access.")
        return renewed

    def _sync_simkl(self, profile, report, current, device, switching):
        if time.time() < max(current.get("retry_at", 0), self.simkl_retry.get(profile, 0)):
            raise InputError("SIMKL has limited requests. Please try again later.")
        if device and current.get("connected") and not current.get("reauthorize"):
            raise Conflict("SIMKL is already connected. Use Refresh, or Disconnect to change accounts.")
        store = self.tracker_store(profile, provider="simkl")
        previous = self.state.secret(profile, "simkl")
        fresh = None
        staged = False
        try:
            store.initialize()
            if device:
                fresh = self._authorize_simkl(profile, device, report)
                report(20, "Checking your SIMKL account")
                provider = SimklProvider(fresh["client_id"], fresh["access_token"])
                account, username = provider.account_details()
                secret = fresh | {"account": account}
                verified_account(secret)
            else:
                secret = previous
                account = verified_account(secret)
                username = current.get("username")
            try:
                digest = store.account_check(profile, "simkl", account)
                if current and current.get("account_digest") != digest:
                    raise TrackerError("SIMKL account mismatch.")
            except TrackerError:
                raise InputError("This is a different SIMKL account. Disconnect SIMKL before changing accounts.") from None

            report(30, "Reading SIMKL history and preferences")
            renewed = False
            if not device and secret["expires_at"] <= time.time() + RENEW_BEFORE:
                secret = self._renew_simkl(profile, secret)
                renewed = True
            while True:
                if not device:
                    provider = SimklProvider(secret["client_id"], secret["access_token"], verified_account=account)
                try:
                    result = self._read_tracker(profile, provider, store, force=bool(device))
                    break
                except SimklUnauthorized:
                    if device or renewed:
                        raise
                    secret = self._renew_simkl(profile, secret)
                    renewed = True
            staged = not current
            settings = {"connected": True, "synced_at": result["as_of"], "account_digest": digest,
                        "username": provider.username or username,
                        "authorized_at": int(time.time()) if device else current.get("authorized_at")}
            with self.guard:
                self._save_tracker(profile, "simkl", settings, switching, secret if device else None)
                self.simkl_retry.pop(profile, None)
        except SimklUnauthorized:
            if not device:
                self.state.set_integration(profile, "simkl", current | {"reauthorize": True})
            elif fresh:
                self.simkl.revoke(fresh)
            raise
        except SimklRateLimited as error:
            retry_at = time.time() + error.retry_after
            self.simkl_retry[profile] = retry_at
            if current:
                self.state.set_integration(profile, "simkl", current | {"retry_at": retry_at})
            if fresh:
                # Do not keep the unused grant or send another request during a provider backoff.
                raise InputError("SIMKL has limited requests. No new connection was saved. "
                                 "You can remove this approval in SIMKL Connected Apps.") from None
            raise
        except Exception:
            if staged:
                self._forget_account(profile, store)
            if fresh:
                self.simkl.revoke(fresh)
            raise
        if device and previous and previous.get("refresh_token") != secret["refresh_token"]:
            self.simkl.revoke(previous)

    def _sync_by_key(self, profile, report, name, current, api_key, switching):
        label = KEY_TRACKERS[name]
        report(10, f"Checking your {label} connection")
        retry = current.get("retry_at", 0)
        if name == "pmdb":
            retry = max(retry, self.pmdb_retry.get(profile, 0))
        if (api_key is None or name == "pmdb") and time.time() < retry:
            raise InputError(f"{label} has limited requests. Please try again later.")
        key = api_key or (self.state.secret(profile, name) or {}).get("credential")
        if not key:
            raise InputError(f"Enter your {label} API key.")
        store = self.tracker_store(profile, provider=name)
        staged = False
        try:
            store.initialize()
            if name == "pmdb":
                # No public account ID. Reject a changed key locally before reading anyone else's data.
                account = key_identity(key)
                provider = PublicMetaDBProvider(key)
                mismatch = "Disconnect PublicMetaDB to remove its saved history before using another key."
            else:
                provider = MDBListProvider(key)
                account, username = provider.account_details()
                mismatch = ("This key belongs to a different MDBList account. Disconnect MDBList "
                            "to remove the saved history before changing accounts.")
            try:
                digest = store.account_check(profile, name, account)
            except TrackerError:
                raise InputError(mismatch) from None
            if current and current.get("account_digest") != digest:
                raise InputError(mismatch)
            # PublicMetaDB has no activity markers. Its account() checks access before any feed is accepted.
            report(20, f"Reading {label} history and preferences")
            result = self._read_tracker(profile, provider, store, force=name == "pmdb" or api_key is not None)
            staged = not current
            settings = {"connected": True, "synced_at": result["as_of"], "account_digest": digest,
                        "authorized_at": int(time.time()) if api_key else current.get("authorized_at")}
            if name == "mdblist":
                settings["username"] = username
            with self.guard:
                self._save_tracker(profile, name, settings, switching, {"credential": key} if api_key else None)
                if name == "pmdb":
                    self.pmdb_retry.pop(profile, None)
        except (MDBListUnauthorized, PublicMetaDBUnauthorized):
            if api_key is None:
                with self.guard:
                    self.state.set_integration(profile, name, current | {"reauthorize": True})
            if name == "pmdb" and current:
                raise InputError("PublicMetaDB rejected the saved key. Restore access to this key or "
                                 "disconnect PublicMetaDB before entering another key.") from None
            raise
        except (MDBListRateLimited, PublicMetaDBRateLimited) as error:
            with self.guard:
                retry_at = time.time() + error.retry_after
                if name == "pmdb":
                    # Respect throttling even for a first connection, without storing an unverified key.
                    self.pmdb_retry[profile] = retry_at
                if api_key is None or (name == "pmdb" and current):
                    self.state.set_integration(profile, name, current | {"retry_at": retry_at})
            raise
        except Exception:
            # A failed first connection must not strand a private snapshot or block a later account.
            if staged:
                self._forget_account(profile, store)
            raise

    def _change_source(self, profile, *, questionnaire=False):
        """The same guard serializes job registration and selection, including background preparation."""
        for kind in ("publication", "rotation-prepare", "preview", "editor-preview"):
            job = self.state.latest(profile, kind)
            if job and job["status"] in ("queued", "running"):
                if questionnaire:
                    raise Conflict("Wait for the current preview or publication to finish before changing your answers.")
                raise Conflict("Wait for the current preview or publication to finish before changing trackers.")
        if self.homepage:
            try:
                self.homepage.discard_preparations(profile)
            except RotationError as error:
                if questionnaire:
                    raise Conflict("Finish or reconcile the pending publication before changing your answers.") from None
                raise Conflict(str(error)) from None

    def _save_tracker(self, profile, name, settings, switching, secret=None):
        if switching:
            self._change_source(profile)
        self.state.set_integration(profile, name, settings, secret, select_tracker=name if switching else None)

    @staticmethod
    def _forget_account(profile, store):
        if store.path.is_file():
            with store.lock(profile), store.db(write=True) as db:
                db.execute("PRAGMA secure_delete=ON")
                db.execute("DELETE FROM tracker_profiles WHERE profile=?", (profile,))

    def _idle_tracker(self, profile):
        current = self.state.latest(profile, "trakt-sync")
        if current and current["status"] in ("queued", "running"):
            raise Conflict("Wait for the current profile update to finish.")

    def favorites(self, profile, report, remove):
        from tracker.favorites import update
        with self.guard:
            status = self.status(profile)
            if status["active_tracker"] != "trakt":
                raise InputError("Choose Trakt as the active tracker to use Trakt favorites.")
            tracker = status["trakt"]
            if tracker.get("pending_store") or not tracker.get("synced_at") or profile in self.devices:
                raise InputError("Finish connecting Trakt and sync first.")
            if not remove and (self.state.recovery_pending() or not tracker.get("connected")
                               or tracker.get("reauthorize")):
                raise InputError("Complete recovery and refresh your Trakt connection first.")
            store = self.tracker_store(profile)
            provider = None if remove else TraktProvider(self.session(profile), max_pages=5)
        report(15, "Removing local favorites" if remove else "Reading favorites from Trakt")
        update(store, profile, provider)

    def enrich(self, profile, report, cancel):
        """Called inside the profile's exclusive sync job. Never opens a tracker session."""
        with self.guard:
            current = self.status(profile)
            tracker = current.get(current["active_tracker"], {})
            if profile in self.devices:
                raise InputError("Finish connecting Trakt before updating details.")
            if (self.state.recovery_pending() or not tracker.get("connected") or tracker.get("pending_store")
                    or tracker.get("reauthorize") or not tracker.get("synced_at")):
                raise InputError("Complete recovery and refresh your tracker connection first.")
            credential = self.state.secret(profile, "tmdb")
            if not current["tmdb"].get("connected") or not credential:
                raise InputError("Connect TMDB to fill in missing title details.")
            store = self.tracker_store(profile)
            binding = store.binding(profile) if store.path.is_file() else None
            if not binding or binding["provider"] != current["active_tracker"]:
                raise InputError("Refresh your tracker before updating title details.")
        report(12, "Checking cached details and filling gaps for movies and series")
        cache = DiscoveryStore(self.state.private_dir(profile) / "discovery.sqlite3")
        try:
            client = tmdb_client(cache, credential, budget=120)
            result = TrackerSync(store, None, CachedTMDB(client, cancel=cancel)).enrich(
                profile, expected_digest=binding["account_digest"])
            return {"coverage": result["coverage"], "requests": client.budget.used}
        finally:
            cache.close()

    def disconnect(self, profile, name):
        if name not in {"tmdb", *TRACKERS, "openrouter", "aiometadata", "trakt_app"}:
            raise InputError("Choose a supported integration.")
        if name == "trakt_app":
            with self.guard:
                if self.status(profile)["trakt"].get("connected"):
                    raise Conflict("Disconnect Trakt before removing its application.")
                self.state.set_integration(profile, name, {}, remove=True)
            return self.status(profile)
        grant = None
        with self.guard:
            select = None
            if name == "tmdb" or name in TRACKERS:
                self._idle_tracker(profile)
            if name == "simkl":
                if not self.state.recovery_pending() and self.status(profile)[name].get("retry_at", 0) <= time.time():
                    grant = self.state.secret(profile, name)
            if name == "trakt":
                pending = self.devices.get(profile)
                if pending:
                    pending.set()
                self.state.cancel_device(profile)
                pending = self.status(profile)["trakt"].get("pending_store")
                if pending:
                    self._forget_account(profile, self.tracker_store(profile, pending, provider=name))
            if name in TRACKERS:
                if name == self.status(profile)["active_tracker"]:
                    self._change_source(profile)
                    select = ""
                self._forget_account(profile, self.tracker_store(profile, provider=name))
            self.state.set_integration(profile, name, {}, remove=True, select_tracker=select)
        if grant:
            self.simkl.revoke(grant)
        return self.status(profile)

    def filter_options(self, profile, kind, media, region, query):
        credential = self.state.secret(profile, "tmdb")
        if not credential:
            return []
        cache = DiscoveryStore(self.state.private_dir(profile) / "discovery.sqlite3")
        client = tmdb_client(cache, credential, budget=3)
        try:
            if kind in {"languages", "countries"}:
                data = client.get(f"/configuration/{kind}", ttl=86400 * 7).data
                code = "iso_639_1" if kind == "languages" else "iso_3166_1"
                return [{"id": entry[code], "name": entry["english_name"]} for entry in data
                        if entry.get(code) and entry.get("english_name")]
            if kind == "providers":
                path = MediaType(media).tmdb_path
                data = client.get(f"/watch/providers/{path}", {"watch_region": region}, ttl=86400).data
                return [{"id": entry["provider_id"], "name": entry["provider_name"]} for entry in data.get("results", [])
                        if entry.get("provider_id") and entry.get("provider_name")]
            if len(query) < 2:
                return []
            data = client.get(f"/search/{kind}", {"query": query}, ttl=86400).data
            return [{"id": entry["id"], "name": entry["name"], "detail": entry.get("known_for_department", "")}
                    for entry in data.get("results", [])[:20] if entry.get("id") and entry.get("name") and not entry.get("adult")]
        except (ProviderError, AttributeError, TypeError, KeyError):
            raise InputError("TMDB filter choices are temporarily unavailable.") from None
        finally:
            cache.close()

    def search(self, profile, query, kind):
        credential = self.state.secret(profile, "tmdb")
        if credential is None:
            return []
        cache = DiscoveryStore(self.state.private_dir(profile) / "discovery.sqlite3")
        try:
            media_type = MediaType(kind)
            movie = kind == "movie"
            client = tmdb_client(cache, credential, budget=5)
            data = client.get(f"/search/{media_type.tmdb_path}", {"query": query, "include_adult": "false"}, ttl=86400).data
            return [{
                "id": f"tmdb:{row['id']}", "type": kind, "name": row["title" if movie else "name"],
                "year": str(row.get("release_date" if movie else "first_air_date") or "")[:4],
                "poster": poster_url(row.get("poster_path")),
            } for row in data.get("results", [])[:12]
                if type(row.get("id")) is int and row["id"] > 0 and row.get("title" if movie else "name")
                and not row.get("adult")]
        except (ProviderError, AttributeError, TypeError, KeyError):
            raise InputError("TMDB title search is temporarily unavailable.") from None
        finally:
            cache.close()
