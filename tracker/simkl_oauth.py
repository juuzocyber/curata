"""SIMKL AUTH V2 public-client device flow. Only OAuth endpoints can receive a POST."""
import json
import math
import re
import threading
from urllib.parse import urlencode

from dashboard import RELEASE
from discovery.net import SystemClock

from .http import TrackerError, UrllibTrackerTransport
from .simkl import SimklRateLimited, SimklUnauthorized


CLIENT_ID = re.compile(r"(?!simkl_(?:at|rt)_)[A-Za-z0-9_-]{1,128}")
PIN = "https://simkl.com/pin"
EXPIRED = "SIMKL approval expired or was declined. Start again to request a new code."
INVALID_CLIENT = "Use the client ID of a public SIMKL AUTH V2 app for TV, devices and command line."
REAUTHORIZE = "Reconnect SIMKL to renew access to this account."


def _valid_tokens(secret):
    return (isinstance(secret, dict) and isinstance(secret.get("client_id"), str)
            and CLIENT_ID.fullmatch(secret["client_id"])
            and isinstance(secret.get("access_token"), str)
            and re.fullmatch(r"simkl_at_[A-Za-z0-9_-]{34}", secret["access_token"])
            and isinstance(secret.get("refresh_token"), str)
            and re.fullmatch(r"simkl_rt_[A-Za-z0-9_-]{34}", secret["refresh_token"])
            and type(secret.get("expires_at")) in (float, int) and math.isfinite(secret["expires_at"])
            and secret["expires_at"] > 0)


def verified_account(secret):
    """Only accept a grant sealed together with the account verified at consent."""
    if (not _valid_tokens(secret) or not isinstance(secret.get("account"), str)
            or not re.fullmatch(r"[1-9][0-9]{0,18}", secret["account"])):
        raise SimklUnauthorized(REAUTHORIZE)
    return secret["account"]


class SimklOAuth:
    def __init__(self, *, transport=None, clock=None):
        self.transport = transport or UrllibTrackerTransport(max_bytes=64 * 1024)
        self.clock = clock or SystemClock()
        self.lock = threading.Lock()
        self.next_post = 0

    def _post(self, client_id, path, fields, *, cancel=None):
        if path not in ("device", "token", "revoke") or not CLIENT_ID.fullmatch(client_id):
            raise TrackerError(INVALID_CLIENT)
        headers = {"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded",
                   "User-Agent": f"Curata/{RELEASE}"}
        body = urlencode({"client_id": client_id, **fields}).encode("ascii")
        with self.lock:
            # One POST per second across new grants, polling, refresh and revocation.
            pause = self.next_post - self.clock.monotonic()
            if pause > 0:
                self.clock.sleep(pause, cancel)
            if cancel:
                cancel.raise_if_cancelled()
            self.next_post = self.clock.monotonic() + 1
            try:
                reply = self.transport.request("POST", "https://api.simkl.com/oauth2/" + path,
                                               headers, body, 12)
            except Exception:
                raise TrackerError("SIMKL authorization could not be reached. Try again later.") from None
        if path == "revoke" and reply.status == 200:
            return {}
        try:
            data = json.loads(reply.body)
        except (ValueError, UnicodeError, RecursionError):
            data = None
        error = data.get("error") if isinstance(data, dict) else None
        if reply.status in (412, 429):
            headers = {key.lower(): value for key, value in reply.headers.items()}
            raise SimklRateLimited(2 if error == "rate_limit" else headers.get("retry-after"))
        if reply.status in (400, 401, 403):
            if error == "invalid_client":
                raise SimklUnauthorized(INVALID_CLIENT)
            if error == "invalid_grant":
                raise SimklUnauthorized(REAUTHORIZE)
            if error == "expired_token":
                raise TrackerError(EXPIRED)
            if error == "access_denied":
                raise TrackerError("SIMKL approval was declined.")
            if reply.status == 400 and path == "token" and cancel and error in ("authorization_pending", "slow_down"):
                return data
        if reply.status != 200 or not isinstance(data, dict) or "error" in data:
            raise TrackerError("SIMKL authorization could not finish. Check the app and try again.")
        return data

    def _tokens(self, client_id, response):
        lifetime = response.get("expires_in")
        token_type = response.get("token_type")
        if (type(lifetime) is not int or not 0 < lifetime <= 604800 or response.get("scope") != "media:read"
                or not isinstance(token_type, str) or token_type.lower() != "bearer"):
            raise TrackerError("SIMKL did not return a read-only authorization.")
        tokens = {"client_id": client_id, "access_token": response.get("access_token"),
                  "refresh_token": response.get("refresh_token"), "expires_at": self.clock.time() + lifetime}
        if not _valid_tokens(tokens):
            raise TrackerError("SIMKL returned an invalid authorization.")
        return tokens

    def authorize(self, client_id, show_code, cancel):
        started = self.clock.monotonic()
        issued_at = self.clock.time()
        data = self._post(client_id, "device", {"scope": "media:read"}, cancel=cancel)
        code, device = data.get("user_code"), data.get("device_code")
        lifetime, interval = data.get("expires_in"), data.get("interval", 5)
        # Build the link from a validated user code. Never forward a device credential or a provider URL.
        if (not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9]{4}-[A-Za-z0-9]{4}", code)
                or not isinstance(device, str) or not device.isascii() or not 1 <= len(device) <= 4096
                or device == code or data.get("verification_uri") != PIN
                or type(lifetime) is not int or not 0 < lifetime <= 900
                or type(interval) is not int or not 0 < interval <= lifetime):
            raise TrackerError("SIMKL returned an invalid device code.")
        deadline = started + lifetime
        shown = None
        while True:
            cancel.raise_if_cancelled()
            remaining = deadline - self.clock.monotonic()
            if remaining <= 0:
                raise TrackerError(EXPIRED)
            if shown != interval:
                show_code({"provider": "simkl", "code": code, "url": f"{PIN}?user_code={code}",
                           "expires_at": int(issued_at + lifetime), "interval": interval})
                shown = interval
            self.clock.sleep(min(interval, remaining), cancel)
            if self.clock.monotonic() >= deadline:
                raise TrackerError(EXPIRED)
            result = self._post(client_id, "token", {
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code", "device_code": device,
            }, cancel=cancel)
            if result.get("error") == "slow_down":
                interval += 5
            elif result.get("error") != "authorization_pending":
                tokens = self._tokens(client_id, result)
                if cancel.cancelled or self.clock.monotonic() >= deadline:
                    self.revoke(tokens)
                    cancel.raise_if_cancelled()
                    raise TrackerError(EXPIRED)
                return tokens

    def refresh(self, secret):
        account = verified_account(secret)
        result = self._post(secret["client_id"], "token", {
            "grant_type": "refresh_token", "refresh_token": secret["refresh_token"]})
        tokens = self._tokens(secret["client_id"], result)
        # A SIMKL V2 grant renews in place. A different refresh token would break the verified binding.
        if (tokens["refresh_token"] != secret["refresh_token"]
                or tokens["access_token"] == secret["access_token"]):
            raise SimklUnauthorized(REAUTHORIZE)
        return tokens | {"account": account}

    def revoke(self, secret):
        """Best effort. RFC 7009 does not confirm whether a grant was revoked."""
        if _valid_tokens(secret):
            try:
                self._post(secret["client_id"], "revoke", {"token": secret["refresh_token"]})
            except TrackerError:
                pass
