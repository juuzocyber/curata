"""Local discovery-library store and updater (P11.2D/E). Standard library + ``cryptography`` only.

Layout under ``<data>/library``::

    state.json            selected package, auto-update flag, status, versions, errors, retry time
    current               name of the active version directory (replaced atomically)
    versions/<version>/   manifest.json, manifest.sig and the version's files (hard links into blobs/)
    blobs/<sha256>        content-addressed files shared by versions and packages
    downloads/<sha256>.part   resumable partial downloads

Update protocol (``Updater.run``):
 1. read the channel document ``<source>/channels/<package>.json`` (points at the newest manifest);
 2. download ``manifest.json`` + ``manifest.sig``; verify the Ed25519 signature against the trusted keys, the
    schema, the application compatibility range and that the version is newer than the installed one;
 3. check free disk space for the files not yet present as blobs;
 4. download each missing file with HTTP Range resume into ``downloads/``, verify size and SHA-256, move to
    ``blobs/``;
 5. assemble ``versions/<version>.tmp`` (hard links, copy as fallback), open it as a library and run a test
    query, rename it to ``versions/<version>`` and atomically replace ``current``;
 6. keep the previous version; delete older versions and blobs nothing references.

Any failure leaves ``current`` untouched (the engine keeps using the working library, or deterministic discovery
when there is none), records an understandable status and schedules a retry with exponential backoff.
A running preview or rotation keeps the snapshot it opened; files of a version are never modified.

Upgrading Essential -> Expanded downloads only the add-on shard (the base shard and the model are already
blobs). Downgrading switches to the Essential manifest and frees the add-on blob; nothing else changes.
"""
from __future__ import annotations

import base64
import hashlib
import random
from datetime import datetime
from email.utils import parsedate_to_datetime
import json
import os
import re
import shutil
import http.client
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from dashboard import RELEASE as APP_VERSION

SCHEMA = 1
MAX_AGE = 45 * 86400
MAX_FILES = 512
MAX_PACKAGE = 2 << 30
VERSION = re.compile(r"[0-9]{1,8}(?:\.[0-9]{1,8}){2}")
PACKAGES = ("essential", "expanded")
DEFAULT_SOURCE = os.environ.get("CURATA_LIBRARY_SOURCE", "")
# Trusted manifest signing keys (raw Ed25519 public keys, base64). The project key is added when the owner
# creates it; self-hosters may add their own with CURATA_LIBRARY_KEYS (comma-separated).
# Curata discovery-library signing key (P11.6, fingerprint ec9aeae3babc1200). Rotation: P11_INDEX_MAINTENANCE.md §10.
TRUSTED_KEYS: tuple[str, ...] = ("JhqsNsdATWwDcnyE07rRiJDU3/UWIb7WxL8V3k2a49A=",)
CHECK_EVERY = 24 * 3600
BACKOFF = (3600, 2 * 3600, 4 * 3600, 8 * 3600, 24 * 3600)
UA = "Curata/" + APP_VERSION + " (self-hosted; discovery library updater)"

STATUS_TEXT = {
    "none": "Deterministic discovery available",
    "preparing": "Preparing library",
    "downloading": "Downloading",
    "verifying": "Verifying",
    "installing": "Installing",
    "ready": "Ready",
    "updating": "Updating",
    "previous": "Using previous library",
    "failed": "Update failed — retrying",
}


class StoreError(RuntimeError):
    def __init__(self, message: str, code: str = "error") -> None:
        super().__init__(message)
        self.code = code


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _local(url: str) -> Path | None:
    """A file:// URL or a path (offline installation, self-hosted mirror on disk), else None (http/https)."""
    if url.startswith("file:"):
        return Path(urllib.request.url2pathname(urllib.parse.urlparse(url).path))
    if os.path.isabs(url) or "://" not in url:
        return Path(url)
    return None


def _https(url: str):
    parts = urllib.parse.urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or "\\" in url or "|" in url or parts.fragment):
        raise StoreError("Library updates require HTTPS or a local directory.", "source")
    return parts


