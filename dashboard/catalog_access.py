"""A temporary synthetic shelf for checking AIOMetadata's return path."""

import secrets
import threading
from urllib.parse import urlsplit

from rotation.server import not_found


CHECK_PREFIX = "/catalog-check/"


class CatalogAccess:
    def __init__(self, origin):
        # The loopback listener may choose its port after construction.
        self.origin = origin
        self._lock = threading.Lock()
        self._pending = {}
        self._last = {}

    def response(self, path):
        with self._lock:
            payload = self._pending.get(path)
        if payload is None:
            return not_found()
        return 200, payload, "catalog-check", False

    def clear(self, profile):
        with self._lock:
            self._last.pop(profile, None)

    def status(self, profile):
        with self._lock:
            previous = self._last.get(profile)
        if previous and previous[0] == self.origin():
            return previous[1]
        return None

    def check(self, profile, client):
        """Run under the publication worker lock. Never use an owner feed URL or a draft."""
        origin = self.origin()
        result = "unverified"
        if origin:
            path = CHECK_PREFIX + secrets.token_urlsafe(24) + "/catalog/movie/check.json"
            # A different random value in the body proves that this instance was reached.
            payload = {"metas": [{"id": "curata:" + secrets.token_urlsafe(24),
                                  "type": "movie", "name": "Curata connection check"}]}
            with self._lock:
                self._pending[path] = payload
            try:
                result = client.check_catalog(origin.rstrip("/") + path, payload)
            finally:
                with self._lock:
                    del self._pending[path]
        host = urlsplit(origin).hostname if origin else None
        if result == "verified":
            message = "AIOMetadata retrieved a test shelf from Curata."
        elif result == "blocked":
            message = (f"AIOMetadata blocked the private host {host}. Open /dashboard/settings on AIOMetadata. "
                       f"Under Server & Storage → Private Hosts Allowed for Addons, add {host}, save and test again.")
        else:
            result = "unverified"
            message = ("Curata could not confirm that AIOMetadata can fetch shelves. Check the shared network, "
                       "catalog address and AIOMetadata’s /api/proxy-manifest endpoint, then test again.")
        check = {"status": result, "message": message}
        with self._lock:
            self._last[profile] = origin, check
        return check
