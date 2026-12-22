"""OpenRouter chat-completions client (stdlib only).

Documented behaviour this relies on (openrouter.ai/docs, read 2026-11-27):

* ``POST https://openrouter.ai/api/v1/chat/completions`` with ``Authorization: Bearer <key>``.
* ``response_format: {"type": "json_schema", "json_schema": {"name", "strict", "schema"}}``;
  ``provider.require_parameters: true`` routes only to endpoints that support it.
* ``usage`` (prompt_tokens, completion_tokens, cost) is always returned; ``usage.include``
  is deprecated.
* Errors are ``{"error": {"code", "message", "metadata"}}`` with the same HTTP status, **but**
  errors during generation can arrive in an HTTP 200 body, at the top level or on a choice.
* 429/503 (and in-flight-budget 402) may carry ``Retry-After``.

Nothing here decides whether a call is allowed: :class:`~discovery.ai.planner.ThemePlanner`
checks the budget before every attempt and settles the ledger after it.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from ..net import CancelToken, Clock, Response, RetryPolicy, _NoRedirect

API_BASE = "https://openrouter.ai/api/v1"
ENDPOINT = API_BASE + "/chat/completions"


class AIError(Exception):
    retryable = False
    stop_run = False        # no further calls this run (auth, credits, key budget)
    billable = False        # the attempt may have been charged (unknown outcome)


class AITransient(AIError):
    retryable = True


class AITimeout(AITransient):
    billable = True


class AIRateLimited(AITransient):
    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class AIAuthError(AIError):
    stop_run = True


class AIPaymentRequired(AIError):
    stop_run = True


class AIRejected(AIError):
    """Bad request, moderation, unsupported parameters or context too long: do not retry unchanged."""


class AINoRoute(AIRejected):
    """No endpoint satisfies the routing requirements (e.g. ZDR for this model). Not billed."""


class AIInvalidOutput(AIError):
    """The call succeeded (and was billed) but the content is unusable."""
    billable = True


class PostTransport(Protocol):
    def post(self, url: str, headers: Mapping[str, str], body: bytes, timeout: float) -> Response: ...
    def get(self, url: str, headers: Mapping[str, str], timeout: float) -> Response: ...


class UrllibPostTransport:
    """HTTPS-only POST without redirects. Not exercised by the automated tests."""

    def __init__(self) -> None:
        self._opener = build_opener(_NoRedirect())

    def post(self, url: str, headers: Mapping[str, str], body: bytes, timeout: float) -> Response:
        if not url.startswith("https://"):
            raise AIRejected("Only HTTPS endpoints are allowed")
        request = Request(url, data=body, headers=dict(headers), method="POST")
        try:
            with self._opener.open(request, timeout=timeout) as reply:
                return Response(reply.status, {k.lower(): v for k, v in reply.headers.items()}, reply.read())
        except HTTPError as error:
            with error:
                return Response(error.code, {k.lower(): v for k, v in (error.headers or {}).items()},
                                error.read() if error.fp else b"")
        except TimeoutError:
            raise AITimeout("request timed out") from None
        except (URLError, OSError) as error:
            raise AITransient(f"network error: {type(error).__name__}") from None

    def get(self, url: str, headers: Mapping[str, str], timeout: float) -> Response:
        if not url.startswith("https://"):
            raise AIRejected("Only HTTPS endpoints are allowed")
        request = Request(url, headers=dict(headers), method="GET")
        try:
            with self._opener.open(request, timeout=timeout) as reply:
                return Response(reply.status, {k.lower(): v for k, v in reply.headers.items()}, reply.read())
        except HTTPError as error:
            with error:
                return Response(error.code, {k.lower(): v for k, v in (error.headers or {}).items()},
                                error.read() if error.fp else b"")
        except (URLError, OSError) as error:
            raise AITransient(f"network error: {type(error).__name__}") from None


@dataclass(slots=True)
class Completion:
    model: str
    content: str
    finish_reason: str | None
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float | None          # as reported by OpenRouter (usage.cost); None if absent
    generation_id: str | None
    seconds: float
    reasoning_tokens: int = 0
    attempts: list[dict[str, Any]] = field(default_factory=list)


def _error_from(status: int, error: Mapping[str, Any] | None, headers: Mapping[str, str], clock: Clock,
                retry: RetryPolicy) -> AIError:
    result = _classify(status, error or {}, headers, clock, retry)
    # provider text for local diagnostics (P4.3); the client never logs it
    meta = (error or {}).get("metadata") or {}
    result.detail = (str((error or {}).get("message") or "")[:200] + " | " + str(meta.get("provider_name") or "")
                     + " | " + str(meta.get("raw") or "")[:400])  # type: ignore[attr-defined]
    return result


def _classify(status: int, error: Mapping[str, Any], headers: Mapping[str, str], clock: Clock,
              retry: RetryPolicy) -> AIError:
    raw = error.get("code")
    code = int(raw) if str(raw).isdigit() else status
    metadata = error.get("metadata") or {}
    kind = str(metadata.get("error_type") or "")
    message = f"HTTP {code} {kind}".strip()  # provider messages are not logged: they may echo input
    wait = retry.retry_after(headers, clock)
    if code == 401 or kind == "authentication":
        return AIAuthError(message)
    if code == 402:
        if metadata.get("limit_source") == "openrouter_in_flight_budget" and wait is not None:
            return AIRateLimited(message, wait)
        return AIPaymentRequired(message)
    if code == 403:
        source = str(metadata.get("limit_source") or "")
        return AIPaymentRequired(message) if source.endswith("budget") or source.endswith("key_limit") else AIRejected(message)
    if code == 429:
        return AIRateLimited(message, wait)
    if code == 404 or (code == 503 and "requirement" in str(error.get("message", "")).casefold()):
        return AINoRoute(message)
    if code == 408 or code >= 500:
        return AITimeout(message) if code in (408, 504, 524) else AITransient(message)
    return AIRejected(message)


class OpenRouterClient:
    def __init__(self, transport: PostTransport, api_key: str, clock: Clock, *, timeout: float = 45.0,
                 retry: RetryPolicy | None = None, app_title: str | None = None,
                 before_attempt: Callable[[int], None] | None = None) -> None:
        self.transport = transport
        self._api_key = api_key
        self.clock = clock
        self.timeout = timeout
        self.retry = retry or RetryPolicy(max_attempts=3, base_delay=2.0, max_delay=20.0, max_retry_after=60.0)
        self.app_title = app_title
        self.before_attempt = before_attempt   # budget hook: raises to stop before a (re)try

    def __repr__(self) -> str:
        return f"OpenRouterClient(transport={type(self.transport).__name__}, key=<redacted>)"

    def headers(self) -> dict[str, str]:
        out = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json",
               "Accept": "application/json"}
        if self.app_title:
            out["X-OpenRouter-Title"] = self.app_title
        return out

    def get_json(self, path: str, *, authorized: bool = False) -> Any:
        """Free metadata reads (``/models``, ``/endpoints/zdr``, ``/key``). No prompt content is sent."""
        headers = self.headers() if authorized else {"Accept": "application/json"}
        response = self.transport.get(API_BASE + path, headers, self.timeout)
        if response.status != 200:
            raise _error_from(response.status, None, response.headers, self.clock, self.retry)
        return json.loads(response.body.decode("utf-8"))

    def complete(self, body: Mapping[str, Any], cancel: CancelToken | None = None) -> Completion:
        provider = body.get("provider")
        if not isinstance(provider, Mapping) or provider.get("zdr") is not True or \
                provider.get("data_collection") != "deny" or provider.get("require_parameters") is not True:
            raise AIRejected("Curata requires zero-data-retention routing with data collection denied")
        encoded = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        attempts: list[dict[str, Any]] = []
        last: AIError | None = None
        for attempt in range(self.retry.max_attempts):
            if cancel is not None:
                cancel.raise_if_cancelled()
            if self.before_attempt is not None:
                try:
                    self.before_attempt(attempt)
                except Exception as error:
                    error.attempts = attempts  # type: ignore[attr-defined]
                    raise
            started = time.perf_counter()
            try:
                response = self.transport.post(ENDPOINT, self.headers(), encoded, self.timeout)
                completion = self._parse(response, body)
            except AIError as error:
                attempts.append({"attempt": attempt, "outcome": type(error).__name__, "billable": error.billable,
                                 "seconds": round(time.perf_counter() - started, 3)})
                error.attempts = attempts  # type: ignore[attr-defined]
                last = error
                if not error.retryable or attempt + 1 >= self.retry.max_attempts:
                    raise
                wait = getattr(error, "retry_after", None)
                self.clock.sleep(min(wait, self.retry.max_retry_after) if wait is not None else self.retry.backoff(attempt))
                continue
            completion.seconds = round(time.perf_counter() - started, 3)
            attempts.append({"attempt": attempt, "outcome": "ok", "seconds": completion.seconds})
            completion.attempts = attempts
            return completion
        raise last or AITransient("no attempt made")

    def _parse(self, response: Response, body: Mapping[str, Any]) -> Completion:
        try:
            data = json.loads(response.body.decode("utf-8")) if response.body else {}
        except (UnicodeDecodeError, ValueError):
            data = None
        if response.status != 200:
            raise _error_from(response.status, (data or {}).get("error") if isinstance(data, dict) else None,
                              response.headers, self.clock, self.retry)
        if not isinstance(data, dict):
            raise AITransient("HTTP 200 with a non-JSON body")
        if data.get("error"):
            raise _error_from(200, data["error"], response.headers, self.clock, self.retry)
        choices = data.get("choices") or []
        if not choices:
            raise AITransient("HTTP 200 without choices")
        choice = choices[0]
        if choice.get("error"):
            raise _error_from(200, choice["error"], response.headers, self.clock, self.retry)
        usage = data.get("usage") or {}
        content = (choice.get("message") or {}).get("content")
        finish = choice.get("finish_reason")
        prompt_tokens, completion_tokens = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
        cost = usage.get("cost")
        completion = Completion(
            model=str(data.get("model") or body.get("model")), content=content if isinstance(content, str) else "",
            finish_reason=finish, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
            cost_usd=float(cost) if isinstance(cost, (int, float)) else None,
            generation_id=str(data["id"]) if data.get("id") else None, seconds=0.0,
            reasoning_tokens=int(((usage.get("completion_tokens_details") or {}).get("reasoning_tokens")) or 0))
        if finish == "length":
            error = AIInvalidOutput("output truncated at max_completion_tokens")
            error.completion = completion  # type: ignore[attr-defined]
            raise error
        if finish == "content_filter" or not completion.content.strip():
            error = AIInvalidOutput(f"no usable content (finish_reason={finish})")
            error.completion = completion  # type: ignore[attr-defined]
            raise error
        return completion


def extract_json(content: str) -> Any:
    """Parse a JSON object from model content, tolerating a Markdown code fence."""
    text = content.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]
        text = text.rsplit("```", 1)[0]
    try:
        return json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except ValueError:
                pass
    raise AIInvalidOutput("content is not JSON")