def _bound(base: str, url: str) -> str:
    root = _local(base)
    if root is None:
        if _https(url).netloc == _https(base).netloc:
            return url
    else:
        path = _local(url)
        if (path is not None and not urllib.parse.urlsplit(url).netloc
                and path.resolve().is_relative_to(root.resolve()) and "|" not in url):
            return url
    raise StoreError("A library reference points outside the configured source.", "source")


class _Redirect(urllib.request.HTTPRedirectHandler):
    """Allow same-origin redirects and GitHub's HTTPS release asset delivery."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        origin, target = _https(req.full_url), _https(newurl)
        if origin.netloc != target.netloc and not (
            origin.netloc == "github.com" and "/releases/" in origin.path
            and target.netloc in {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
        ):
            raise StoreError("Unexpected library download redirect.", "source")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _file_urls(base_url: str, f: dict) -> list[str]:
    """Candidate URLs of one manifest file: ``flat|b1|b2`` bases hold assets named by SHA-256 (GitHub releases);
    otherwise the manifest's relative ``url`` under one base (static mirror or offline bundle)."""
    if base_url.startswith("flat|"):
        bases = [b if b.endswith("/") else b + "/" for b in base_url[5:].split("|") if b]
        return [b + f["sha256"] for b in bases]
    return [_bound(base_url, urllib.parse.urljoin(base_url, f["url"]))]


def _version_tuple(v: str) -> tuple:
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)*)(?:-([a-z]+)(?:\.([0-9]+))?)?", str(v))
    if not match:
        raise StoreError("Invalid version number.", "invalid")
    return (tuple(map(int, match[1].split("."))), not bool(match[2]), match[2] or "", int(match[3] or 0))


def trusted_keys() -> list[str]:
    extra = [k.strip() for k in os.environ.get("CURATA_LIBRARY_KEYS", "").split(",") if k.strip()]
    return list(TRUSTED_KEYS) + extra


def verify_signature(manifest_bytes: bytes, signature_b64: str, keys: list[str]) -> str | None:
    """Return the key that verified the manifest, or None. Never raises on bad input."""
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        sig = base64.b64decode(signature_b64.strip(), validate=True)
    except Exception:  # noqa: BLE001
        return None
    for k in keys:
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(k)).verify(sig, manifest_bytes)
            return k
        except Exception:  # noqa: BLE001 - wrong key or bad signature
            continue
    return None


def compatible(manifest: dict) -> str | None:
    """None when this application can use the manifest, otherwise the reason."""
    if int(manifest.get("schema", 0)) != SCHEMA:
        return f"library schema {manifest.get('schema')} is not supported by this Curata version"
    app = manifest.get("app") or {}
    if app.get("min") and _version_tuple(APP_VERSION) < _version_tuple(app["min"]):
        return f"this library needs Curata {app['min']} or newer"
    if app.get("max") and _version_tuple(APP_VERSION) > _version_tuple(app["max"]):
        return f"this library supports Curata up to {app['max']}"
    if manifest.get("package") not in PACKAGES:
        return f"unknown library package {manifest.get('package')!r}"
    return chain_problem(manifest)


_DELTA_ID = re.compile(r"^delta-(.+)-(essential|expanded)$")


def chain_problem(manifest: dict) -> str | None:
    """The update chain must be well formed: one base first, the add-on next (Expanded only), then deltas in
    ascending version order, none newer than the manifest, and a parent older than the manifest."""
    shards = manifest.get("shards") or []
    roles = [s.get("role") for s in shards]
    head = ["base"] + (["addon"] if manifest.get("package") == "expanded" else [])
    if roles[:len(head)] != head or any(r != "delta" for r in roles[len(head):]):
        return "the library update chain is invalid (base, add-on and updates are out of order)"
    ids = [s.get("id") for s in shards]
    if len(set(ids)) != len(ids):
        return "the library update chain is invalid (a shard appears twice)"
    version = _version_tuple(manifest.get("version") or "0")
    last = None
    for sid in ids[len(head):]:
        m = _DELTA_ID.match(str(sid))
        if not m or m.group(2) != manifest.get("package"):
            return "the library update chain is invalid (an update belongs to another package)"
        v = _version_tuple(m.group(1))
        if v > version or (last is not None and v <= last):
            return "the library update chain is invalid (updates are out of order)"
        last = v
    parent = manifest.get("parent")
    if parent and _version_tuple(parent) >= version:
        return "the library update chain is invalid (its parent is not older than it)"
    return None


