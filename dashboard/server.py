"""Loopback dashboard and read-only catalog routes."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.parse import urlsplit

from config_api import ConfigError
from discovery import TMDB_ATTRIBUTION, explanations, guided
from discovery.ai.builder import ConfigurationProposer
from discovery.ai.config import LIVE_ENV
from discovery.ai.presets import describe as ai_presets
from discovery.net import CancelToken, Cancelled, SystemClock
from rotation.homepage import HomepageStore
from rotation.store import RotationError
from tracker.http import TrackerError
from tracker.pmdb import API_KEY as PMDB_KEY

from . import RELEASE, demo, questionnaire, templates
from .catalog_access import CHECK_PREFIX
from .draft import InputError, KEY, KINDS, SCHEMA, SETTINGS, choice, catalog_options, normalize, number, obj, setting, string
from .integrations import Connections, ISOLATED_TRACKERS, KEY_TRACKERS, TRACKERS
from .library import DiscoveryLibrary
from .preview import Preview, Snapshots, experimental_shelves
from .publication import CONNECT_FIRST, NOT_APPROVED, Publication
from .state import Conflict, SESSION_TTL, State, validate_password
from .themes import CURATED_ROTATIONS
from .proposals import build_proposal, proposal_configuration

WEB = Path(__file__).with_name("web")
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,47}\Z")
ASSET = re.compile(r"/(?:assets/(?:posters/)?[a-z0-9.-]+|(?:app|ui|builder|creation|visual|review|questionnaire|taste|recommendation-history|title-details|trailer-player|onboarding-preview)\.js|(?:styles|onboarding-preview|connections|taste|studio|editors|recommendation-history|title-details)\.css)\Z")
JOB_PATH = re.compile(r"/api/jobs/(j-[0-9a-f]{32})\Z")
EDITORIAL_DIAGNOSTICS_PATH = re.compile(r"/api/editorial-diagnostics/(j-[0-9a-f]{32})\Z")
INTEGRATION_PATH = re.compile(r"/api/integrations/(tmdb|trakt|trakt_app|mdblist|pmdb|simkl|openrouter|aiometadata)/(connect|disconnect|sync)\Z")
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".ico": "image/x-icon",
                 ".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".woff2": "font/woff2"}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; "
       "img-src 'self' https://image.tmdb.org https://images.metahub.space https://live.metahub.space; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


AI_COMING_SOON = {"build": "Build with AI is coming soon.", "discovery": "AI-Enhanced Discovery is coming soon."}


def ai_shelves(draft):
    """(group id, shelf id or None) for every group or shelf configured for AI-enhanced discovery."""
    found = set()
    for group in (draft or {}).get("groups", ()):
        if (group.get("settings") or {}).get("engine") == "ai":
            found.add((group.get("id"), None))
        for row in group.get("rows", ()):
            if (row.get("overrides") or {}).get("engine") == "ai" or row.get("mode") == "ai":
                found.add((group.get("id"), row.get("id")))
    return found


class WallClock(SystemClock):
    """The dashboard's injectable wall clock for the configuration proposer (its request date follows it)."""

    def __init__(self, wall):
        self.wall = wall

    def time(self):
        return self.wall()


class HttpError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


