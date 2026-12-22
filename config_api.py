"""AIOMetadata configuration client and redacted publication comparisons."""

from __future__ import annotations

from hashlib import sha256
from http.client import HTTPException
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID


class ConfigError(Exception):
    """A configuration operation stopped without exposing response data."""


class VersionConflict(ConfigError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


SERVER_FIELDS = {"configVersion", "lastModified", "configHash"}
SAFE_FIELD_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}\Z")
PRIVATE_FIELD_NAME = re.compile(r"password|secret|token|pin|credentials|key", re.I)


class ConfigClient:
    def __init__(self, base_url: str, user_uuid: str, password: str, timeout: float = 15, *,
                 allow_docker_http: bool | None = None) -> None:
        # Operator switch for a container deployment beside AIOMetadata: plain HTTP to a bare Docker container name on
        # the private bridge (http://aiometadata:3232), as the P1.3/P3.4 workers used. Never set by dashboard input.
        if allow_docker_http is None:
            allow_docker_http = os.environ.get("CURATA_AIOMETADATA_DOCKER_HTTP") == "1"
        try:
            origin = urlsplit(base_url)
            port = origin.port
            self._uuid = str(UUID(user_uuid))
        except (AttributeError, TypeError, ValueError):
            raise ConfigError("Invalid configuration UUID or API URL.") from None
        loopback = origin.hostname in {"127.0.0.1", "::1", "localhost"}
        docker_host = allow_docker_http and re.fullmatch(r"[a-z][a-z0-9-]{0,62}", origin.hostname or "")
        if (
            not origin.hostname
            or origin.username is not None
            or origin.path not in {"", "/"}
            or origin.query
            or origin.fragment
            or port == 0
            or (origin.scheme != "https" and not (origin.scheme == "http" and (loopback or docker_host)))
        ):
            raise ConfigError("Use an HTTPS origin or a loopback HTTP origin for an SSH tunnel.")
        if not isinstance(password, str) or not password:
            raise ConfigError("A configuration password is required.")
        self._base_url = base_url.rstrip("/")
        self._password = password
        self._timeout = timeout
        self._opener = build_opener(ProxyHandler({}), NoRedirect())

    @property
    def target_fingerprint(self) -> str:
        return sha256(self._uuid.encode("ascii")).hexdigest()

    def _request(self, action: str, method: str, fields: dict) -> dict:
        request = Request(
            f"{self._base_url}/api/config/{action}/{self._uuid}",
            data=json.dumps({**fields, "password": self._password}, allow_nan=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method=method,
        )
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                result = json.load(response)
        except HTTPError as error:
            with error:
                if action == "update" and error.code == 409:
                    try:
                        detail = json.load(error)
                    except (UnicodeError, ValueError):
                        detail = None
                    if isinstance(detail, dict) and detail.get("code") == "CONFIG_CHANGED":
                        raise VersionConflict("Configuration version changed during the update.") from None
            raise ConfigError(f"Configuration {action} returned HTTP {error.code}.") from None
        except (URLError, OSError, HTTPException, UnicodeError, ValueError):
            raise ConfigError(f"Could not read the configuration {action} response.") from None
        if not isinstance(result, dict) or result.get("success") is not True or result.get("userUUID") != self._uuid:
            raise ConfigError(f"Configuration {action} did not confirm the requested UUID.")
        return result

    def load(self) -> dict:
        config = self._request("load", "POST", {}).get("config")
        if not isinstance(config, dict):
            raise ConfigError("Configuration load returned an invalid configuration object.")
        return config

    def check_catalog(self, url: str, expected: dict) -> str:
        """Use AIOMetadata's guarded addon fetch, without configuration credentials or redirects."""
        query = urlencode({"url": url})
        request = Request(f"{self._base_url}/api/proxy-manifest?{query}",
                          headers={"Accept": "application/json", "Cache-Control": "no-store"})
        try:
            try:
                response = self._opener.open(request, timeout=min(self._timeout, 6))
            except HTTPError as error:
                response = error
            with response:
                if response.code not in (200, 400):
                    return "unverified"
                raw = response.read(4097)
                if len(raw) > 4096:
                    return "unverified"
                data = json.loads(raw)
                if response.code == 200 and data == expected:
                    return "verified"
                if response.code == 400 and isinstance(data, dict):
                    reason = data.get("error")
                    if isinstance(reason, str) and "OUTBOUND_ALLOWED_PRIVATE_HOSTS" in reason:
                        return "blocked"
        except (URLError, OSError, HTTPException, ValueError, RecursionError):
            pass
        return "unverified"

    def update(self, config: dict, base_version: int) -> int:
        result = self._request("update", "PUT", {"config": config, "baseVersion": base_version})
        version = config_version(result)
        if version <= base_version:
            raise ConfigError("Configuration update did not return a newer version.")
        return version


def config_version(config: dict) -> int:
    version = config.get("configVersion", 0)
    if type(version) is not int or version < 0:
        raise ConfigError("Configuration has an invalid version.")
    return version


def differences(expected, actual, path: str = "config") -> list[str]:
    """Report paths only and redact sensitive or arbitrary object keys."""
    if type(expected) is not type(actual):
        return [path]
    if isinstance(expected, dict):
        changed = []
        for key in sorted(expected.keys() | actual.keys()):
            if path == "config" and key in SERVER_FIELDS:
                continue
            visible = SAFE_FIELD_NAME.fullmatch(key) and not PRIVATE_FIELD_NAME.search(key)
            child = f"{path}.{key}" if visible else f"{path}.[redacted]"
            if key not in expected or key not in actual:
                changed.append(child)
            elif visible:
                changed.extend(differences(expected[key], actual[key], child))
            elif not strictly_equal(expected[key], actual[key]):
                changed.append(child)
        return changed
    if isinstance(expected, list):
        if len(expected) != len(actual):
            return [path]
        return [
            child
            for index, (left, right) in enumerate(zip(expected, actual))
            for child in differences(left, right, f"{path}[{index}]")
        ]
    return [] if expected == actual else [path]


def strictly_equal(expected, actual) -> bool:
    return json.dumps(expected, sort_keys=True) == json.dumps(actual, sort_keys=True)
