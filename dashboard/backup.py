"""Back up, restore and move a Curata data directory: python -m dashboard.backup create|restore|export-workspace.

create            A consistent copy of every SQLite database (the SQLite backup API, safe while Curata runs) plus the
                  credential key, so a restore can open saved credentials and published feed links. Same host family.
restore           Into an empty or new data directory only (container stopped). Every file's checksum is verified.
export-workspace  A portable copy of an unpublished workspace for another operating system (Windows to Linux): drafts,
                  draft backups, stable catalog identities, account and cached preferences. Credentials sealed by the
                  source system, questionnaire answers, sessions and job history are left out.

An archive holds owner data (account, drafts, cached preferences; ``create`` also the credential key): store it like a
password. Nothing is sent anywhere.
"""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import sqlite3
import sys
import tarfile
import tempfile

from . import RELEASE
from .draft import InputError
from .state import CONTROL_SCHEMA, State, process_lock

FORMAT = "curata-backup/1"
KEY_FILE = "credentials.key"
LIBRARY_FILE = "library/state.json"
SKIP_SUFFIXES = ("-wal", "-shm", "-journal")
SECRET_INTEGRATIONS = ("tmdb", "trakt", "openrouter", "aiometadata")
PRIVATE_TRACKERS = ("mdblist", "pmdb", "simkl")


class BackupError(Exception):
    pass


def _check_tracker_bindings(state):
    """The dashboard and tracker databases are copied separately. Reject a split account snapshot."""
    from tracker.http import TrackerError
    from tracker.pmdb import key_identity
    from tracker.simkl_oauth import verified_account
    from tracker.store import TrackerStore, profile_key

    with state.db() as db:
        profiles = db.execute("SELECT id,settings FROM profiles").fetchall()
    for profile, raw in profiles:
        options = json.loads(raw)
        for name, label in (("pmdb", "PublicMetaDB key"), ("simkl", "SIMKL authorization")):
            tracker = options.get(name)
            secret = state.secret(profile, name)
            try:
                store = TrackerStore(state.root / profile_key(profile) / f"tracker-{name}.sqlite3")
                binding = store.binding(profile)
                if not (tracker or secret or binding or options.get("active_tracker") == name):
                    continue
                identity = (verified_account(secret) if name == "simkl"
                            else key_identity((secret or {}).get("credential")))
                digest = store.account_check(profile, name, identity)
                if not binding or not tracker or not tracker.get("connected") or tracker.get("account_digest") != digest:
                    raise ValueError
            except (TrackerError, ValueError, AttributeError):
                raise BackupError(f"The {label}, connection and history do not match. "
                                  "Use a consistent backup from the same workspace.") from None


