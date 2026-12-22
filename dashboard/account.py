"""Local Curata owner and restore controls. Run as the account that owns the data directory."""

import argparse
from contextlib import closing
import getpass
from pathlib import Path
import sqlite3
import sys
import warnings

from .draft import InputError
from .state import State, process_lock, validate_password


def prompt_password():
    # Never fall back to echoed input when a terminal is unavailable.
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            password = getpass.getpass("New owner password (12–256 characters): ")
            confirm = getpass.getpass("Confirm new password: ")
        except (EOFError, getpass.GetPassWarning):
            raise InputError("Use an interactive terminal with hidden password input.") from None
    validate_password(password, confirm)
    return password


def resume(state, *, remote_verified):
    if not state.recovery_pending():
        raise InputError("This workspace has no pending restore.")
    if not remote_verified:
        raise InputError("Verify the restored workspace and any external configuration before passing --remote-verified.")
    home = state.root / "homepage.sqlite3"
    if home.exists():
        with closing(sqlite3.connect(home.as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("SELECT 1 FROM home_batches WHERE status IN ('ready','sending','blocked')").fetchone():
                raise InputError("Resolve the pending publication in Studio before resuming schedules.")
            enabled = db.execute("SELECT 1 FROM home_profiles WHERE active IS NOT NULL AND sync_enabled=1").fetchone()
        if enabled:
            from .publication import verify_restored_target
            verify_restored_target(state)
    with state.db(write=True) as db:
        db.execute("DELETE FROM instance_control WHERE name='recovery'")


def revoke_feed(state):
    from rotation.homepage import HomepageStore
    from rotation.store import RotationError

    if state.recovery_pending():
        raise InputError("Keep the catalog listener isolated and verify the restored workspace before revocation.")
    owners = state.completed_owners()
    home = state.root / "homepage.sqlite3"
    if len(owners) != 1 or not home.is_file():
        raise InputError("Choose an existing workspace with a completed owner and a published feed.")
    try:
        HomepageStore(home).revoke_feed(owners[0])
    except RotationError as error:
        raise InputError(str(error)) from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("setup-code", "Issue a one-time code for first setup. The dashboard can stay running."),
        ("reset-password", "With Curata stopped, prompt for a replacement owner password and revoke all sessions."),
        ("revoke-sessions", "With Curata stopped, revoke all owner sessions."),
        ("revoke-feed", "With Curata stopped, invalidate the private catalog link and pause automatic publication."),
        ("resume", "With Curata stopped, verify the restored publication target and release the recovery hold."),
    ):
        action = sub.add_parser(name, help=help_text, allow_abbrev=name != "revoke-feed")
        action.add_argument("--data-dir", required=True, type=Path)
        if name == "resume":
            action.add_argument("--remote-verified", action="store_true",
                                help="I checked the restored state and reconciled any external configuration.")
        if name == "revoke-feed":
            action.add_argument("--confirm-revoke", action="store_true",
                                help="Invalidate all private feed URLs for this owner. Remote entries will stop working.")
    args = parser.parse_args(argv)
    try:
        if args.command == "revoke-feed" and not args.confirm_revoke:
            raise InputError("This invalidates every private catalog URL for this owner. Pass --confirm-revoke to proceed.")
        if not (args.data_dir / "dashboard.sqlite3").is_file():
            raise InputError("Choose an existing Curata data directory. Start Curata once for initial setup.")
        if args.command == "setup-code":
            code = State(args.data_dir).issue_setup_code()
            print(f"One-time setup code (expires in 15 minutes): {code}")
            return 0
        with process_lock(args.data_dir):
            state = State(args.data_dir)
            if args.command == "resume":
                resume(state, remote_verified=args.remote_verified)
                print("Restore verified. Schedules can resume on the next start.")
            elif args.command == "revoke-feed":
                revoke_feed(state)
                print("Private feed revoked. Automatic publication paused. AIOMetadata was not changed.")
                print("Review and remove stale remote Curata entries before synchronizing the published homepage.")
            else:
                if not state.has_owner():
                    raise InputError("This workspace has no owner yet.")
                password = prompt_password() if args.command == "reset-password" else None
                state.update_account(operator=True, password=password)
                if password is not None:
                    print("Owner password updated.")
                print("All owner sessions revoked.")
    except (OSError, sqlite3.Error, InputError) as error:
        print(f"Operator command failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
