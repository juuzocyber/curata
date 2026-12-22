"""Production AIOMetadata safety checks around Curata publication: python -m dashboard.production_check snapshot|verify.

snapshot  Reads the configuration once (credentials from masked prompts, never stored or printed), writes the complete
          configuration to the backup directory (mode 0600: it contains the configuration's provider keys), and prints
          the target fingerprint to register plus a redaction-free summary: version, catalog IDs, setting sections.
verify    Reads the configuration again and compares it with a snapshot: every setting section and every unrelated
          catalog must be unchanged (same content, same order); only Curata's own catalogs may differ.

Read-only: neither command writes to AIOMetadata.
"""

import argparse
from datetime import datetime, timezone
from getpass import getpass
import hashlib
import json
import os
from pathlib import Path
import sys
from uuid import UUID

from config_api import SERVER_FIELDS, ConfigClient, ConfigError, config_version
from rotation.homepage import ADDON

CURATA_PREFIX = "custom." + ADDON.replace(".", "_").replace("-", "_")


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def curata_catalog(entry):
    identity = entry.get("id") if isinstance(entry, dict) else None
    return isinstance(identity, str) and identity.startswith(CURATA_PREFIX)


def summary(config):
    catalogs = config.get("catalogs") if isinstance(config.get("catalogs"), list) else []
    sections = {key: _digest(value)[:12] for key, value in sorted(config.items())
                if key not in SERVER_FIELDS and key != "catalogs"}
    return {"version": config_version(config), "catalogs": len(catalogs),
            "curata_catalogs": [c.get("id") for c in catalogs if curata_catalog(c)],
            "catalog_ids": [c.get("id") if isinstance(c, dict) else None for c in catalogs],
            "sections": sections}


def compare(before, after):
    """(problems, added Curata catalogs, removed Curata catalogs)."""
    problems = []
    for key in sorted((set(before) | set(after)) - SERVER_FIELDS - {"catalogs"}):
        if _digest(before.get(key)) != _digest(after.get(key)):
            problems.append(f"setting section {key!r} changed")
    unrelated_before = [c for c in before.get("catalogs", []) if not curata_catalog(c)]
    unrelated_after = [c for c in after.get("catalogs", []) if not curata_catalog(c)]
    if unrelated_before != unrelated_after:
        ids_before = [c.get("id") if isinstance(c, dict) else None for c in unrelated_before]
        ids_after = [c.get("id") if isinstance(c, dict) else None for c in unrelated_after]
        if ids_before != ids_after:
            problems.append("unrelated catalogs were added, removed or reordered")
        else:
            changed = [i for i, (a, b) in enumerate(zip(unrelated_before, unrelated_after)) if a != b]
            problems.append(f"{len(changed)} unrelated catalog(s) changed: {[ids_after[i] for i in changed][:10]}")
    curata_before = {c["id"]: c for c in before.get("catalogs", []) if curata_catalog(c)}
    curata_after = {c["id"]: c for c in after.get("catalogs", []) if curata_catalog(c)}
    added = [(i, curata_after[i].get("type"), curata_after[i].get("name")) for i in curata_after if i not in curata_before]
    removed = [i for i in curata_before if i not in curata_after]
    return problems, added, removed


def fingerprint(uuid):
    """The approved-target fingerprint of a configuration UUID (not a secret; the UUID itself is never stored here)."""
    return hashlib.sha256(str(UUID(uuid)).encode("ascii")).hexdigest()


def save_snapshot(config, directory, label, extra=None):
    """Write the complete configuration (mode 0600: it holds the configuration's provider keys) and a summary
    (IDs and section digests only) to ``directory``; returns the snapshot path, or None without a directory."""
    if not directory:
        return None
    directory = Path(directory)
    if not directory.is_dir():
        return None
    info = summary(config) | (extra or {})
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = directory / f"aiometadata-{stamp}-{label}-v{info['version']}.json"
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(config, handle, ensure_ascii=False, indent=1)
        handle.flush()
        os.fsync(handle.fileno())
    if _digest(json.loads(target.read_text(encoding="utf-8"))) != _digest(config):
        raise OSError("Configuration backup could not be verified.")
    summary_file = directory / f"{target.stem}.summary.json"
    with os.fdopen(os.open(summary_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as handle:
        json.dump(info, handle, indent=1)
    if os.name == "posix":
        directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    return target


def _client(url):
    uuid = getpass("AIOMetadata configuration UUID: ").strip()
    password = getpass("AIOMetadata configuration password: ")
    return ConfigClient(url, uuid, password, timeout=20), hashlib.sha256(str(UUID(uuid)).encode("ascii")).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m dashboard.production_check", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    snap = sub.add_parser("snapshot")
    snap.add_argument("--url", default="http://aiometadata:3232")
    snap.add_argument("--out-dir", type=Path, default=Path("/backup"))
    check = sub.add_parser("verify")
    check.add_argument("--url", default="http://aiometadata:3232")
    check.add_argument("--before", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        client, fingerprint = _client(args.url)
        config = client.load()
    except (ConfigError, ValueError) as error:
        print(f"Could not read the configuration: {error}", file=sys.stderr)
        return 1
    info = summary(config)
    if args.command == "snapshot":
        target = save_snapshot(config, args.out_dir, "operator")
        if target is None:
            print("Choose an existing private backup directory.", file=sys.stderr)
            return 1
        print(f"Saved the complete configuration to {target} (mode 0600).")
        print(f"Target fingerprint: {fingerprint}")
        print(f"Configuration version {info['version']}: {info['catalogs']} catalogs, "
              f"{len(info['curata_catalogs'])} already managed by Curata, {len(info['sections'])} setting sections "
              f"({', '.join(info['sections'])}).")
        return 0
    before = json.loads(args.before.read_text(encoding="utf-8"))
    problems, added, removed = compare(before, config)
    print(f"Before: version {config_version(before)}, {len(before.get('catalogs', []))} catalogs. "
          f"Now: version {info['version']}, {info['catalogs']} catalogs. Fingerprint {fingerprint[:12]}…")
    unrelated = sum(not curata_catalog(c) for c in config.get("catalogs", []))
    print(f"Unrelated catalogs: {unrelated}; setting sections compared: "
          f"{len((set(before) | set(config)) - SERVER_FIELDS - {'catalogs'})}.")
    for identity, kind, name in added:
        print(f"  + Curata {kind}: {name}  ({identity})")
    for identity in removed:
        print(f"  - Curata catalog removed: {identity}")
    if problems:
        print("NOT VERIFIED: " + "; ".join(problems))
        return 2
    print("VERIFIED: only Curata's own catalogs differ; every unrelated catalog and setting is unchanged.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