class Dashboard:
    evaluation = None
    evaluation_artwork = False  # The disposable rehearsal launcher can explicitly opt in.

    def __init__(self, root, *, rotation_db=None, rotation_profile=None, discovery_cache=None, demo_mode=False,
                 approved_target=None, catalog_origin=None, clock=time.time, ai_operator=None, ai_transport=None,
                 hold_shelf_changes=False, editorial_cores=None, editorial_operator=None, editorial_transport=None,
                 evaluation_library=None, standard_page_selection=False):
        if standard_page_selection and (self.evaluation or ai_operator or ai_transport or editorial_cores
                                        or (editorial_operator or {}).get("enabled") or editorial_transport):
            raise ValueError("Standard page selection requires a private Standard dashboard.")
        if self.evaluation and any((rotation_db, approved_target, catalog_origin, demo_mode, ai_operator,
                                    ai_transport, editorial_operator, editorial_transport)):
            raise ValueError("Operator integrations are unavailable in evaluation.")
        if evaluation_library and not self.evaluation:
            raise ValueError("Test libraries are restricted to evaluation.")
        self.state = State(root, isolated=self.evaluation == "personal")
        self.snapshots = Snapshots(rotation_db, rotation_profile)
        self.homepage = HomepageStore(self.state.root / "homepage.sqlite3", hold_shelf_changes=hold_shelf_changes)
        self.connections = Connections(self.state, self.homepage)
        # P11: optional discovery library; deterministic discovery whenever none is installed and ready
        if self.evaluation:
            source, pin = evaluation_library or (None, None)
            self.library = DiscoveryLibrary(self.state.root, source=str(source or ""), keys=[pin] if pin else [])
        else:
            self.library = DiscoveryLibrary(self.state.root)
        # AI operator settings come from the deployment only; none are passed today, so AI stays inactive.
        self.preview = Preview(self.state, self.connections, self.snapshots, discovery_cache, self.homepage,
                               ai_operator=ai_operator, ai_transport=ai_transport, editorial_cores=editorial_cores,
                               editorial_operator=editorial_operator, editorial_transport=editorial_transport)
        self.preview.semantic_rotations = self.library.rotations_use_library
        if standard_page_selection is True:
            self.preview.selection_library = self.library
        self.publication = Publication(self.state, self.preview, self.homepage, approved=approved_target,
                                       origin=catalog_origin, clock=clock)
        self.connections.catalog_access = self.publication.catalog_access
        self.demo_mode = demo_mode
        self.options = catalog_options() | {
            "templates": templates.LIBRARY, "group_templates": templates.GROUP_TEMPLATES,
            "group_interests": templates.INTERESTS, "curated_rotations": CURATED_ROTATIONS,
            "explanations": {"choices": explanations.CHOICES, "levels": explanations.LEVELS,
                             "strategy_note": explanations.STRATEGY_NOTE, "ratings_note": explanations.RATINGS_NOTE},
        }
        self.auth_guard = threading.Lock()
        from .title_details import Titles
        self.titles = Titles(self)
        self.artwork_guard = threading.Lock()
        self.artwork_retry = {}
        self.failures = []
        self.preview_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="homepage-preview")
        self.provider_workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="dashboard-provider")
        self.stopping = threading.Event()
        self.scheduler = None
        self.next_editorial_cleanup = 0
        self.editor_jobs = {}
        self.editor_requests = {}
        self.editor_guard = threading.RLock()
        self.review = None
        self.comparison = None
        if self.evaluation in {"personal", "synthetic"}:
            from .review import Review
            from .comparison import Comparison
            self.review = Review()
            self.comparison = Comparison()

    def close(self):
        self.stopping.set()
        if self.review:
            self.review.close()
            self.comparison.close()
        with self.editor_guard:
            for cancel in self.editor_jobs.values():
                cancel.cancel("Preview cancelled.")
        if self.scheduler:
            self.scheduler.join()
        with self.connections.guard:
            self.connections.closing = True
            for _, cancel in self.connections.simkl_devices.values():
                cancel.cancel("SIMKL approval was cancelled.")
            for pending in self.connections.devices.values():
                pending.set()
        self.preview_worker.shutdown(wait=True, cancel_futures=True)
        self.provider_workers.shutdown(wait=True, cancel_futures=True)
        self.library.close()

    def start_background(self):
        if self.evaluation:
            raise RuntimeError("Evaluation workspaces cannot run a scheduler.")
        def loop():
            while not self.stopping.wait(10):
                try:
                    self.background()
                except Exception as error:
                    print(f"Dashboard background check failed ({type(error).__name__}).", flush=True)

        self.scheduler = threading.Thread(target=loop, name="homepage-scheduler", daemon=True)
        self.scheduler.start()

    def background(self):
        now = int(self.publication.clock())
        if now >= self.next_editorial_cleanup:
            try:
                self.state.prune_editorial_diagnostics(now)
            except sqlite3.Error as error:
                print(f"Editorial diagnostic cleanup failed ({type(error).__name__}).", flush=True)
            self.next_editorial_cleanup = now + 3600
        if self.state.recovery_pending():
            return
        try:
            self.library.tick(now)
        except Exception as error:  # noqa: BLE001 - library maintenance never stops rotations
            print(f"Discovery library check failed ({type(error).__name__}).", flush=True)
        for profile in self.state.completed_owners():
            integrations = self.connections.status(profile)
            active = integrations["active_tracker"]
            tracker = integrations.get(active, {})
            # PublicMetaDB lacks activity markers. Avoid rereading the full history every half hour.
            interval = 6 * 3600 if active == "pmdb" else 1800
            # SIMKL allows a refresh in response to the owner's actions only. Rotation uses the saved snapshot.
            if (active != "simkl" and tracker.get("connected") and not tracker.get("reauthorize")
                    and now >= tracker.get("retry_at", 0)
                    and (active in KEY_TRACKERS or self.connections.tracker_available(profile))
                    and now - tracker.get("synced_at", 0) >= interval):
                self._background_job(profile, "trakt-sync", lambda report, profile=profile: self.connections.sync(profile, report),
                                     now, retry=1800 if active in KEY_TRACKERS else 300)
            work = self.homepage.background_work(profile, now)
            if not work or not self.publication.can_sync(profile):
                continue
            release, due, prepare = work
            if due:
                self._background_job(profile, "publication",
                                     lambda report, profile=profile, release=release: self.publication.execute(
                                         profile, "tick", release, report), now, retry=300)
            if prepare:
                self._background_job(profile, "rotation-prepare",
                                     lambda report, profile=profile: self.publication.prepare(profile, report),
                                     now, retry=60)

    def _background_job(self, profile, kind, task, now, *, retry):
        current = self.state.latest(profile, kind)
        if current and (current["status"] in {"queued", "running"} or
                        (current["status"] == "failed" and now - current["created"] < retry)):
            return
        try:
            self.start(profile, kind, 0, lambda _key, report: task(report))
        except Conflict:
            pass

    def account(self, route, form, *, require_code=False, session=None):
        if not self.auth_guard.acquire(blocking=False):
            raise HttpError(429, "An account request is running. Try again in a moment.")
        try:
            if route == "/api/logout-all":
                if not self.state.update_account(token=session):
                    raise HttpError(401, "Sign in again.")
                return ""
            now = time.monotonic()
            self.failures = [at for at in self.failures if now - at < 60]
            if len(self.failures) >= 6:
                raise HttpError(429, "Too many account attempts. Try again in one minute.")
            password = form.get("password")
            if route == "/api/account/password":
                validate_password(password, form.get("confirm"))
                if not self.state.update_account(token=session, current=form.get("current_password"), password=password):
                    self.failures.append(now)
                    raise HttpError(403, "Check your current password or sign in again.")
                self.failures.clear()
                return ""
            username = string(form.get("username"), "username (3–48 letters, numbers, dots, dashes or underscores)",
                              48, minimum=3, pattern=IDENTIFIER)
            if not isinstance(password, str) or not 1 <= len(password) <= 256:
                raise InputError("Enter a password of up to 256 characters.")
            if route == "/api/setup":
                if self.state.has_owner():
                    raise Conflict("The owner account already exists. Sign in to continue.")
                validate_password(password, form.get("confirm"))
                result = self.state.setup(username, password, demo.starter() if self.demo_mode else None,
                                          require_code=require_code, code=form.get("setup_code"))
                if not result:
                    self.failures.append(now)
                    raise HttpError(403, "Enter a valid setup code from the Curata host. Codes expire in 15 minutes.")
                self.failures.clear()
                return result
            token = self.state.login(username, password)
            if token is None:
                self.failures.append(now)
                raise HttpError(401, "The username or password was incorrect.")
            self.failures.clear()
            return token
        finally:
            self.auth_guard.release()

    def start(self, profile, kind, revision, work, *, cancel=None, request_key=None):
        # Register before a tracker change checks for in-flight generation or publication.
        with self.connections.guard:
            key = self.state.start_job(profile, kind, revision)
        if cancel:
            with self.editor_guard:
                self.editor_jobs[key] = cancel
                if request_key is not None:
                    self.editor_requests[request_key] = key

        def report(progress, message, data=None):
            self.state.update_job(key, "running", message, progress, data)

        def run():
            report(3, "Starting")
            try:
                if cancel:
                    cancel.raise_if_cancelled()
                data = work(key, report)
                if cancel:
                    cancel.raise_if_cancelled()
            except (InputError, TrackerError, ConfigError, RotationError, Cancelled) as error:
                self.state.update_job(key, "failed", str(error))
            except Exception as error:
                print(f"Dashboard {kind} failed ({type(error).__name__}).", flush=True)
                self.state.update_job(key, "failed", "The operation could not finish. Try again.")
            else:
                self.state.update_job(key, "done", "Ready", 100, data)
            finally:
                if cancel:
                    with self.editor_guard:
                        self.editor_jobs.pop(key, None)
                        if self.editor_requests.get(request_key) == key:
                            self.editor_requests.pop(request_key, None)

        worker = self.preview_worker if kind in {"preview", "editor-preview", "rotation-prepare"} else self.provider_workers
        worker.submit(run)
        return {"id": key, "kind": kind, "status": "queued"}

    def public_job(self, job):
        if job is None:
            return None
        safe = {k: job[k] for k in ("id", "kind", "status", "revision", "message", "progress")}
        payload = job["payload"]
        if payload and job["kind"] == "trakt-sync" and payload.get("provider") == "simkl":
            if job["status"] == "running" and payload.get("expires_at", 0) > time.time():
                safe["result"] = {key: payload[key] for key in ("provider", "url", "code", "interval", "expires_at")}
            return safe
        if payload:
            safe["result"] = {k: payload[k] for k in ("draft", "next", "url", "code", "publication", "prepared", "partial",
                                                                     "unrelated_unchanged", "warning") if k in payload}
        return safe

    def ai_features(self, profile, integrations=None):
        """Availability of each AI feature, decided by the deployment first and the owner second:

        ``coming_soon``    the deployment has no live AI capability (no operator transport and live switch; AI-Enhanced
                           Discovery also needs the TMDB provider permission confirmed). Nothing AI can be chosen.
        ``not_connected``  available, but OpenRouter is not connected.
        ``disabled``       connected, but the owner chose standard discovery.
        ``available``      usable now.
        Tests and demos with a simulated transport count as capable and connected."""
        options = (integrations or self.connections.status(profile))["openrouter"]
        operator, simulated = self.preview.ai_operator, self.preview.ai_transport is not None
        live = simulated or (operator.get("transport") == "openrouter" and os.environ.get(LIVE_ENV) == "1")
        capable = {"build": live, "discovery": live and (simulated or operator.get("tmdb_permission_confirmed") is True)}

        def state(feature):
            if not capable[feature]:
                return "coming_soon"
            if not simulated and not options.get("connected"):
                return "not_connected"
            return "available" if options.get("mode") == "ai" else "disabled"
        return {feature: state(feature) for feature in capable}

    def require_ai(self, profile, feature):
        if self.ai_features(profile)[feature] == "coming_soon":
            raise HttpError(403, AI_COMING_SOON[feature])

    def view(self, user):
        profile = user["profile"]
        integrations = self.connections.status(profile)
        runtime = self.preview.ai_runtime(profile)
        proposal_runtime, proposal_reason = self.preview.configuration_runtime(profile)
        proposal_status = ("inactive" if proposal_runtime is None else
                           "simulation" if self.preview.ai_transport is not None else "available")
        rotation_available = bool(runtime.configured and (self.preview.ai_transport is not None or
                                  runtime.ai.live_allowed() and runtime.ai.tmdb_permission_confirmed and
                                  integrations["openrouter"].get("connected")))
        return {"user": user["username"], "step": user["step"], "completed": bool(user["completed"]),
                **({"evaluation": self.evaluation} if self.evaluation else {}),
                **({"discovery_comparison": True} if self.comparison is not None
                   and user["first_owner"] == 1 and user["completed"] else {}),
                **({"evaluation_artwork": True} if self.evaluation == "synthetic" and self.evaluation_artwork is True else {}),
                "recovery_pending": self.state.recovery_pending(),
                **({"questionnaire": questionnaire.read(self.state, profile)} if user["first_owner"] == 1 else {}),
                "taste_available": user["first_owner"] == 1 and bool(user["completed"]),
                "integrations": integrations, "trakt_available": self.connections.tracker_available(profile),
                "trakt_job": self.public_job(self.state.latest(profile, "trakt-device")),
                "sync_job": self.public_job(self.state.latest(profile, "trakt-sync")),
                "attribution": TMDB_ATTRIBUTION, "ai_presets": ai_presets(), "ai_runtime": runtime.status.to_json(),
                "configuration_proposal": proposal_status, "configuration_proposal_reason": proposal_reason,
                "ai_rotation_available": rotation_available, "ai_features": self.ai_features(profile, integrations),
                "experimental_editorial": self.preview.editorial_allowed(profile, "draft"),
                "experimental_ai": (self.preview.editorial_status(profile)
                                    if self.preview.editorial_allowed(profile, "draft") else None),
                "library": self.library.status()}

    def _history_starter(self, profile):
        """Read the active local snapshot only. Expose counts, never the underlying history."""
        from discovery.starter_plan import plan
        from tracker.preferences import TrackerSignals
        if not self.connections.has_synced_tracker(profile):
            return None, None
        try:
            signals = TrackerSignals(self.connections.tracker_store(profile)).load(profile)
        except (OSError, sqlite3.Error, TrackerError, KeyError, TypeError, ValueError, AttributeError):
            # An unavailable local cache must leave both ordinary starter choices usable.
            return None, None
        base = templates.personalized()
        candidate = plan(base, signals)
        if base == candidate:
            return None, None

        def counts(layout):
            kinds = [row["type"] for group in layout["groups"]
                     if group["settings"]["intent"] in ("for_you", "discover") for row in group["rows"]]
            return {kind: kinds.count(kind) for kind in KINDS}

        return candidate, {"personalized": counts(base), "history": counts(candidate)}

    def get(self, path, user):
        profile = user["profile"]
        if path == "/api/recommendation-history":
            self.require_owner(user)
            from .recommendation_history import describe
            return describe(self, profile)
        if path == "/api/titles/feedback":
            self.require_owner(user)
            from . import title_feedback
            return title_feedback.public(*title_feedback.read(self.state, profile))
        if path == "/api/taste/interests":
            self.require_owner(user)
            from . import taste_adjustments
            return taste_adjustments.describe(self, profile)
        if path == "/api/taste/questionnaire":
            self.require_questionnaire_owner(user)
            return questionnaire.read(self.state, profile, full=True)
        if path == "/api/taste":
            self.require_owner(user)
            from .taste import describe
            result = describe(self, profile)
            if result["state"] != "switching":
                result["questionnaire"] = questionnaire.read(self.state, profile)
            return result
        if path == "/api/draft":
            result = self.state.draft(profile) | {"options": self.options, "backups": self.state.draft_backups(profile)}
            if (result["revision"] == 1 and not result["draft"]["groups"]
                    and user["first_owner"] == 1 and user["completed"]
                    and not self.homepage.read(profile, cards=False)["release"]):
                with self.connections.guard:
                    _, mix = self._history_starter(profile)
                if mix:
                    result["starter_mix"] = mix
            return result
        if path == "/api/snapshots":
            if user["first_owner"] != 1:
                return {"groups": [], "prepared": [], "synced": False}
            home = self.homepage.read(profile)
            if home["release"] is not None:
                return {"groups": home["groups"], "prepared": home["prepared"], "synced": True}
            return self.snapshots.read()
        if path == "/api/publication":
            self.require_owner(user)
            draft = self.state.draft(profile)
            preview = self.latest_preview(profile, draft["revision"], status="done")
            result = self.publication.status(profile, draft, preview)
            if self.evaluation:
                result.update(enabled=False, block_reason="Private preview only. Publishing and scheduled writes are disabled.")
            return result | {"job": self.public_job(self.state.latest(profile, "publication")),
                             "preparation": self.public_job(self.state.latest(profile, "rotation-prepare"))}
        if path == "/api/preview/latest":
            revision = self.state.draft(profile)["revision"]
            running = self.latest_preview(profile, revision)
            done = self.latest_preview(profile, revision, status="done")
            return {"latest": self.public_job(running), "finished": self.public_job(done)}
        match = EDITORIAL_DIAGNOSTICS_PATH.fullmatch(path)
        if match:
            if user["first_owner"] != 1 or not user["completed"]:
                raise HttpError(403, "Experimental AI diagnostics are available to the workspace owner.")
            audit = self.state.editorial_diagnostics(profile, match[1])
            if audit is None:
                raise HttpError(404, "This preview has no retained diagnostics.")
            return audit
        match = JOB_PATH.fullmatch(path)
        if match:
            job = self.public_job(self.state.job(profile, match[1]))
            if not job or (not self.preview.editorial_allowed(profile, "draft")
                           and ((job.get("result") or {}).get("draft") or {}).get("experimental")):
                raise HttpError(404, "This job is no longer available.")
            return job
        raise HttpError(404, "Page unavailable.")

    def latest_preview(self, profile, revision, *, status=None):
        return self.state.latest(profile, "preview", revision, status=status,
                                 standard_only=not self.preview.editorial_allowed(profile, "draft"))

    def editor_proposal(self, profile, form):
        offline = form.get("offline", False)
        if type(offline) is not bool:
            raise InputError("Choose whether to request an AI suggestion.")
        if form.get("usage") == "evolve":
            self.require_ai(profile, "discovery")
        has_tracker = self.connections.has_synced_tracker(profile)
        options = {"tracker_connected": has_tracker, "strategy_preferences": True, "exclusions": True,
                   "review_suggestions": True, "clock": WallClock(lambda: self.publication.clock())}
        local = ConfigurationProposer(**options)
        runtime = None if offline else self.preview.configuration_runtime(profile)[0]
        if runtime is None:
            return build_proposal(local, form) | {"source": "deterministic"}
        from discovery.ai.privacy import PrivateTitles
        from tracker.preferences import TrackerSignals
        with closing(self.preview._cache(profile)) as store:
            private = PrivateTitles()
            if has_tracker:
                source = TrackerSignals(self.connections.tracker_store(profile))
                try:
                    private = PrivateTitles(source.load(profile), names=source.watched_titles(profile), store=store,
                                            now=options["clock"].time())
                except Exception:  # keep the description local if the history check cannot be performed
                    private = PrivateTitles(available=False)
            proposer = ConfigurationProposer(runtime, store=store, private_titles=private, **options)
            try:
                result = build_proposal(proposer, form)
            except (InputError, TypeError):
                # A provider reply may fail validation after the local interpretation has succeeded.
                if not proposer.last.get("request"):
                    raise
                result = None
        if result is not None and proposer.last.get("source") != "ai":
            return result | {"source": "deterministic"}
        fallback = build_proposal(local, form)
        if result is None or proposal_configuration(result) == proposal_configuration(fallback):
            return fallback | {"source": "deterministic"}
        return result | {"source": "simulation" if self.preview.ai_transport is not None else "ai"}

    def post(self, path, user, form):
        profile = user["profile"]
        if path in {"/api/titles/detail", "/api/titles/provider", "/api/titles/feedback"}:
            self.require_owner(user)
            return {"/api/titles/detail": self.titles.detail, "/api/titles/provider": self.titles.provider,
                    "/api/titles/feedback": self.titles.update}[path](profile, form)
        if path == "/api/taste/artwork":
            self.require_owner(user)
            if self.evaluation and self.evaluation != "personal":
                raise HttpError(403, "Metadata updates are disabled in offline review.")
            from .taste import hydrate_artwork
            return hydrate_artwork(self, profile, form)
        if path == "/api/taste/interests":
            self.require_owner(user)
            if self.evaluation:
                raise HttpError(403, "Preferences are read-only during this comparison.")
            from . import taste_adjustments
            return taste_adjustments.save(self, profile, form)
        if path == "/api/taste/questionnaire":
            self.require_questionnaire_owner(user)
            return questionnaire.save(self, profile, form)
        if path == "/api/discovery-comparison" and self.comparison is not None:
            self.require_owner(user)
            return self.comparison.run(self, profile, form)
        if path == "/api/review" and self.review is not None:
            self.require_owner(user)
            return self.review.run(self, profile, form)
        if self.evaluation:
            if path == "/api/publication" or path.startswith(("/api/integrations/aiometadata",
                                                               "/api/integrations/openrouter")):
                raise HttpError(403, "This workspace only supports Standard previews and simulations.")
            if path.startswith("/api/integrations/"):
                if self.evaluation != "personal":
                    raise HttpError(403, "Provider connections are disabled in this offline workspace.")
                if path in ("/api/integrations/tmdb/connect", "/api/integrations/trakt/connect",
                            "/api/integrations/mdblist/connect", "/api/integrations/pmdb/connect",
                            "/api/integrations/simkl/connect"):
                    if form.get("approve_reads") is not True:
                        raise HttpError(403, "Confirm provider access in the private workspace first.")
                    form = {k: v for k, v in form.items() if k != "approve_reads"}
        if path in {"/api/taste/enrich", "/api/taste/cancel", "/api/taste/favorites"}:
            self.require_owner(user)
            if self.evaluation and self.evaluation != "personal":
                raise HttpError(403, "Metadata updates are disabled in offline review.")
            if path.endswith("/cancel"):
                job = self.state.latest(profile, "trakt-sync")
                with self.editor_guard:
                    token = self.editor_jobs.get(job["id"]) if job and job["id"] == form.get("id") else None
                    if token:
                        token.cancel("Title update stopped.")
                return {"requested": bool(token)}
            if path.endswith("/favorites"):
                remove = form.get("remove") is True
                if not remove and form.get("approve_reads") is not True:
                    raise InputError("Confirm the optional Trakt read first.")
                return self.start(profile, "trakt-sync", 0,
                                  lambda _key, report: self.connections.favorites(profile, report, remove))
            if form.get("approve_reads") is not True:
                raise InputError("Confirm the TMDB detail check first.")
            cancel = CancelToken()
            return self.start(profile, "trakt-sync", 0,
                              lambda _key, report: self.connections.enrich(profile, report, cancel), cancel=cancel)
        if path == "/api/onboarding/step":
            self.state.step(profile, number(form.get("step"), "Setup step", 1, 6))
            return {"saved": True}
        if path == "/api/onboarding/finish":
            self.state.finish(profile)
            return {"saved": True}
        if path == "/api/library":
            if user["first_owner"] != 1:     # also during onboarding (the choice is made in the Discovery step)
                raise HttpError(403, "Only the workspace owner can manage the discovery library.")
            action = choice(form.get("action"), ("select", "check", "auto_update", "remove"), "Library action")
            if action == "select":
                package = form.get("package")
                if package not in (None, "essential", "expanded"):
                    raise InputError("Choose Essential, Expanded or decide later.")
                return self.library.select(package)
            if action == "auto_update":
                if self.evaluation:
                    raise HttpError(403, "Evaluation libraries are managed locally.")
                if type(form.get("enabled")) is not bool:
                    raise InputError("Choose whether the library updates automatically.")
                return self.library.set_auto_update(form["enabled"])
            if action == "check":
                return self.library.check()
            return self.library.remove()
        if path == "/api/draft":
            revision = number(form.get("revision"), "Draft revision", 1, 10**12)
            if ai_shelves(form.get("draft") if isinstance(form.get("draft"), dict) else None) - \
                    ai_shelves(self.state.draft(profile)["draft"]):
                self.require_ai(profile, "discovery")
            return self.state.save(profile, revision, form.get("draft"))
        if path == "/api/draft/start":
            self.require_owner(user)
            draft = self.state.draft(profile)
            if draft["revision"] != 1 or draft["draft"]["groups"] or self.homepage.read(profile, cards=False)["release"]:
                raise Conflict("This workspace already has a homepage draft.")
            selected = choice(form.get("template"), ("personalized", "scratch", "history"), "starting template")
            if selected == "history":
                with self.connections.guard:
                    data, mix = self._history_starter(profile)
                    requested = form.get("mix")
                    if (not mix or requested != mix["history"]
                            or any(type(value) is not int for value in requested.values())):
                        raise Conflict("The available shelf mix changed. Reload to review the current options.")
                    return self.state.save(profile, draft["revision"], data)
            data = templates.personalized() if selected == "personalized" else draft["draft"]
            return self.state.save(profile, draft["revision"], data)
        if path == "/api/draft/group-template":
            return {"group": templates.group_from_form(form)}
        if path == "/api/draft/theme-mix":
            from . import theme_mix
            self.require_owner(user)
            data = dict(obj(form.get("group")))
            counts = data.pop("theme_mix", {})
            media = data.pop("theme_media", {})
            group = normalize({"schema": SCHEMA, "groups": [data]})["groups"][0]
            group["theme_media"] = media
            theme_mix.media_choices(group, counts)
            answer = {"available": [r["id"] for r in theme_mix.available(group)],
                      "allowed": list(theme_mix.allowed(group)), "conflict": theme_mix.conflict(group)}
            if answer["conflict"]:
                return answer
            if form.get("suggest") is True:
                with self.connections.guard:
                    snapshot = (self.connections.tracker_store(profile).snapshot(profile)
                                if self.connections.has_synced_tracker(profile) else None)
                    model = questionnaire.active_model(self.state, profile)
                with self.preview.open_cache(profile) as store:
                    stock = theme_mix.inventory_counts(store, self.publication.clock())
                counts = theme_mix.suggest(group, snapshot, model, stock)
                answer["suggestion"] = counts
                answer["limited"] = bool(stock and counts != theme_mix.suggest(group, snapshot, model))
                group["theme_media"] = {g: kind for g, kind in media.items() if g in counts}
            try:
                answer["plan"] = theme_mix.assign(group, counts)
            except InputError as exc:
                answer["error"] = str(exc)
            return answer
        if path == "/api/editor-proposal":
            return self.editor_proposal(profile, form)
        if path == "/api/editor-guided":
            supplied = obj(form.get("settings"))
            settings = {key: setting(key, supplied[key]) for key in SETTINGS if key in supplied}
            choices = obj(form.get("choices", {}))
            if not choices.keys() <= {"discovery", "personalization", "balance", "rotation", "ai_freedom"}:
                raise InputError("Choose a supported Guided setting.")
            if "personalization" in choices and type(choices["personalization"]) is not bool:
                raise InputError("Choose whether to use viewing preferences.")
            if any(not isinstance(value, str) for key, value in choices.items() if key != "personalization"):
                raise InputError("Choose a valid Guided option.")
            try:
                updated = guided.apply(settings, choices)
            except guided.GuidedError as error:
                raise InputError(str(error)) from None
            return {"view": guided.view(updated), "changes": {key: value for key, value in updated.items() if settings.get(key) != value}}
        if path == "/api/editor-preview":
            draft = self.state.draft(profile)
            if form.get("revision") != draft["revision"]:
                raise Conflict("The saved draft changed. Reopen the editor after reloading the homepage.")
            group = normalize({"schema": SCHEMA, "groups": [form.get("group")]})["groups"][0]
            row = form.get("row")
            if row is not None and all(item["id"] != row for item in group["rows"]):
                raise InputError("Choose a shelf in this editor.")
            action = choice(form.get("action"), ("draft", "regenerate", "simulate"), "preview action")
            prior = form.get("prior")
            if prior is not None:
                prior = string(prior, "preview identifier", 64, pattern=KEY)

            def render_editor(_, report):
                # Load cached results after job registration, so an intervening preference
                # change cannot carry a stale in-memory preview past invalidation.
                previous = None
                job = (self.state.job(profile, prior) if prior else
                       self.state.latest(profile, "editor-preview", draft["revision"], status="done")
                       if action == "draft" else None)
                if (job and job["kind"] == "editor-preview" and job["status"] == "done"
                        and job["revision"] == draft["revision"]):
                    previous = job["payload"]
                return self.preview.editor(profile, draft, group, row, action, previous, report, cancel)

            identity = (profile, sha256(json.dumps([draft["revision"], group, row, action, prior], sort_keys=True).encode()).hexdigest())
            with self.editor_guard:
                running = self.editor_requests.get(identity)
                if running:
                    active = self.state.job(profile, running)
                    if active and active["status"] in {"queued", "running"}:
                        return self.public_job(active)
                cancel = CancelToken()
                return self.start(profile, "editor-preview", draft["revision"], render_editor,
                                  cancel=cancel, request_key=identity)
        if path == "/api/editor-preview/cancel":
            key = string(form.get("id"), "preview identifier", 64, pattern=KEY)
            job = self.state.job(profile, key)
            if not job or job["kind"] != "editor-preview":
                raise HttpError(404, "This editor preview is no longer available.")
            with self.editor_guard:
                if key in self.editor_jobs:
                    self.editor_jobs[key].cancel("Preview cancelled.")
            self.state.update_job(key, "failed", "Preview cancelled.")
            return {"cancelled": True}
        if path == "/api/filter-options":
            kind = choice(form.get("kind"), ("languages", "countries", "providers", "person", "company", "keyword"), "filter")
            query = string(form.get("query", ""), "search text", 100)
            media = choice(form.get("media", "movie"), KINDS, "media type")
            region = string(form.get("region", "US"), "region", 2, minimum=2, pattern=re.compile(r"[A-Z]{2}"))
            return {"options": self.connections.filter_options(profile, kind, media, region, query)}
        if path == "/api/publication":
            self.require_owner(user)
            return self.change_publication(profile, form)
        if path in ("/api/draft/starter", "/api/draft/restore"):
            self.require_owner(user)
            if form.get("confirmed") is not True:
                raise InputError("Confirm before replacing your draft.")
            revision = number(form.get("revision"), "Draft revision", 1, 10**12)
            if path.endswith("/restore"):
                selected = number(form.get("backup"), "Backup revision", 1, 10**12)
                saved = self.state.save(profile, revision, None, restore=selected)
            else:
                saved = self.state.save(profile, revision, templates.personalized(), backup=True)
            return saved | {"backups": self.state.draft_backups(profile)}
        if path == "/api/draft/import":
            revision = number(form.get("revision"), "Draft revision", 1, 10**12)
            if user["first_owner"] != 1:
                raise HttpError(403, "This snapshot belongs to the owner profile.")
            return self.state.save(profile, revision, self.snapshots.import_draft())
        if path == "/api/preview":
            draft = self.state.draft(profile)
            if form.get("revision") != draft["revision"]:
                raise Conflict("Save your draft before previewing it.")
            action = choice(form.get("action"), ("draft", "simulate", "regenerate", "experimental"), "preview action")
            section, row = form.get("group"), form.get("row")
            if action == "experimental":
                # 0.13: the only request that may call the AI provider, and only on the owner's explicit request
                self.require_owner(user)
                if not self.preview.editorial_allowed(profile, "draft"):
                    raise HttpError(403, "Experimental AI Discovery is coming soon.")
                if self.preview.editorial_status(profile)["ready"] is not True:
                    raise InputError("Choose Experimental AI Discovery in Integrations and save an OpenRouter key and "
                                     "monthly budget first.")
                shelves = {key: reason for g in draft["draft"]["groups"]
                           for key, reason in experimental_shelves(g).items()}
                if not shelves:
                    raise InputError("Turn on Experimental AI Discovery for one automatic shelf in its Advanced "
                                     "settings, save, and try again.")
                if all(shelves.values()):
                    # 0.13.1: say why instead of returning an apparently unchanged Standard homepage
                    raise InputError("No shelf with Experimental AI Discovery turned on can use it. " +
                                     " ".join(sorted(set(shelves.values()))) + " Turn it on for an automatic Discover "
                                     "shelf without a fixed name, save, and try again.")
                if section is not None or row is not None:
                    raise InputError("An experimental AI preview uses the whole saved draft.")
            if section is not None:
                target = next((g for g in draft["draft"]["groups"] if g["id"] == section), None)
                if target is None or (row is not None and all(r["id"] != row for r in target["rows"])):
                    raise InputError("Select a catalog or group in the current draft.")
            elif row is not None or action == "regenerate":
                raise InputError("Select a group or catalog to regenerate.")
            if action == "simulate" and section is not None:
                raise InputError("Simulation uses the timing of all groups.")
            return self.start(profile, "preview", draft["revision"],
                              lambda _key, report: self.preview.run(profile, draft, action, section, row, report))
        if path == "/api/search":
            query = string(form.get("query"), "title", 100, minimum=2)
            kind = choice(form.get("type"), KINDS, "media type")
            entries = {c["id"]: c for c in self.connections.search(profile, query, kind)}
            live_titles = {(card["name"].casefold(), card["year"]) for card in entries.values()}
            for card in demo.titles(kind):
                title = card["name"].casefold()
                if query.casefold() in title and (title, card["year"]) not in live_titles:
                    entries[card["id"]] = card
            return {"results": list(entries.values())}
        if path == "/api/integrations/simkl/cancel":
            if user["first_owner"] != 1:
                raise HttpError(403, "Only the owner can cancel SIMKL authorization.")
            return self.connections.cancel_simkl(profile, form.get("id"))
        if path == "/api/integrations/aiometadata/test-catalog":
            if user["first_owner"] != 1:
                raise HttpError(403, "Only the workspace owner can test catalog access.")
            return self.connections.test_catalog(profile)
        match = INTEGRATION_PATH.fullmatch(path)
        if match:
            name, action = match.groups()
            if name == "aiometadata" and action == "connect" and user["first_owner"] != 1:
                raise HttpError(403, "Only the workspace owner can validate AIOMetadata.")
            if name in ISOLATED_TRACKERS and user["first_owner"] != 1:
                raise HttpError(403, f"Only the owner can connect {ISOLATED_TRACKERS[name]}.")
            if self.review is not None and name in TRACKERS:
                self.review.close()
                self.comparison.close()
            if (name == "openrouter" and not self.preview.editorial_allowed(profile, "draft")
                    and self.ai_features(profile)["build"] == "coming_soon"):
                if action == "connect" and form.get("mode", "standard") == "standard":
                    integrations = self.connections.status(profile)
                    if integrations["openrouter"].get("mode") in {"ai", "editorial"}:
                        return integrations
                    return self.connections.connect(profile, name, form)
                raise HttpError(403, "Experimental AI Discovery is coming soon.")
            if action == "disconnect":
                if name == "aiometadata":
                    self.publication.disconnect(profile)
                    return self.connections.status(profile)
                return self.connections.disconnect(profile, name)
            if name == "trakt_app":
                if action != "connect":
                    raise HttpError(404, "Page unavailable.")
                return self.connections.save_trakt_app(profile, form)
            if name in TRACKERS:
                api_key = None
                if action == "connect" and name == "simkl":
                    client_id = self.connections.simkl_client_id(profile, form)
                    return self.start(profile, "trakt-sync", 0, lambda key, report:
                                      self.connections.sync(profile, report, name, simkl_device=(key, client_id)))
                if action == "connect" and name in KEY_TRACKERS:
                    current = self.connections.status(profile)[name]
                    label = KEY_TRACKERS[name]
                    if current.get("connected") and not current.get("reauthorize"):
                        raise Conflict(f"{label} is already connected. Use Refresh, or Disconnect to change keys.")
                    api_key = string(form.get("credential"), f"{label} API key", 512, minimum=1,
                                     pattern=PMDB_KEY if name == "pmdb" else None)
                elif action == "connect":
                    current = self.connections.status(profile)["trakt"]
                    if current.get("connected") and not current.get("reauthorize"):
                        raise Conflict("Trakt is already connected. Use Refresh, or Disconnect to change accounts.")
                    if not self.connections.tracker_available(profile):
                        raise InputError("Add your Trakt application in Integrations › Trakt before connecting.")
                    return self.start(profile, "trakt-device", 0,
                                      lambda key, report: self.connections.authorize(profile, key, report))
                return self.start(profile, "trakt-sync", 0,
                                  lambda _key, report: self.connections.sync(profile, report, name, api_key=api_key))
            if action == "connect":
                if name == "openrouter" and form.get("mode") == "editorial":
                    self.require_owner(user)
                    if not self.preview.editorial_allowed(profile, "draft"):
                        raise HttpError(403, "Experimental AI Discovery is unavailable for this workspace.")
                if name == "openrouter" and form.get("mode") == "ai":
                    self.require_ai(profile, "discovery" if self.ai_features(profile)["build"] == "coming_soon" else "build")
                return self.connections.connect(profile, name, form)
        raise HttpError(404, "Page unavailable.")

    @staticmethod
    def require_questionnaire_owner(user):
        # The optional questionnaire is available to the owner during setup as well as afterwards.
        if user["first_owner"] != 1:
            raise HttpError(403, "Only the workspace owner can manage the questionnaire.")

    @staticmethod
    def require_owner(user):
        if user["first_owner"] != 1 or not user["completed"]:
            raise HttpError(403, "Finish owner onboarding to use publication controls.")

    def change_publication(self, profile, form):
        action = choice(form.get("action"), ("prepare", "publish", "rotate", "rollback", "sync", "switch",
                                             "reconcile", "abandon"),
                        "publication action")
        if self.state.recovery_pending() and action not in ("reconcile", "abandon"):
            raise Conflict("Publication is paused until the operator verifies the restored workspace.")
        active = form.get("release")
        if active is not None:
            active = number(active, "Published snapshot", 1, 10**15)
        if action == "prepare":
            return self.start(profile, "rotation-prepare", 0,
                              lambda _key, report: self.publication.prepare(profile, report, force=True))
        if form.get("confirmed") is not True:
            raise InputError("Confirm this publication action.")
        if not self.publication.connection(profile):
            raise HttpError(403, NOT_APPROVED if self.publication.connected(profile) else CONNECT_FIRST)
        switch_token = form.get("switch_token") if action == "switch" else None
        self.publication.check_destination(profile, action, active, switch_token)
        if action in {"rotate", "rollback"} and not self.publication.can_sync(profile):
            raise HttpError(403, "Resume automatic synchronization before changing the published homepage.")
        if action != "publish":
            group = form.get("group")
            return self.start(profile, "publication", 0, lambda _key, report: self.publication.execute(
                profile, action, active, report, group=group, switch_token=switch_token))

        revision = number(form.get("revision"), "Draft revision", 1, 10**12)
        reviewed = form.get("proposal")

        def publish(_key, report):
            draft = self.state.draft(profile)
            job = self.latest_preview(profile, revision, status="done")
            if not job or reviewed != job["id"]:
                raise Conflict("Generate and review the latest proposed homepage before publishing.")
            groups = self.publication.proposed(draft, job, active)
            result = self.publication.execute(profile, action, active, report, revision=revision, groups=groups)
            if result["publication"] == "published":
                try:
                    self.library.approve_rotations((groups[0][0].get("source") or {}).get("library", "built-in"))
                except OSError:
                    warning = ("Homepage published. Curata could not save the library approval for rotations. "
                               "Check storage access and review the library before republishing.")
                    result["warning"] = " ".join(filter(None, (result.get("warning"), warning)))
            return result

        return self.start(profile, "publication", revision, publish)


