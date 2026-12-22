from __future__ import annotations

from http.client import HTTPException
import json
from typing import Mapping, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, ProxyHandler, build_opener

from config_api import NoRedirect
from discovery.net import ProviderError, Response


USER_AGENT = "Curata/0.10"


class TrackerError(ProviderError):
    """Safe to report without response bodies, account IDs or credentials."""


class TrackerTransport(Protocol):
    def request(self, method: str, url: str, headers: Mapping[str, str],
                body: bytes | None, timeout: float) -> Response: ...


class UrllibTrackerTransport:
    def __init__(self, *, max_bytes=None):
        self.max_bytes = max_bytes
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, method, url, headers, body, timeout):
        request = Request(url, data=body, headers=headers, method=method)
        try:
            response = self.opener.open(request, timeout=timeout)
        except HTTPError as error:
            response = error
        except (URLError, OSError, HTTPException):
            raise TrackerError("Trakt could not be reached.") from None
        try:
            with response:
                if self.max_bytes is None:
                    data = response.read()
                else:
                    data = response.read(self.max_bytes + 1)
                    size = response.headers.get("Content-Length")
                    if len(data) > self.max_bytes or (size is not None and size != str(len(data))):
                        raise TrackerError("Unexpected tracker response size.")
                return Response(response.code, {k.lower(): v for k, v in response.headers.items()}, data)
        except (OSError, HTTPException):
            raise TrackerError("Could not read the Trakt response.") from None


def json_body(response):
    try:
        return json.loads(response.body)
    except (UnicodeError, ValueError):
        raise TrackerError("Trakt returned an invalid JSON response.") from None