def manifest_files(manifest: dict) -> list[dict]:
    files = list((manifest.get("model") or {}).get("files") or [])
    for shard in manifest.get("shards") or []:
        files += shard.get("files") or []
    return files


def _version_name(name: str | None) -> bool:
    tier, _, version = (name or "").partition("-")
    return tier in PACKAGES and bool(VERSION.fullmatch(version))


def _check_files(manifest: dict) -> None:
    files = manifest_files(manifest)
    if not files or len(files) > MAX_FILES:
        raise StoreError("Unexpected library file count.", "invalid")
    names = set()
    for entry in files:
        name, sha = entry["name"], entry["sha256"]
        if (not re.fullmatch(r"(?:model/)?[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", name)
                or name.lower() in names | {"manifest.json", "manifest.sig"}
                or not re.fullmatch("[0-9a-f]{64}", sha) or entry["url"] != "files/" + sha
                or type(entry["size"]) is not int or entry["size"] <= 0):
            raise StoreError("Invalid package file.", "invalid")
        names.add(name.lower())
    if sum(f["size"] for f in files) > MAX_PACKAGE:
        raise StoreError("This package exceeds the download limit.", "too_large")
    for shard in manifest["shards"]:
        sid = shard["id"]
        if (not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", sid)
                or not {sid + ".titles.db", sid + ".vectors.npy"} <= {f["name"] for f in shard["files"]}):
            raise StoreError("Invalid library shard.", "invalid")
    model = manifest["model"]
    query = model.get("query_file")
    if (type(model.get("dims")) is not int or not 1 <= model["dims"] <= 4096
            or manifest.get("vector_dtype", "float16") != "float16"
            or "model/tokenizer.json" not in names
            or (query and "model/" + query not in names)
            or (model.get("id", "").startswith("BAAI/") and not query)):
        raise StoreError("Missing query model.", "invalid")


