from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import sqlite3
from urllib.parse import parse_qs, urlsplit

from .store import MEDIA_TYPES, SLUG


MANIFEST = re.compile(rf"/profiles/({SLUG})/manifest\.json")
CATALOG = re.compile(rf"/profiles/({SLUG})(?:/versions/([1-9][0-9]{{0,17}}))?/catalog/({'|'.join(MEDIA_TYPES)})/({SLUG})(?:/([^/]+))?\.json")
PAGE_SIZE = 20


def respond(store, raw_path):
    try:
        url = urlsplit(raw_path)
    except ValueError:
        return 400, {"error": "invalid_path"}, "invalid", False
    if url.path == "/health":
        return 200, {"status": "ok"}, "health", False
    match = MANIFEST.fullmatch(url.path)
    if match:
        profile = match[1]
        result = store.manifest(profile)
        return (200, result, f"manifest profile={profile}", False) if result else not_found()
    match = CATALOG.fullmatch(url.path)
    if not match:
        return not_found()
    profile, version, media_type, key, extra = match.groups()
    try:
        if extra and url.query:
            raise ValueError("Ambiguous extras")
        params = parse_qs(extra or url.query, strict_parsing=True, keep_blank_values=True)
        if set(params) - {"skip"} or len(params.get("skip", [])) > 1:
            raise ValueError("Unsupported extras")
        raw_skip = params.get("skip", ["0"])[0]
        if not re.fullmatch(r"[0-9]{1,9}", raw_skip):
            raise ValueError("Invalid skip")
        skip = int(raw_skip)
    except ValueError:
        return 400, {"error": "invalid_extra"}, "invalid", False
    metas = store.catalog(profile, key, int(version) if version else None, media_type=media_type)
    if metas is None:
        return not_found()
    label = f"catalog profile={profile} row={key} version={version or 'active'} skip={skip} type={media_type}"
    return 200, {"metas": metas[skip:skip + PAGE_SIZE]}, label, version is not None


def not_found():
    return 404, {"error": "not_found"}, "unknown", False


def route(store, path):
    status, payload, _, _ = respond(store, path)
    return status, payload


def make_server(store, host, port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def _send(self, *, head=False):
            try:
                status, payload, label, immutable = respond(store, self.path)
            except sqlite3.Error:
                status, payload, label, immutable = 503, {"error": "unavailable"}, "store", False
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "private, max-age=31536000, immutable" if immutable else "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if not head:
                self.wfile.write(body)
            if label != "health":
                print(f"{self.command} {label} status={status}", flush=True)

        def do_GET(self):
            self._send()

        def do_HEAD(self):
            self._send(head=True)

    return ThreadingHTTPServer((host, port), Handler)


def serve(store, host, port):
    with make_server(store, host, port) as server:
        print(f"Catalog rotation listening on {host}:{server.server_port}", flush=True)
        server.serve_forever()
