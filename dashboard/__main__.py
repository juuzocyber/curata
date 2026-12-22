"""Launch the local-only dashboard with python -m dashboard."""

import argparse
import ipaddress
import os
from pathlib import Path
import re
import signal
from urllib.parse import urlsplit

from config_api import ConfigError

from . import RELEASE
from .draft import InputError, KEY
from .publication import pinned_test_target, test_target
from .server import Dashboard, make_server
from .state import process_lock


def stop_server(_signum, _frame):
    raise KeyboardInterrupt


def default_root():
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "CatalogDiscovery" / "dashboard"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "catalogdiscovery" / "dashboard"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", type=Path, default=default_root())
    parser.add_argument("--demo", action="store_true", help="Create a starter draft when registering the first owner")
    parser.add_argument("--standard-page-selection", action=argparse.BooleanOptionalAction, default=None,
                        help="Balance automatic shelves with the active Discovery Library (default in Standard)")
    parser.add_argument("--research-editorial", action="store_true",
                        help="Allow owner-only Experimental AI previews in an isolated loopback workspace")
    parser.add_argument("--rotation-db", type=Path, help="Read-only path to an existing local rotation database")
    parser.add_argument("--rotation-profile", help="Rotation profile shown to the local first owner")
    parser.add_argument("--discovery-cache", type=Path, help="Optional seed database for public provider data")
    env = lambda name: os.environ.get(name, "").strip() or None  # noqa: E731  (operator settings for containers)
    parser.add_argument("--publish-test-url", default=env("CURATA_PUBLISH_TEST_URL"),
                        help="Allow writes only to this AIOMetadata test server origin (env CURATA_PUBLISH_TEST_URL)")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--publish-test-uuid", help="Allow writes only to this dedicated test configuration")
    target.add_argument("--publish-test-fingerprint", default=env("CURATA_PUBLISH_TEST_FINGERPRINT"),
                        help="Use a previously verified SHA-256 test configuration fingerprint (env CURATA_PUBLISH_TEST_FINGERPRINT)")
    parser.add_argument("--catalog-origin", default=env("CURATA_CATALOG_ORIGIN"),
                        help="Curata HTTP(S) origin reachable by the selected AIOMetadata server (env CURATA_CATALOG_ORIGIN)")
    parser.add_argument("--bind", default="127.0.0.1",
                        help="Listening address; 0.0.0.0 only inside a container whose admin port is published to loopback")
    parser.add_argument("--catalog-port", type=int,
                        help="Also serve catalog feeds (and nothing else) on this port, for AIOMetadata on a shared network")
    parser.add_argument("--admin-peer", action="append",
                        help="Peer address allowed to reach the dashboard besides loopback (default: the container gateway)")
    parser.add_argument("--public-origin", default=env("CURATA_DASHBOARD_ORIGIN"),
                        help="HTTPS origin of an access-protected proxy in front of the dashboard (env CURATA_DASHBOARD_ORIGIN)")
    parser.add_argument("--version", action="version", version=f"Curata {RELEASE}")
    args = parser.parse_args()
    try:
        bind = ipaddress.ip_address(args.bind)
        for peer in args.admin_peer or ():
            ipaddress.ip_address(peer)
    except ValueError:
        parser.error("Use IP addresses for --bind and --admin-peer.")
    if args.public_origin:
        try:
            public = urlsplit(args.public_origin)
            valid = (public.scheme == "https" and public.hostname and public.username is None
                     and public.path in {"", "/"} and not public.query and not public.fragment)
        except ValueError:
            valid = False
        if not valid:
            parser.error("Use an HTTPS origin such as https://curata.example.com for --public-origin.")
        args.public_origin = f"https://{public.netloc}"
    if args.standard_page_selection and args.research_editorial:
        parser.error("Standard page selection cannot be combined with AI research.")
    if args.standard_page_selection is None:
        args.standard_page_selection = not args.research_editorial
    if args.research_editorial and (not bind.is_loopback or args.public_origin or args.admin_peer or args.catalog_port):
        parser.error("Experimental AI research requires a loopback-only dashboard with no proxy or catalog listener.")
    if args.catalog_port is not None and (not 0 < args.catalog_port <= 65535 or args.catalog_port == args.port):
        parser.error("Use a separate valid TCP port for --catalog-port.")
    if bool(args.rotation_db) != bool(args.rotation_profile):
        parser.error("Pass --rotation-db and --rotation-profile together.")
    if args.rotation_profile and not KEY.fullmatch(args.rotation_profile):
        parser.error("Enter a valid rotation profile key.")
    for path in (args.rotation_db, args.discovery_cache):
        if path and not path.is_file():
            parser.error("The specified source database does not exist.")
    if not 0 <= args.port <= 65535:
        parser.error("Enter a valid TCP port.")
    if bool(args.publish_test_url) != bool(args.publish_test_uuid or args.publish_test_fingerprint):
        parser.error("Pass the test origin and either the test UUID or its verified fingerprint to enable publication.")
    if args.publish_test_fingerprint and not re.fullmatch(r"[0-9a-f]{64}", args.publish_test_fingerprint):
        parser.error("Use a SHA-256 test configuration fingerprint.")
    try:
        approved = None
        if args.publish_test_uuid:
            approved = test_target(args.publish_test_url, args.publish_test_uuid)
        elif args.publish_test_fingerprint:
            approved = pinned_test_target(args.publish_test_url, args.publish_test_fingerprint)
    except ConfigError as error:
        parser.error(str(error))
    if args.catalog_origin:
        try:
            parsed = urlsplit(args.catalog_origin)
            valid = (parsed.scheme in {"http", "https"} and parsed.hostname
                     and parsed.username is None and parsed.path in {"", "/"}
                     and not parsed.query and not parsed.fragment and parsed.port != 0)
        except ValueError:
            valid = False
        if not valid:
            parser.error("Use an HTTP(S) origin for --catalog-origin.")
    try:
        with process_lock(args.data_dir):
            serve(args, bind, env, approved)
    except (InputError, PermissionError) as error:
        parser.error(str(error))
    except ModuleNotFoundError as error:
        if error.name and error.name.startswith("cryptography"):
            parser.error("Install the dashboard requirements before launching on Linux.")
        raise