class LibraryStore:
    def __init__(self, root: str | Path, *, keys: list[str] | None = None,
                 opener: Callable[..., Any] | None = None, clock: Callable[[], float] = time.time) -> None:
        self.root = Path(root)
        self.keys = keys if keys is not None else trusted_keys()
        self.opener = opener or urllib.request.build_opener(_Redirect()).open
        self.clock = clock
        self.lock = threading.RLock()
        for d in ("versions", "blobs", "downloads"):
            (self.root / d).mkdir(parents=True, exist_ok=True)
        self._recover()

    # ---------------------------------------------------------------- state

    def state(self) -> dict:
        try:
            return json.loads((self.root / "state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"package": "essential", "auto_update": True, "status": "none"}

    def save_state(self, **changes) -> dict:
        with self.lock:
            st = self.state() | changes
            tmp = self.root / "state.json.tmp"
            tmp.write_text(json.dumps(st, indent=1, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.root / "state.json")
            return st

    def current_dir(self) -> Path | None:
        try:
            name = (self.root / "current").read_text(encoding="utf-8").strip()
        except OSError:
            return None
        if not _version_name(name):
            return None
        path = self.root / "versions" / name
        return path if (path / "manifest.json").is_file() else None

    def _set_current(self, name: str) -> None:
        tmp = self.root / "current.tmp"
        tmp.write_text(name, encoding="utf-8")
        os.replace(tmp, self.root / "current")

    def _recover(self) -> None:
        """Restart recovery: half-assembled versions are removed; partial downloads stay for resuming; a
        ``current`` that no longer opens falls back to the previous version."""
        for p in (self.root / "versions").glob("*.backup"):
            if not p.with_suffix("").exists():
                os.replace(p, p.with_suffix(""))
        for p in (self.root / "versions").glob("*.tmp"):
            shutil.rmtree(p, ignore_errors=True)
        st = self.state()
        interrupted = st.get("status") in ("downloading", "verifying", "installing", "updating", "preparing")
        current = self.current_dir()
        installed = current.name if current else None
        if not installed and not st.get("installed"):
            if interrupted:
                self.save_state(status="none", target=None, progress=None,
                                note="An interrupted update will resume at the next check.")
            return
        # Migrate signed pre-P14 installs and recover a crash between pointer and state replacement.
        verified = dict(st.get("verified") or {})
        for name in (st.get("previous"), st.get("installed"), installed):
            if not _version_name(name):
                continue
            tier, version = name.split("-", 1)
            floor = (verified.get(tier) or {}).get("version", "0")
            if _version_tuple(version) <= _version_tuple(floor):
                continue
            path = self.root / "versions" / name
            try:
                raw = (path / "manifest.json").read_bytes()
                sig = (path / "manifest.sig").read_text(encoding="utf8")
                m = json.loads(raw)
                if m["version"] == version and m["package"] == tier and verify_signature(raw, sig, self.keys):
                    verified[tier] = {"version": version, "sha256": hashlib.sha256(raw).hexdigest()}
            except (OSError, KeyError, TypeError, ValueError):
                continue
        if verified != st.get("verified"):
            self.save_state(verified=verified)
        if installed and self.healthy(installed, recovery=installed == st.get("installed")):
            if installed != st.get("installed") or interrupted:
                m = json.loads((current / "manifest.json").read_bytes())
                self.save_state(status="ready", installed=installed, target=None, progress=None,
                                package=m["package"], version=m["version"], counts=m.get("counts"),
                                installed_bytes=self.installed_bytes(installed),
                                previous=st.get("previous") if installed == st.get("installed") else st.get("installed"))
            return
        for previous in (st.get("installed"), st.get("previous")):
            if _version_name(previous) and previous != installed and self.healthy(previous, recovery=True):
                m = json.loads((self.root / "versions" / previous / "manifest.json").read_bytes())
                self._set_current(previous)
                self.save_state(status="previous", installed=previous, previous=None, target=None, progress=None,
                                package=m["package"], version=m["version"], counts=m.get("counts"),
                                installed_bytes=self.installed_bytes(previous),
                                error="The installed library was incomplete. Using the previous one.")
                return
        (self.root / "current").unlink(missing_ok=True)
        self.save_state(status="failed", installed=None, version=None, target=None, progress=None,
                        error="The installed library failed verification. Using built-in discovery.")

    # ---------------------------------------------------------------- network

    def _get(self, url: str, *, headers: dict | None = None, timeout: float = 30.0):
        _https(url)
        req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
        return self.opener(req, timeout=timeout)

    def _fetch_bytes(self, url: str, limit: int = 8 << 20) -> bytes:
        local = _local(url)
        if local is not None:
            with local.open("rb") as stream:
                data = stream.read(limit + 1)
            if len(data) > limit:
                raise StoreError("A library index file was unexpectedly large.", "too_large")
            return data
        with self._get(url) as r:
            data = r.read(limit + 1)
        if len(data) > limit:
            raise StoreError("A library index file was unexpectedly large.", "too_large")
        return data

    def _download_any(self, urls: list[str], sha: str, size: int, progress: Callable[[int], None]) -> Path:
        """The first location that has the file (a 404 tries the next; any other failure stops)."""
        for i, url in enumerate(urls):
            try:
                return self._download(url, sha, size, progress)
            except (FileNotFoundError, urllib.error.HTTPError) as e:
                missing = isinstance(e, FileNotFoundError) or e.code == 404
                if not missing or i == len(urls) - 1:
                    raise
        raise StoreError("A library file is missing from every update location.", "missing")

    def _download(self, url: str, sha: str, size: int, progress: Callable[[int], None]) -> Path:
        blob = self.root / "blobs" / sha
        if blob.exists():
            return blob
        part = self.root / "downloads" / f"{sha}.part"
        local = _local(url)
        if local is not None:
            if local.stat().st_size != size:
                raise StoreError("A library file has the wrong size.", "size_mismatch")
            shutil.copyfile(local, part)
            progress(size)
        else:
            have = part.stat().st_size if part.exists() else 0
            if have > size:
                part.unlink()
                have = 0
            if have < size:
                headers = {"Range": f"bytes={have}-"} if have else {}
                with self._get(url, headers=headers, timeout=60.0) as r:
                    status = getattr(r, "status", 200)
                    mode = "ab" if have and status == 206 else "wb"
                    if mode == "wb":
                        have = 0
                    with part.open(mode) as f:
                        while True:
                            block = r.read(1 << 20)
                            if not block:
                                break
                            f.write(block)
                            have += len(block)
                            progress(len(block))
                            if have > size:
                                break
        if part.stat().st_size != size:
            raise StoreError("A downloaded library file has the wrong size; it will be downloaded again.",
                             "size_mismatch")
        if _sha256(part) != sha:
            part.unlink()
            raise StoreError("A downloaded library file failed its integrity check; it will be downloaded again.",
                             "checksum")
        os.replace(part, blob)
        return blob

    # ---------------------------------------------------------------- install / update

    def resolve(self, source: str, package: str) -> tuple[dict, bytes, str, str]:
        """(manifest, manifest bytes, signature, files base URL) of the newest version of a package."""
        if package not in PACKAGES:
            raise StoreError("Unknown library tier.", "incompatible")
        base = source.rstrip("/")
        if _local(base) is None:
            _https(base)
        elif source.startswith("file:") and urllib.parse.urlsplit(source).netloc:
            raise StoreError("Use a local directory.", "source")
        if _local(base) is not None and not base.startswith("file:"):
            base = Path(base).resolve().as_uri()
        flat = urllib.parse.urlsplit(base).netloc == "github.com"
        channel_url = f"{base}/{package}.json" if flat else f"{base}/channels/{package}.json"
        try:
            channel = json.loads(self._fetch_bytes(channel_url))
        except (FileNotFoundError, urllib.error.HTTPError) as e:
            if flat or (isinstance(e, urllib.error.HTTPError) and e.code != 404):
                raise
            channel_url = f"{base}/{package}.json"        # flat hosts (GitHub release assets): no channels/ folder
            channel = json.loads(self._fetch_bytes(channel_url))
        if channel.get("package") != package:
            raise StoreError("The update channel belongs to another tier.", "incompatible")

        def link(path):
            return _bound(base, urllib.parse.urljoin(channel_url, path))

        murl = link(channel["manifest"])
        raw = self._fetch_bytes(murl)
        sig = self._fetch_bytes(link(channel.get("signature", "manifest.sig")), 4096).decode()
        if channel.get("files_bases"):     # flat, content-addressed assets spread over several locations
            if not isinstance(channel["files_bases"], list) or len(channel["files_bases"]) > 4:
                raise StoreError("Invalid library file locations.", "invalid")
            bases = [link(b) for b in channel["files_bases"]]
            files_base = "flat|" + "|".join(bases)
        else:
            files_base = link(channel.get("files_base", "../"))
        manifest = json.loads(raw)
        if manifest.get("package") != package or channel.get("version") != manifest.get("version"):
            raise StoreError("The channel does not match its release.", "incompatible")
        self._check(manifest, raw, sig, package, online=_local(source) is None)
        return manifest, raw, sig, files_base

    def _check(self, manifest: dict, raw: bytes, signature: str, package: str, *, online: bool,
               recovery: bool = False) -> str:
        key = verify_signature(raw, signature, self.keys)
        if not key or manifest.get("signing_key", key) != key or manifest != json.loads(raw):
            raise StoreError("The library update is not signed by a trusted key.", "signature")
        if package != manifest.get("package"):
            raise StoreError("The signed package belongs to another tier.", "incompatible")
        reason = compatible(manifest)
        if reason:
            raise StoreError(reason, "incompatible")
        version = manifest["version"]
        if not VERSION.fullmatch(version):
            raise StoreError("Invalid package version.", "invalid")
        if online:
            try:
                stamp = datetime.fromisoformat(manifest["created"].replace("Z", "+00:00"))
                if stamp.tzinfo is None or not -3600 <= self.clock() - stamp.timestamp() <= MAX_AGE:
                    raise ValueError
            except (KeyError, ValueError, AttributeError) as e:
                raise StoreError("The release date is missing, stale or in the future.", "freshness") from e
        st = self.state()
        highest = (st.get("verified") or {}).get(package, {})
        floor = highest.get("version") or (st.get("version") if st.get("package") == package else None)
        if floor:
            if not recovery and _version_tuple(version) < _version_tuple(floor):
                raise StoreError("The update source offered an older library.", "rollback")
            if (_version_tuple(version) == _version_tuple(floor) and highest
                    and hashlib.sha256(raw).hexdigest() != highest["sha256"]):
                raise StoreError("An accepted release was changed without a new version.", "rollback")
        _check_files(manifest)
        return key

    def package_details(self, source: str, package: str) -> dict:
        """Read signed package facts without downloading or installing model or shard files."""
        manifest, raw, signature, _ = self.resolve(source, package)
        if not verify_signature(raw, signature, self.keys):
            raise StoreError("The library manifest is not signed by a trusted key.", "signature")
        if manifest.get("package") != package or compatible(manifest):
            raise StoreError("The source did not offer a compatible manifest for this package.", "incompatible")
        files = manifest_files(manifest)
        titles = manifest["counts"]["titles"]
        version = manifest["version"]
        if (not isinstance(version, str) or not version or type(titles) is not int or titles <= 0
                or not files or any(type(f["size"]) is not int or f["size"] < 0 for f in files)):
            raise StoreError("The library manifest is missing package statistics.", "invalid")
        return {"version": version, "titles": titles,
                "download_bytes": sum({f["sha256"]: f["size"] for f in files}.values()),
                "installed_bytes": sum(f["size"] for f in files) + len(raw) + len(signature.encode("utf-8"))}

    def healthy(self, name: str, *, recovery: bool = False) -> bool:
        """The installed version opens and answers a query (a damaged disk file makes this False)."""
        try:
            path = self.root / "versions" / name
            raw = (path / "manifest.json").read_bytes()
            manifest = json.loads(raw)
            sig = (path / "manifest.sig").read_text(encoding="utf8")
            self._check(manifest, raw, sig, name.split("-", 1)[0], online=False, recovery=recovery)
            if (name != f"{manifest['package']}-{manifest['version']}"
                    or any(_sha256(path / f["name"]) != f["sha256"] for f in manifest_files(manifest))):
                return False
            self._validate(path)
            return True
        except (StoreError, OSError, ValueError, KeyError, TypeError, AttributeError):
            return False

    def install(self, manifest: dict, raw: bytes, signature: str, base_url: str, *,
                progress: Callable[[dict], None] | None = None, require_signature: bool = True,
                repair: bool = False) -> str:
        """Install a verified manifest as the current version. Returns the version name."""
        with self.lock:
            # The legacy require_signature argument cannot opt out of trust checks.
            online = any(_local(b) is None for b in base_url.removeprefix("flat|").split("|"))
            key = self._check(manifest, raw, signature, manifest["package"], online=online)
            manifest = json.loads(raw)
            name = f"{manifest['package']}-{manifest['version']}"
            st = self.state()
            files = manifest_files(manifest)
            for f in files:
                blob = self.root / "blobs" / f["sha256"]
                if blob.exists() and (blob.stat().st_size != f["size"] or _sha256(blob) != f["sha256"]):
                    blob.unlink()
            missing = [f for f in files if not (self.root / "blobs" / f["sha256"]).exists()]
            need = sum(int(f["size"]) for f in missing)
            free = shutil.disk_usage(self.root).free
            if need and free < need * 1.1 + (256 << 20):
                raise StoreError(f"Not enough free disk space: {need / 2**20:.0f} MB to download, "
                                 f"{free / 2**20:.0f} MB free.", "disk_space")
            done = 0
            total = sum(int(f["size"]) for f in missing)

            def tick(n: int) -> None:
                nonlocal done
                done += n
                if progress:
                    progress({"downloaded": done, "total": total})

            self.save_state(status="downloading" if not st.get("installed") else "updating",
                            progress={"downloaded": 0, "total": total}, target=name)
            for f in missing:
                self._download_any(_file_urls(base_url, f), f["sha256"], int(f["size"]), tick)
            self.save_state(status="installing", progress={"downloaded": total, "total": total})
            final = self.root / "versions" / name
            if (not repair and (final / "manifest.json").exists()
                    and (final / "manifest.json").read_bytes() == raw and self.healthy(name)):
                return self._activate(name, manifest, key, st)      # already assembled (e.g. a downgrade)
            tmp = self.root / "versions" / f"{name}.tmp"
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            for f in files:
                dest = tmp / f["name"]
                dest.parent.mkdir(parents=True, exist_ok=True)
                src = self.root / "blobs" / f["sha256"]
                try:
                    os.link(src, dest)
                except OSError:
                    shutil.copyfile(src, dest)
            (tmp / "manifest.json").write_bytes(raw)
            (tmp / "manifest.sig").write_text(signature, encoding="utf-8")
            self._validate(tmp)
            backup = final.with_suffix(final.suffix + ".backup")
            if final.exists():
                if backup.exists():
                    shutil.rmtree(backup)
                os.replace(final, backup)
            try:
                os.replace(tmp, final)
            except OSError:
                if backup.exists():
                    os.replace(backup, final)
                raise
            return self._activate(name, manifest, key, st)

    def _activate(self, name: str, manifest: dict, key: str | None, st: dict) -> str:
        previous = st.get("installed") if st.get("installed") != name else st.get("previous")
        verified = dict(st.get("verified") or {})
        verified[manifest["package"]] = {"version": manifest["version"],
                                         "sha256": _sha256(self.root / "versions" / name / "manifest.json")}
        self._set_current(name)
        try:
            self.save_state(verified=verified, status="ready", installed=name, previous=previous, restore_from=None,
                            package=manifest["package"], version=manifest["version"], last_success=self.clock(),
                            error=None, error_detail=None, retry_at=None, service_retry_at=None,
                            failures=0, progress=None, target=None, signed_by=key[:12] if key else None,
                            counts=manifest.get("counts"), installed_bytes=self.installed_bytes(name))
        except OSError:
            if st.get("installed"):
                self._set_current(st["installed"])
            else:
                (self.root / "current").unlink(missing_ok=True)
            raise
        self.collect()
        return name

    def _validate(self, path: Path) -> None:
        from .library import Snapshot
        try:
            snap = Snapshot(path)
        except Exception as e:  # noqa: BLE001
            raise StoreError(f"The downloaded library could not be opened ({type(e).__name__}).", "invalid") from e
        try:
            if not snap.searchable:
                raise StoreError("The library contains no searchable titles.", "invalid")
            import numpy as np
            probe = np.zeros(snap.dims, dtype=np.float32)
            probe[0] = 1.0
            snap.search(probe, 5)
        finally:
            snap.close()
            import gc
            gc.collect()                 # release the memory maps now (Windows refuses to delete mapped files)

    def installed_bytes(self, name: str | None = None) -> int:
        name = name or self.state().get("installed")
        if not name:
            return 0
        d = self.root / "versions" / name
        return sum(p.stat().st_size for p in d.rglob("*") if p.is_file()) if d.exists() else 0

    def collect(self) -> int:
        """Delete versions other than current and previous, then blobs nothing references. Returns bytes freed."""
        st = self.state()
        keep = {st.get("installed"), st.get("previous")} - {None}
        freed = 0
        for d in (self.root / "versions").iterdir():
            if d.is_dir() and d.name not in keep:
                shutil.rmtree(d, ignore_errors=True)
        referenced: set[str] = set()
        for name in keep:
            try:
                m = json.loads((self.root / "versions" / name / "manifest.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            referenced |= {f["sha256"] for f in manifest_files(m)}
        for b in (self.root / "blobs").iterdir():
            if b.name not in referenced:
                try:
                    freed += b.stat().st_size
                    b.unlink()
                except OSError:
                    pass
        return freed

    def import_directory(self, directory: str | Path, *, require_signature: bool = True) -> str:
        """Offline installation from a package directory (manifest.json, manifest.sig and the listed files)."""
        d = Path(directory)
        raw = self._fetch_bytes((d / "manifest.json").resolve().as_uri())
        sig = self._fetch_bytes((d / "manifest.sig").resolve().as_uri(), 4096).decode()
        return self.install(json.loads(raw), raw, sig, d.resolve().as_uri() + "/",
                            require_signature=require_signature)

    def remove(self) -> None:
        """Stop using any library (deterministic discovery) without touching preferences or homepages."""
        with self.lock:
            try:
                (self.root / "current").unlink()
            except OSError:
                pass
            self.save_state(status="none", installed=None, previous=None, version=None, restore_from=None)
            self.collect()


def service_wait(error, clock, minimum=BACKOFF[0]):
    """One cooldown across metadata and package requests, including manual checks."""
    if not isinstance(error, urllib.error.HTTPError) or error.code not in (429, 503):
        return None
    value = str((error.headers or {}).get("Retry-After", ""))
    try:
        seconds = float(value) if value.isdecimal() else parsedate_to_datetime(value).timestamp() - clock()
    except (ValueError, TypeError, OverflowError, OSError):
        seconds = minimum
    return max(minimum, min(seconds, 7 * 86400))


class Updater:
    """Single-flight background updater driven by the dashboard's scheduler tick."""

    def __init__(self, store: LibraryStore, source: str | None = None, on_installed: Callable[[], None] | None = None):
        self.store = store
        self.source = source if source is not None else DEFAULT_SOURCE
        self.on_installed = on_installed
        self._thread: threading.Thread | None = None
        self._tick_lock = threading.Lock()

    def due(self, now: float) -> bool:
        st = self.store.state()
        if not self.source or not st.get("selected"):
            return False
        if st.get("retry_at") and now < st["retry_at"]:
            return False
        if st.get("restore_from") and not st.get("auto_update", True):
            return False  # A deliberate selection/check still uses the forced update path.
        if not st.get("installed") or st.get("package") != st.get("selected"):
            return True
        return bool(st.get("auto_update", True)) and now - (st.get("last_check") or 0) >= CHECK_EVERY

    def tick(self, now: float | None = None, *, force: bool = False) -> bool:
        with self._tick_lock:
            return self._start(self.store.clock() if now is None else now, force)

    def _start(self, now: float, force: bool) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return False
        if now < (self.store.state().get("service_retry_at") or 0):
            return False
        if not self.source:                 # no update source configured: nothing to download
            return False
        if not force and not self.due(now):
            return False
        self._thread = threading.Thread(target=self.run, name="library-updater", daemon=True)
        self._thread.start()
        return True

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def run(self) -> str | None:
        st = self.store.state()
        package = st.get("selected") or st.get("package") or "essential"
        now = self.store.clock()
        self.store.save_state(last_check=now)
        try:
            manifest, raw, sig, base = self.store.resolve(self.source, package)
            self.store._check(manifest, raw, sig, package, online=_local(self.source) is None)
            if self.store.state().get("selected") != st.get("selected"):
                return None
            installed = st.get("installed")
            if installed == f"{manifest['package']}-{manifest['version']}":
                if self.store.healthy(installed):
                    self.store.save_state(status="ready", error=None, retry_at=None, failures=0)
                    return None
                if self.on_installed:
                    self.on_installed()          # release the damaged version's files before repairing them
                name = self.store.install(manifest, raw, sig, base, repair=True)
                self.store.save_state(note="The installed library was damaged and has been repaired.")
                return name
            name = self.store.install(manifest, raw, sig, base)
            if self.on_installed:
                self.on_installed()
            return name
        except Exception as e:  # noqa: BLE001 - every failure keeps the working library
            failures = int(self.store.state().get("failures") or 0) + 1
            wait = BACKOFF[min(failures - 1, len(BACKOFF) - 1)]
            service_retry = self.store.state().get("service_retry_at")
            delay = service_wait(e, self.store.clock, wait)
            if delay is not None:
                wait = delay
                service_retry = max(service_retry or 0, self.store.clock() + wait)
            wait += random.uniform(0, wait / 8)
            if isinstance(e, StoreError):
                message = str(e)
            elif isinstance(e, (urllib.error.URLError, ConnectionError, TimeoutError, http.client.HTTPException)):
                message = "The library update source could not be reached."
            elif isinstance(e, OSError):
                message = f"The library could not be written to disk ({e.strerror or type(e).__name__})."
            else:
                message = f"The library update failed ({type(e).__name__})."
            self.store.save_state(status="failed" if not self.store.current_dir() else "previous",
                                  service_retry_at=service_retry, error=message,
                                  error_detail=getattr(e, "code", None) or type(e).__name__,
                                  failures=failures, retry_at=self.store.clock() + wait, progress=None, target=None)
            return None
