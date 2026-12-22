from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field
import json
import math
from typing import Protocol
from urllib.parse import urlsplit

from discovery.net import SystemClock

from .http import USER_AGENT, TrackerError, UrllibTrackerTransport, json_body


AUTH_ORIGIN = "https://auth.trakt.tv"
OAUTH_PATHS = frozenset(("/oauth/device/code", "/oauth/device/token", "/oauth/token"))


class AuthorizationExpired(TrackerError):
    """Trakt rejected the refresh token (revoked or expired): the owner must authorize the device again."""


@dataclass(frozen=True, slots=True)
class Tokens:
    access: str = field(repr=False)
    refresh: str = field(repr=False)
    expires_at: float


class TokenStore(Protocol):
    def load(self) -> Tokens | None: ...
    def save(self, tokens: Tokens) -> None: ...
    # Optional: ``renewal()`` returns a context manager that serializes renewals (also across processes).


class TraktOAuth:
    def __init__(self, client_id, client_secret=None, *, redirect_uri="urn:ietf:wg:oauth:2.0:oob", transport=None, clock=None):
        if not client_id or any(character.isspace() for character in client_id):
            raise TrackerError("Set the Trakt client ID for the registered app.")
        self.client_id = client_id
        self._secret = client_secret
        self.redirect_uri = redirect_uri
        self.transport = transport or UrllibTrackerTransport()
        self.clock = clock or SystemClock()

    def _post(self, path, fields):
        if path not in OAUTH_PATHS:
            raise TrackerError("The tracker client permits POST only for OAuth endpoints.")
        return self.transport.request("POST", AUTH_ORIGIN + path, {
            "Accept": "application/json", "Content-Type": "application/json",
            "User-Agent": USER_AGENT, "trakt-api-version": "2", "trakt-api-key": self.client_id,
        }, json.dumps({"client_id": self.client_id, **fields}).encode(), 15)

    def _token_fields(self, fields):
        # Current Trakt apps have a client ID only (public client): the secret is sent only when the owner saved one,
        # for older apps or apps Trakt approved for server-side use.
        return {**fields, **({"client_secret": self._secret} if self._secret else {})}

    def _tokens(self, reply):
        data = json_body(reply)
        if not isinstance(data, dict):
            raise TrackerError("Trakt returned invalid OAuth tokens.")
        access, refresh, expires = (data.get(key) for key in ("access_token", "refresh_token", "expires_in"))
        if not all(isinstance(value, str) and value and not any(c.isspace() for c in value) for value in (access, refresh)):
            raise TrackerError("Trakt returned invalid OAuth tokens.")
        if type(expires) is not int or expires <= 0:
            raise TrackerError("Trakt returned an invalid OAuth expiration.")
        return Tokens(access, refresh, self.clock.time() + expires)

    def authorize(self, show_code):
        reply = self._post("/oauth/device/code", {})
        if reply.status != 200:
            raise TrackerError(f"Trakt could not start device authorization (HTTP {reply.status}).")
        data = json_body(reply)
        try:
            device, code, uri, interval, expires = (data[k] for k in (
                "device_code", "user_code", "verification_url", "interval", "expires_in"))
            parsed = urlsplit(uri)
            valid = (parsed.scheme == "https" and parsed.hostname in {"auth.trakt.tv", "trakt.tv", "www.trakt.tv"}
                     and not parsed.username and isinstance(code, str) and code.isascii() and code.isalnum()
                     and isinstance(device, str) and bool(device) and type(interval) is int and interval > 0
                     and type(expires) is int and expires > 0)
        except (KeyError, TypeError, ValueError, AttributeError):
            valid = False
        if not valid:
            raise TrackerError("Trakt returned invalid device authorization instructions.")
        deadline = self.clock.monotonic() + expires
        show_code(uri, code)
        while self.clock.monotonic() + interval < deadline:
            self.clock.sleep(interval)
            reply = self._post("/oauth/device/token", self._token_fields({"code": device}))
            if reply.status == 200:
                return self._tokens(reply)
            body = json_body(reply) if reply.body.lstrip().startswith(b"{") else {}
            error = body.get("error") if isinstance(body, dict) else None
            if reply.status == 429 or error == "slow_down":
                value = next((v for k, v in reply.headers.items() if k.lower() == "retry-after"), "")
                interval = max(interval + 5, int(value) if value.isdigit() else 0)
            elif error != "authorization_pending" and (reply.status != 400 or error is not None):
                raise TrackerError(f"Trakt device authorization ended (HTTP {reply.status}).")
        raise TrackerError("The Trakt device code expired. Start authorization again.")

    def refresh(self, tokens):
        reply = self._post("/oauth/token", self._token_fields({
            "refresh_token": tokens.refresh, "grant_type": "refresh_token", "redirect_uri": self.redirect_uri,
        }))
        if reply.status in (400, 401, 403):
            body = json_body(reply) if reply.body.lstrip().startswith(b"{") else {}
            error = body.get("error") if isinstance(body, dict) else None
            reason = f" ({error})" if isinstance(error, str) and error.replace("_", "").isalnum() else ""
            raise AuthorizationExpired(f"Trakt authorization expired or was revoked{reason}. Reconnect Trakt.")
        if reply.status != 200:
            raise TrackerError(f"Trakt could not refresh authorization (HTTP {reply.status}). Reauthorize this profile if needed.")
        return self._tokens(reply)


class TraktSession:
    def __init__(self, oauth: TraktOAuth, token_store: TokenStore, *, renew_before=60):
        self.oauth = oauth
        self.store = token_store
        self.renew_before = renew_before

    def _load(self):
        tokens = self.store.load()
        if tokens is None or not math.isfinite(tokens.expires_at):
            raise TrackerError("Authorize this local Trakt profile first.")
        return tokens

    def _due(self, tokens):
        return tokens.expires_at <= self.oauth.clock.time() + self.renew_before

    def access(self, rejected=None):
        tokens = self._load()
        if tokens.access == rejected or self._due(tokens):
            tokens = self.renew(stale=tokens.access)
        return tokens.access

    def renew(self, stale=None):
        """Exchange the refresh token for new tokens and store them at once. Refresh tokens are single-use: renewals
        are serialized (across processes when the store supports it) and re-read the stored tokens first, so a worker
        that lost the race uses the tokens another one just stored instead of spending an invalidated refresh token.
        ``stale`` is the access token the caller saw; None forces a renewal."""
        renewal = getattr(self.store, "renewal", None)
        with renewal() if renewal else nullcontext():
            tokens = self._load()
            if stale is not None and tokens.access != stale and not self._due(tokens):
                return tokens                      # already renewed by another worker
            fresh = self.oauth.refresh(tokens)
            self.store.save(fresh)
            return fresh