def serve(args, bind, env, approved):
    app = Dashboard(args.data_dir, rotation_db=args.rotation_db, rotation_profile=args.rotation_profile,
                    discovery_cache=args.discovery_cache, demo_mode=args.demo, approved_target=approved,
                    catalog_origin=args.catalog_origin.rstrip("/") if args.catalog_origin else None,
                    standard_page_selection=args.standard_page_selection,
                    hold_shelf_changes=env("CURATA_HOLD_SHELF_CHANGES") == "1",
                    editorial_operator={"enabled": args.research_editorial and env("CURATA_EXPERIMENTAL_EDITORIAL") == "1",
                                        "workspace_verified": env("CURATA_EDITORIAL_WORKSPACE_VERIFIED") == "1",
                                        "workspace": env("CURATA_EDITORIAL_WORKSPACE_ID"),
                                        "publish": False, "rotations": False})
    try:
        app.state.recover()
        with make_server(app, args.port, bind=str(bind), admin_peers=args.admin_peer,
                         public_origin=args.public_origin) as server:
            feeds = None
            if args.catalog_port:
                import threading
                feeds = make_server(app, args.catalog_port, bind=str(bind), catalog_only=True)
                threading.Thread(target=feeds.serve_forever, name="catalog-listener", daemon=True).start()
            app.start_background()
            print(f"Curata is listening at http://127.0.0.1:{server.server_port} (release {RELEASE})", flush=True)
            if feeds:
                print(f"Catalog feeds are served on port {feeds.server_port}", flush=True)
            try:
                signal.signal(signal.SIGTERM, stop_server)
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                if feeds:
                    feeds.shutdown()
                    feeds.server_close()
    finally:
        app.close()


if __name__ == "__main__":
    main()