def _library_record(path):
    """Keep trust floors and preferences only. A prior install is a receipt, never a pointer."""
    from discovery.semantic.store import PACKAGES, VERSION

    error = BackupError("Invalid library recovery data. Check the saved preferences and verified versions.")
    if path.is_symlink() or path.parent.is_symlink() or path.stat().st_size > 65536:
        raise error
    try:
        state = json.loads(path.read_bytes())
    except ValueError as exc:
        raise error from exc
    if not isinstance(state, dict):
        raise error
    selected = state.get("selected")
    auto = state.get("auto_update", True)
    floors = state.get("verified", {})
    if selected not in (None, *PACKAGES) or type(auto) is not bool or not isinstance(floors, dict):
        raise error
    for tier, entry in floors.items():
        if (tier not in PACKAGES or not isinstance(entry, dict) or set(entry) != {"version", "sha256"}
                or not isinstance(entry["version"], str) or not VERSION.fullmatch(entry["version"])
                or not isinstance(entry["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", entry["sha256"])):
            raise error
    prior = state.get("installed") or state.get("restore_from")
    if prior is not None:
        if not isinstance(prior, str):
            raise error
        tier, _, version = prior.partition("-")
        if (tier not in floors or not VERSION.fullmatch(version) or
                tuple(map(int, version.split("."))) > tuple(map(int, floors[tier]["version"].split(".")))):
            raise error
    return {"selected": selected, "auto_update": auto, "verified": floors, "restore_from": prior,
            "rotations_approved": False, "status": "none"}


def _files(root):
    """Data files to copy: SQLite databases (top level and one profile directory deep) and the credential key."""
    found = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if len(relative.parts) > 2 or not path.is_file() or path.is_symlink():
            continue
        if path.name == KEY_FILE and len(relative.parts) == 1:
            found.append(relative)
        elif path.suffix == ".sqlite3" and not path.name.endswith(SKIP_SUFFIXES) and path.name != "process.lock":
            found.append(relative)
    return found


def _snapshot(source, target):
    # a normal connection: the backup API only reads, and a read-only open can fail on a WAL database at rest
    with closing(sqlite3.connect(source, timeout=30)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        if target.name == "dashboard.sqlite3":
            _clear_access(dst)
        if target.name == "dashboard.sqlite3" and dst.execute(
                "SELECT 1 FROM sqlite_master WHERE name='editorial_diagnostics' AND type='table'").fetchone():
            # Private, short-lived diagnostics stay in the live workspace, including when making same-host backups.
            dst.execute("PRAGMA secure_delete=ON")
            dst.execute("DELETE FROM editorial_diagnostics")
            dst.execute("""UPDATE jobs SET payload=json_remove(payload, '$.draft.experimental.diagnostics_until')
                WHERE json_extract(payload, '$.draft.experimental.diagnostics_until') IS NOT NULL""")
            dst.commit()


def _clear_access(db):
    # Repeat on restore for pre-migration archives that still contain sessions.
    db.execute("PRAGMA secure_delete=ON")
    db.executescript(CONTROL_SCHEMA)
    db.execute("DELETE FROM sessions")
    db.execute("DELETE FROM instance_control WHERE name='setup'")
    db.commit()


def _sanitize(directory):
    """export-workspace: leave out what only the source system can open, and what must not travel."""
    dashboard = directory / "dashboard.sqlite3"
    if dashboard.exists():
        with closing(sqlite3.connect(dashboard)) as db, db:
            db.executescript(CONTROL_SCHEMA)
            db.execute("DELETE FROM secrets")
            db.execute("DELETE FROM sessions")
            db.execute("DELETE FROM instance_control")
            db.execute("DELETE FROM jobs")
            for profile, raw in db.execute("SELECT id, settings FROM profiles").fetchall():
                settings = json.loads(raw)
                settings.pop("trakt_app", None)
                settings.pop("questionnaire_revision", None)
                # Portable workspaces require fresh connections and history reads.
                for tracker in PRIVATE_TRACKERS:
                    settings.pop(tracker, None)
                if settings.get("active_tracker") in PRIVATE_TRACKERS:
                    settings["active_tracker"] = ""
                for name in SECRET_INTEGRATIONS:
                    if isinstance(settings.get(name), dict) and settings[name].get("connected"):
                        settings[name]["connected"] = False          # kept settings, credential re-entered later
                db.execute("UPDATE profiles SET settings=? WHERE id=?", (json.dumps(settings, separators=(",", ":")), profile))
        with closing(sqlite3.connect(dashboard)) as db:
            db.execute("VACUUM")
    homepage = directory / "homepage.sqlite3"
    if homepage.exists():
        with closing(sqlite3.connect(homepage)) as db:
            published = db.execute("SELECT COUNT(*) FROM home_releases").fetchone()[0] if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='home_releases'").fetchone() else 0
        if published:
            raise BackupError("This workspace has a published homepage. Its feed links are sealed by this system; "
                              "move it with `create` and `restore` on the same operating system instead.")
        # A failed first publish may have left a private link even without a release.
        # The unpublished store is disposable and is recreated on next start.
        homepage.unlink()


def _archive(root, out, kind):
    # Keep the final directory entry intact, even if it is a dangling link.
    root, out = Path(root).resolve(), Path(out).absolute()
    if not (root / "dashboard.sqlite3").is_file():
        raise BackupError(f"{root} is not a Curata data directory.")
    if os.path.lexists(out):
        raise BackupError(f"{out} already exists. Choose a new archive name.")
    # Metadata caches can exceed a container's tmpfs. Stage beside the requested archive.
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as scratch:
        staged = Path(scratch)
        external_key = os.name != "nt" and bool(os.environ.get("CATALOG_DISCOVERY_DASHBOARD_KEY"))
        private = {f"tracker-{name}.sqlite3" for name in PRIVATE_TRACKERS}
        files = [f for f in _files(root) if (f.name != KEY_FILE or (kind == "backup" and not external_key))
                 and (kind != "workspace" or f.name not in private)]
        if Path("dashboard.sqlite3") not in files:
            raise BackupError("A local dashboard database is required.")
        for relative in files:
            target = staged / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if relative.suffix == ".sqlite3":
                _snapshot(root / relative, target)
            else:
                target.touch(mode=0o600, exist_ok=False)
                target.write_bytes((root / relative).read_bytes())
        if kind == "workspace":
            _sanitize(staged)
        else:
            _check_tracker_bindings(State(staged))  # verify credentials and accounts against this exact snapshot
        files = _files(staged)
        library = root / LIBRARY_FILE
        if kind == "backup" and (library.exists() or library.is_symlink()):
            target = staged / LIBRARY_FILE
            target.parent.mkdir(mode=0o700, exist_ok=True)
            target.touch(mode=0o600, exist_ok=False)
            target.write_text(json.dumps(_library_record(library), sort_keys=True), encoding="utf8")
            files.append(Path(LIBRARY_FILE))
        elif kind == "backup" and (library.parent / "current").exists():
            raise BackupError("Recover the missing library state before backing up this installation.")
        manifest = {"format": FORMAT, "kind": kind, "release": RELEASE,
                    "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "files": {PurePosixPath(*f.parts).as_posix(): _digest(staged / f)
                              for f in files}}
        # Close gzip (including the footer) before syncing. A write, flush or
        # close failure leaves only private scratch files for cleanup.
        with tempfile.NamedTemporaryFile(dir=staged, delete=False) as handle:
            with tarfile.open(fileobj=handle, mode="w:gz") as tar:
                data = json.dumps(manifest, indent=2).encode()
                info = tarfile.TarInfo("manifest.json")
                info.size, info.mode = len(data), 0o600
                tar.addfile(info, io.BytesIO(data))
                for relative in files:
                    tar.add(staged / relative, arcname=PurePosixPath(*relative.parts).as_posix(), recursive=False)
            handle.flush()
            os.fsync(handle.fileno())
        # Link only a completed file. The existence check above is advisory.
        # A concurrent creator wins safely, including on Windows.
        try:
            os.link(handle.name, out)
        except FileExistsError as exc:
            raise BackupError(f"{out} already exists. Choose a new archive name.") from exc
        except (OSError, NotImplementedError) as exc:
            raise BackupError(f"Could not publish {out} using a hard link. "
                              f"Check the destination's filesystem and permissions ({exc}).") from exc
    return manifest


def _digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _unpack(tar, staged):
    entries = tar.getmembers()
    if len({m.name.casefold() for m in entries}) != len(entries) or any(not m.isfile() for m in entries):
        raise BackupError("Duplicate or unsupported archive entry.")
    members = {m.name: m for m in entries}
    info = members.pop("manifest.json", None)
    if not info or info.size > 1_000_000:
        raise BackupError("Missing or invalid backup manifest.")
    manifest = json.loads(tar.extractfile(info).read())
    if (not isinstance(manifest, dict) or manifest.get("format") != FORMAT
            or manifest.get("kind") not in ("backup", "workspace")
            or not isinstance(manifest.get("release"), str) or not isinstance(manifest.get("created"), str)
            or not isinstance(manifest.get("files"), dict) or "dashboard.sqlite3" not in members
            or set(members) != set(manifest["files"])):
        raise BackupError("This is not a complete Curata backup.")
    for name, member in members.items():
        if name == LIBRARY_FILE:
            if manifest["kind"] != "backup" or member.size > 65536:
                raise BackupError("Invalid library recovery entry.")
        elif name != KEY_FILE and not re.fullmatch(r"(?:[A-Za-z0-9_-]+/)?[A-Za-z0-9_-]+\.sqlite3", name):
            raise BackupError("Unsafe archive entry.")
        if any(PureWindowsPath(part).is_reserved() for part in name.split("/")):
            raise BackupError("Reserved archive entry.")
        target = staged / name
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        digest = hashlib.sha256()
        with os.fdopen(fd, "wb") as handle, tar.extractfile(member) as source:
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
                handle.write(chunk)
        if digest.hexdigest() != manifest["files"][name]:
            raise BackupError(f"Checksum mismatch for {name}.")
        if name == LIBRARY_FILE:
            record = _library_record(target)
            if record != json.loads(target.read_bytes()):
                raise BackupError("Unexpected library recovery fields.")
            target.write_text(json.dumps(record, sort_keys=True), encoding="utf8")
        if name.endswith(".sqlite3"):
            with closing(sqlite3.connect(target)) as db:
                if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise BackupError(f"Invalid database {name}.")
    return manifest


def restore(archive, root):
    archive, root = Path(archive).resolve(), Path(root).resolve()
    if root.exists() and any(root.iterdir()):
        raise BackupError(f"{root} is not empty. Restore into a new directory, then point CURATA_DATA_DIR at it.")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt":
        root.chmod(0o700)
    with process_lock(root):
        if any(path.name not in {"process.lock", "process.lock-journal"} for path in root.iterdir()):
            raise BackupError("The restore destination is in use.")
        return _restore_locked(archive, root)


def _restore_locked(archive, root):
    marker = root / ".restore-incomplete"
    marker.touch(exist_ok=False)
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        staged = Path(scratch)
        with tarfile.open(archive, "r:gz") as tar:
            manifest = _unpack(tar, staged)
        if manifest["kind"] == "workspace":
            if (staged / KEY_FILE).exists():
                raise BackupError("A portable workspace cannot carry a credential key.")
            _sanitize(staged)
        with closing(sqlite3.connect(staged / "dashboard.sqlite3")) as db, db:
            _clear_access(db)
            if manifest["kind"] == "backup":
                db.execute("INSERT OR REPLACE INTO instance_control(name,value) VALUES ('recovery',1)")
        _check_tracker_bindings(State(staged))  # verify decryption and binding before exposing any restored database
        for item in list(staged.iterdir()):
            item.rename(root / item.name)
    marker.unlink()
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m dashboard.backup", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("create", "export-workspace"):
        command = sub.add_parser(name)
        command.add_argument("--data-dir", required=True, type=Path)
        command.add_argument("--out", required=True, type=Path)
    command = sub.add_parser("restore")
    command.add_argument("--data-dir", required=True, type=Path)
    command.add_argument("--from", dest="archive", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "restore":
            manifest = restore(args.archive, args.data_dir)
            print(f"Restored {len(manifest['files'])} files ({manifest['kind']}, release {manifest['release']}, "
                  f"{manifest['created']}) into {args.data_dir}.")
            if manifest["kind"] == "backup":
                print("Scheduling and publication are paused. Reconcile the external target before using dashboard.account resume.")
                if LIBRARY_FILE in manifest["files"]:
                    print("Library preferences and verification records restored. Reinstall a trusted package separately.")
                else:
                    print("No library verification records in this archive. Check version floors before installing.")
        else:
            manifest = _archive(args.data_dir, args.out, "backup" if args.command == "create" else "workspace")
            print(f"Wrote {args.out}: {len(manifest['files'])} files ({manifest['kind']}).")
    except (BackupError, InputError, OSError, sqlite3.Error, tarfile.TarError, KeyError, ValueError) as error:
        print(f"Backup failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
