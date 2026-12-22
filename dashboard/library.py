"""Discovery Library management for the dashboard (P11.3A): selection, background updates, status.

The library is optional. Previews use a verified installation when available. Rotations require a homepage
reviewed and published with the matching tier.
Preferences, drafts, published homepages and integrations are never touched by any library operation.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from discovery.semantic import runtime as semantic_runtime
from discovery.semantic.store import CHECK_EVERY, PACKAGES, STATUS_TEXT, LibraryStore, StoreError, Updater

DESCRIPTIONS = {
    "essential": "Balanced coverage of popular movies, series, anime, classics and international cinema.",
    "expanded": "Everything in Essential, plus broader anime coverage, more lesser-known titles and deeper discovery across older releases.",
}
LABELS = {"essential": "Essential", "expanded": "Expanded"}
# In the optional Docker image this is read-only, outside the persistent owner volume.
BUNDLED_LIBRARY = Path(__file__).resolve().parents[1] / "discovery-library"


class DiscoveryLibrary:
    def __init__(self, data_root: str | Path, *, source: str | None = None, keys=None, enabled: bool | None = None):
        enabled = os.environ.get("CURATA_LIBRARY", "on") != "off" if enabled is None else enabled
        self.store = LibraryStore(Path(data_root) / "library", keys=keys)
        self.runtime = semantic_runtime.LibraryRuntime(self.store, enabled=enabled)
        self.updater = Updater(self.store, source=source, on_installed=self._installed)
        # Explicit sources, including an isolated evaluation's empty source, take precedence.
        self.bundled = bool(enabled and source is None and not self.updater.source and BUNDLED_LIBRARY.is_dir())
        if self.bundled:
            self.updater.source = str(BUNDLED_LIBRARY)
        self.catalog = {}
        self.catalog_lock = threading.Lock()
        self.catalog_thread = None
        self.catalog_retry_at = 0
        semantic_runtime.set_default(self.runtime)

    def _installed(self) -> None:
        """A new version is current: release the old one, then free what nothing references any more."""
        self.runtime.forget()
        self.store.collect()

    def close(self) -> None:
        if semantic_runtime.default() is self.runtime:
            semantic_runtime.set_default(None)
        self.runtime.forget()

    # ---------------------------------------------------------------- background

    def tick(self, now: float | None = None) -> None:
        if self.runtime.enabled:
            self.updater.tick(now)
            self.refresh_catalog()
        self.runtime.release_idle()

    # ---------------------------------------------------------------- actions

    def select(self, package: str | None, *, auto_update: bool | None = None) -> dict:
        if package is not None and package not in PACKAGES:
            raise ValueError("Choose Essential or Expanded.")
        changes = {"selected": package, "restore_from": None}
        if auto_update is not None:
            changes["auto_update"] = bool(auto_update)
        if package is not None and package != self.store.state().get("package"):
            changes |= {"retry_at": None, "failures": 0, "error": None}
        self.store.save_state(**changes)
        if package is not None:
            self.updater.tick(force=True)
        return self.status()

    def check(self) -> dict:
        # A catalog check after Skip or Remove must not install an implicit default tier.
        if not self.bundled or self.store.state().get("selected"):
            self.store.save_state(retry_at=None)
            self.updater.tick(force=True)
        self.refresh_catalog(force=True)
        return self.status()

    def set_auto_update(self, value: bool) -> dict:
        self.store.save_state(auto_update=bool(value))
        return self.status()

    def rotations_use_library(self) -> bool:
        """Scheduled rotations publish without a review, so they use the library only after the owner has
        published a homepage from Homepage Studio while it was active (Studio previews always use it)."""
        st = self.store.state()
        return bool(st.get("rotations_approved") and st.get("package") in PACKAGES
                    and st.get("rotations_package", st.get("package")) == st.get("package"))

    def approve_rotations(self, reviewed_package="built-in") -> None:
        approved = reviewed_package in PACKAGES and reviewed_package == self.store.state().get("package")
        self.store.save_state(rotations_approved=approved, rotations_package=reviewed_package if approved else None)

    def remove(self) -> dict:
        """Use deterministic discovery only and free the disk space. Nothing else changes."""
        self.store.save_state(selected=None, rotations_approved=False, rotations_package=None)
        self.runtime.forget()
        self.store.remove()
        return self.status()

    # ---------------------------------------------------------------- view

    def refresh_catalog(self, *, force=False) -> None:
        if not self.updater.source or not self.runtime.enabled:
            return
        if (self.store.state().get("service_retry_at") or 0) > self.store.clock():
            return
        with self.catalog_lock:
            if self.catalog_thread and self.catalog_thread.is_alive():
                return
            if not force and time.monotonic() < self.catalog_retry_at:
                return
            self.catalog_thread = threading.Thread(target=self._read_catalog, name="library-catalog", daemon=True)
            self.catalog_thread.start()

    def _read_catalog(self) -> None:
        catalog = {}
        for package in PACKAGES:
            if (self.store.state().get("service_retry_at") or 0) > self.store.clock():
                break
            try:
                details = self.store.package_details(self.updater.source, package)
                catalog[package] = details | {"state": "available"}
            except (OSError, StoreError, TypeError, AttributeError, KeyError, ValueError) as error:
                if package in self.catalog:
                    catalog[package] = self.catalog[package] | {"state": "last_known"}
                from discovery.semantic.store import service_wait
                delay = service_wait(error, self.store.clock)
                if delay is not None:
                    self.store.save_state(service_retry_at=max(self.store.state().get("service_retry_at") or 0,
                                                               self.store.clock() + delay))
                    break
        complete = all(catalog.get(package, {}).get("state") == "available" for package in PACKAGES)
        with self.catalog_lock:
            self.catalog = catalog
            self.catalog_retry_at = time.monotonic() + (CHECK_EVERY if complete else 3600)

    def status(self) -> dict:
        self.refresh_catalog()
        with self.catalog_lock:
            catalog = self.catalog
            checking = bool(self.catalog_thread and self.catalog_thread.is_alive())
        st = self.store.state()
        rt = self.runtime.status()
        installed = st.get("installed")
        code = st.get("status") or "none"
        if self.updater.running() and code in ("ready", "previous", "failed", "none"):
            code = "updating" if installed else "preparing"
        if not self.runtime.enabled:
            code = "none"
        if code == "ready" and not rt["ready"] and installed:
            code = "failed"
        retry = st.get("retry_at")
        lib = rt.get("library") or {}
        return {
            "enabled": self.runtime.enabled, "source_configured": bool(self.updater.source), "bundled": self.bundled,
            "selected": st.get("selected"), "package": st.get("package") if installed else None,
            "package_label": LABELS.get(st.get("package")) if installed else None,
            "status": code, "status_text": ("Copying from image" if self.bundled and code == "downloading"
                                            else STATUS_TEXT.get(code, code)),
            "hybrid_active": bool(rt["ready"]), "version": st.get("version") if installed else None,
            "restore_from": st.get("restore_from") if not installed else None,
            "rotations": "library" if rt["ready"] and self.rotations_use_library() else "built-in",
            "titles": lib.get("titles"), "searchable": lib.get("searchable"),
            "movies": (st.get("counts") or {}).get("movies"), "series": (st.get("counts") or {}).get("series"),
            "installed_bytes": st.get("installed_bytes") if installed else None,
            "installed_mb": round((st.get("installed_bytes") or 0) / 2**20) if installed else 0,
            "last_success": st.get("last_success"), "last_check": st.get("last_check"),
            "auto_update": st.get("auto_update", True), "progress": st.get("progress"),
            "error": st.get("error") if code in ("failed", "previous") else None,
            "retry_at": retry if retry and retry > time.time() else None,
            "catalog_checking": checking,
            "packages": [{"id": p, "label": LABELS[p], "summary": DESCRIPTIONS[p],
                          "recommended": p == "essential", "available": catalog.get(p)}
                         for p in PACKAGES],
        }


def main(argv=None) -> int:
    """Advanced self-hosting: ``python -m dashboard.library --data-dir /data status|import DIR|check|remove``.

    ``import`` installs an offline bundle (manifest.json, manifest.sig, files/) after the same signature, checksum,
    compatibility and open checks as an online update. ``check`` runs one update now (CURATA_LIBRARY_SOURCE may be
    an https:// URL or a directory mirror). Keys of a self-hosted update source go in CURATA_LIBRARY_KEYS."""
    import argparse
    import json
    ap = argparse.ArgumentParser(prog="python -m dashboard.library")
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("command", choices=("status", "import", "check", "remove"))
    ap.add_argument("path", nargs="?")
    args = ap.parse_args(argv)
    lib = DiscoveryLibrary(args.data_dir)
    if args.command == "import":
        if not args.path:
            ap.error("import needs a bundle directory")
        name = lib.store.import_directory(args.path)
        lib.store.save_state(selected=lib.store.state().get("package"))
        print(f"installed {name}")
    elif args.command == "check":
        lib.updater.run()
    elif args.command == "remove":
        lib.remove()
    print(json.dumps(lib.status(), indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