def default_gateway(route_table="/proc/net/route"):
    """The container's default gateway (Linux): the address a host-published port's connections come from."""
    try:
        with open(route_table, encoding="ascii") as table:
            for line in table.readlines()[1:]:
                fields = line.split()
                if len(fields) > 2 and fields[1] == "00000000":
                    return str(ipaddress.IPv4Address(bytes.fromhex(fields[2])[::-1]))
    except (OSError, ValueError):
        return None
    return None


def admin_peer_allowed(peer, allowed, catalog_only=False):
    """The dashboard (UI, API, readiness) answers loopback and the allowed peers only, never on a catalog listener."""
    address = ipaddress.ip_address(peer)
    return not catalog_only and (address.is_loopback or address in allowed)


def make_server(app, port, *, bind="127.0.0.1", catalog_only=False, admin_peers=None, public_origin=None):
    """``bind``: listening address (loopback by default). ``catalog_only``: serve only catalog feeds and ``/health``
    (the listener AIOMetadata reads). ``admin_peers``: when the dashboard listens beyond loopback (a container), the
    peer addresses allowed to reach the dashboard besides loopback, by default the container's gateway, which
    carries the host-published admin port; other containers on a shared network reach catalog feeds only.
    ``public_origin``: an HTTPS origin in front of the dashboard (a Cloudflare tunnel hostname protected by Cloudflare
    Access); its Host and Origin are accepted besides the loopback address, and sessions get a Secure cookie."""
    public = urlsplit(public_origin) if public_origin else None
    evaluation = getattr(app, "evaluation", None)
    if evaluation and (public_origin or admin_peers or catalog_only or not ipaddress.ip_address(bind).is_loopback):
        raise ValueError("Evaluation requires a private loopback listener.")
    cookie_name = "cd_session" if not evaluation else f"cd_review_{port}"
    if admin_peers is None:
        admin_peers = () if ipaddress.ip_address(bind).is_loopback else tuple(filter(None, [default_gateway()]))
    allowed = {ipaddress.ip_address(peer) for peer in admin_peers}
    require_code = bool(public or allowed or not ipaddress.ip_address(bind).is_loopback)

    def catalog_path(path):
        return path == "/health" or path.startswith(("/s/", "/profiles/", CHECK_PREFIX))

    class Handler(BaseHTTPRequestHandler):
        server_version = "Curata"
        sys_version = ""

        def setup(self):
            super().setup()
            self.connection.settimeout(12)

        def log_message(self, *_):
            pass

        def send_content(self, status, data, content_type, *, cookie=None, cache=False, catalog=False, head=False):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", ("private, max-age=31536000, immutable" if catalog else "public, max-age=3600")
                             if cache else "no-store")
            policy = CSP
            if evaluation:
                artwork = evaluation == "personal" or (evaluation == "synthetic" and app.evaluation_artwork is True)
                policy = re.sub("img-src [^;]+", "img-src 'self'" + (
                    " https://image.tmdb.org" if artwork else ""), CSP)
            # Only Studio may embed the two player paths. Scripts still come from Curata.
            if self.path == "/" and evaluation in (None, "personal") and content_type.startswith("text/html"):
                policy += "; frame-src https://www.youtube-nocookie.com/embed/ https://player.vimeo.com/video/"
            self.send_header("Content-Security-Policy", policy)
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            if catalog:
                self.send_header("Access-Control-Allow-Origin", "*")
            if cookie is not None:
                max_age = SESSION_TTL if cookie else 0
                secure = "; Secure" if public is not None and self.headers.get("Host") == public.netloc else ""
                self.send_header("Set-Cookie", f"{cookie_name}={cookie}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Strict"
                                 + secure)
            self.end_headers()
            if not head:
                self.wfile.write(data)

        def serve_catalog(self, *, head=False):
            try:
                status, payload, _, cache = app.publication.catalog_response(self.path)
            except sqlite3.Error:
                status, payload, cache = 503, {"error": "unavailable"}, False
            self.send_content(status, json.dumps(payload, ensure_ascii=False).encode(),
                              "application/json; charset=utf-8", cache=cache, catalog=True, head=head)

        def reply(self, status, data, cookie=None, *, head=False):
            self.send_content(status, json.dumps(data, ensure_ascii=True, allow_nan=False).encode(),
                              "application/json; charset=utf-8", cookie=cookie, head=head)

        def readiness(self, *, head=False):
            try:
                for path, query in ((app.state.path, "SELECT 1 FROM profiles LIMIT 1"),
                                    (app.homepage.path, "SELECT 1 FROM home_profiles LIMIT 1")):
                    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)) as db:
                        db.execute(query).fetchone()
            except (OSError, sqlite3.Error):
                self.reply(503, {"ready": False}, head=head)
                return
            self.reply(200, {"ready": True, "release": RELEASE}, head=head)

        def _token(self):
            jar = SimpleCookie()
            jar.load(self.headers.get("Cookie", ""))
            return jar[cookie_name].value if cookie_name in jar else ""

        def _origin(self):
            host = self.headers.get("Host")
            if evaluation and host == f"{bind}:{self.server.server_port}":
                return f"http://{host}"
            if evaluation:
                raise HttpError(403, "Use this workspace’s private local address.")
            if public is not None and host == public.netloc:
                return f"{public.scheme}://{public.netloc}"
            if host not in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}:
                raise HttpError(403, "Open Curata using its local address.")
            return f"http://{host}"

        def _read_json(self):
            if self.headers.get("Transfer-Encoding"):
                raise HttpError(400, "Send a request with a known length.")
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise HttpError(400, "Invalid request length.") from None
            if not 0 < length <= 2_000_000:
                raise HttpError(413, "The request is too large or empty.")
            if self.headers.get_content_type() != "application/json":
                raise HttpError(415, "Send JSON.")
            try:
                return obj(json.loads(self.rfile.read(length).decode("utf-8")))
            except (ValueError, RecursionError):
                raise HttpError(400, "Invalid JSON request.") from None

        def admin_allowed(self):
            return admin_peer_allowed(self.client_address[0], allowed, catalog_only)

        def handle_route(self, write):
            if not write and catalog_path(self.path):
                if evaluation:
                    raise HttpError(404, "No catalogs are served from this workspace.")
                self.serve_catalog()
                return
            if not self.admin_allowed():
                raise HttpError(404, "Page unavailable.")
            origin = self._origin()
            raw = urlsplit(self.path)
            if raw.netloc or raw.scheme or raw.query:
                raise HttpError(404, "Page unavailable.")
            path = raw.path
            if not write and path == "/ready":
                self.readiness()
                return
            if not write and (path == "/" or ASSET.fullmatch(path)):
                asset = WEB / ("index.html" if path == "/" else path[1:])
                if not asset.is_file() or asset.suffix not in CONTENT_TYPES:
                    raise HttpError(404, "Asset unavailable.")
                body = asset.read_bytes()
                if path == "/" and (evaluation or not (WEB / "assets/posters").is_dir()):
                    body = body.replace(b'<html lang="en">', b'<html lang="en" data-art="type">')
                self.send_content(200, body, CONTENT_TYPES[asset.suffix], cache=path.startswith("/assets/"))
                return
            if not path.startswith("/api/"):
                raise HttpError(404, "Page unavailable.")
            if write and self.headers.get("Origin") != origin:
                raise HttpError(403, "This request must come from the dashboard.")
            token = self._token()
            user = app.state.user(token)
            if path == "/api/state" and not write:
                view = app.view(user) if user else {"needs_owner": not app.state.has_owner()}
                if evaluation:
                    view["evaluation"] = evaluation
                if require_code and view.get("needs_owner"):
                    view["claim_required"] = True
                self.reply(200, view)
                return
            form = self._read_json() if write else None
            if write and path in ("/api/setup", "/api/login"):
                self.reply(200, {"ok": True}, app.account(path, form, require_code=require_code))
                return
            if user is None:
                raise HttpError(401, "Sign in to continue.")
            if path in ("/api/account/password", "/api/logout-all") and write:
                if user["first_owner"] != 1:
                    raise HttpError(403, "Only the workspace owner can change account access.")
                self.reply(200, {"ok": True}, app.account(path, form, session=token))
            elif path == "/api/logout" and write:
                app.state.logout(token)
                self.reply(200, {"ok": True}, "")
            else:
                self.reply(200, app.post(path, user, form) if write else app.get(path, user))

        def dispatch(self, write=False):
            try:
                self.handle_route(write)
            except HttpError as error:
                self.reply(error.status, {"error": error.message})
            except Conflict as error:
                self.reply(409, {"error": str(error)})
            except InputError as error:
                self.reply(400, {"error": str(error)})
            except (OSError, sqlite3.Error, ValueError) as error:
                if isinstance(error, (BrokenPipeError, ConnectionResetError)):
                    return
                print(f"Dashboard request failed ({type(error).__name__}).", flush=True)
                self.reply(503, {"error": "This operation is temporarily unavailable."})

        do_GET = dispatch

        def do_POST(self):
            self.dispatch(write=True)

        def do_HEAD(self):
            if not evaluation and catalog_path(self.path):
                self.serve_catalog(head=True)
            elif self.path == "/ready" and self.admin_allowed():
                try:
                    self._origin()
                except HttpError as error:
                    self.reply(error.status, {"error": error.message}, head=True)
                    return
                self.readiness(head=True)
            else:
                self.send_content(404, b"", "application/json", head=True)

    server = ThreadingHTTPServer((bind, port), Handler)
    if app.publication.origin is None and not catalog_only:
        app.publication.origin = f"http://127.0.0.1:{server.server_port}"
    return server
