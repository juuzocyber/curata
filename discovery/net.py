"""Network primitives: transport, clock, rate limiting, budgets, retries, dedupe.

Everything time-related goes through :class:`Clock` so tests run instantly and
deterministically with :class:`FakeClock`.
"""
from __future__ import annotations

import email.utils
import random
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Callable, Mapping, Protocol, TypeVar
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

T = TypeVar("T")


# ---------------------------------------------------------------- errors

class ProviderError(Exception):
    """Base class. Messages never include credentials or full URLs with secrets."""


class Cancelled(ProviderError):
    pass


class BudgetExhausted(ProviderError):
    pass


class CircuitOpen(ProviderError):
    pass


class AuthError(ProviderError):
    """401/403: configuration problem; stop all work instead of retrying."""


class NotFound(ProviderError):
    pass


class RateLimited(ProviderError):
    pass


class TransientError(ProviderError):
    pass


class BadRequest(ProviderError):
    pass


class CacheMiss(ProviderError):
    """Offline (cache-only) mode found no usable cached response."""


# ---------------------------------------------------------------- time

class Clock(Protocol):
    def time(self) -> float: ...            # wall clock (epoch seconds)
    def monotonic(self) -> float: ...
    def sleep(self, seconds: float, cancel: "CancelToken | None" = None) -> None: ...


class SystemClock:
    def time(self) -> float:
        return time.time()

    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float, cancel: "CancelToken | None" = None) -> None:
        if seconds <= 0:
            return
        if cancel is None:
            time.sleep(seconds)
        elif cancel.wait(seconds):
            raise Cancelled("Cancelled while waiting")


class FakeClock:
    """Deterministic clock; sleeping advances time instantly. Thread-safe."""

    def __init__(self, start: float = 1_790_000_000.0) -> None:
        self._now = start
        self._mono = 0.0
        self._lock = threading.Lock()
        self.slept = 0.0

    def time(self) -> float:
        with self._lock:
            return self._now

    def monotonic(self) -> float:
        with self._lock:
            return self._mono

    def advance(self, seconds: float) -> None:
        with self._lock:
            self._now += seconds
            self._mono += seconds

    def sleep(self, seconds: float, cancel: "CancelToken | None" = None) -> None:
        if cancel is not None and cancel.cancelled:
            raise Cancelled("Cancelled while waiting")
        if seconds > 0:
            with self._lock:
                self.slept += seconds
            self.advance(seconds)


class CancelToken:
    def __init__(self) -> None:
        self._event = threading.Event()
        self.reason = ""

    def cancel(self, reason: str = "cancelled") -> None:
        self.reason = reason
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise Cancelled(self.reason or "cancelled")

    def wait(self, seconds: float) -> bool:
        return self._event.wait(seconds)


# ---------------------------------------------------------------- limits

class RateLimiter:
    """Token bucket shared by all worker threads, with a global pause for 429s."""

    def __init__(self, rate_per_second: float, burst: int, clock: Clock) -> None:
        if rate_per_second <= 0 or burst < 1:
            raise ValueError("rate must be positive and burst >= 1")
        self.rate = rate_per_second
        self.burst = burst
        self._clock = clock
        self._tokens = float(burst)
        self._updated = clock.monotonic()
        self._paused_until = 0.0
        self._lock = threading.Lock()
        self.waited = 0.0

    def pause(self, seconds: float) -> None:
        with self._lock:
            self._paused_until = max(self._paused_until, self._clock.monotonic() + seconds)
            self._tokens = 0.0

    def acquire(self, cancel: CancelToken | None = None) -> float:
        elapsed = 0.0
        while True:
            if cancel is not None:
                cancel.raise_if_cancelled()
            with self._lock:
                now = self._clock.monotonic()
                if now < self._paused_until:
                    wait = self._paused_until - now
                else:
                    self._tokens = min(self.burst, self._tokens + (now - self._updated) * self.rate)
                    self._updated = now
                    if self._tokens >= 1.0 - 1e-9:  # tolerance: float refill can land at 0.9999999
                        self._tokens = max(0.0, self._tokens - 1.0)
                        return elapsed
                    # A floor on the wait avoids spinning on sub-resolution sleeps.
                    wait = max((1.0 - self._tokens) / self.rate, 1e-3)
                self.waited += wait
                elapsed += wait
            self._clock.sleep(wait, cancel)


class RequestBudget:
    """Hard cap on network requests for one refresh run (cache hits are free)."""

    def __init__(self, limit: int | None) -> None:
        self.shared = False
        self.verify_reserve = 0
        self.limit = limit
        self.used = 0
        self._lock = threading.Lock()

    def consume(self) -> None:
        with self._lock:
            if self.limit is not None and self.used >= self.limit:
                raise BudgetExhausted(f"Request budget of {self.limit} exhausted")
            self.used += 1

    @property
    def remaining(self) -> int | None:
        with self._lock:
            return None if self.limit is None else max(0, self.limit - self.used)


class CircuitBreaker:
    """Opens after consecutive failures so a provider outage stops quickly."""

    def __init__(self, threshold: int, cooldown: float, clock: Clock) -> None:
        self.threshold = threshold
        self.cooldown = cooldown
        self._clock = clock
        self._failures = 0
        self._opened_at: float | None = None
        self._lock = threading.Lock()

    def check(self) -> None:
        with self._lock:
            if self._opened_at is None:
                return
            if self._clock.monotonic() - self._opened_at >= self.cooldown:
                self._opened_at = None  # half-open: allow a trial request
                self._failures = self.threshold - 1
                return
            raise CircuitOpen("Provider circuit is open after repeated failures")

    def success(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_at = None

    def failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= self.threshold and self._opened_at is None:
                self._opened_at = self._clock.monotonic()

    def trip(self) -> None:
        with self._lock:
            self._failures = self.threshold
            self._opened_at = self._clock.monotonic()


class SingleFlight:
    """Concurrent callers with the same key share one in-flight call."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._calls: dict[str, Future] = {}
        self.shared = 0

    def do(self, key: str, fn: Callable[[], T]) -> T:
        with self._lock:
            future = self._calls.get(key)
            leader = future is None
            if leader:
                future = Future()
                self._calls[key] = future
            else:
                self.shared += 1
        if not leader:
            return future.result()
        try:
            result = fn()
        except BaseException as error:
            future.set_exception(error)
            raise
        else:
            future.set_result(result)
            return result
        finally:
            with self._lock:
                self._calls.pop(key, None)


# ---------------------------------------------------------------- transport

@dataclass(frozen=True, slots=True)
class Response:
    status: int
    headers: Mapping[str, str]
    body: bytes


class Transport(Protocol):
    def get(self, url: str, headers: Mapping[str, str], timeout: float) -> Response: ...


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class UrllibTransport:
    """Real HTTPS transport (stdlib). Not exercised by the automated tests."""

    def __init__(self) -> None:
        self._opener = build_opener(_NoRedirect())

    def get(self, url: str, headers: Mapping[str, str], timeout: float) -> Response:
        if not url.startswith("https://"):
            raise BadRequest("Only HTTPS provider URLs are allowed")
        request = Request(url, headers=dict(headers), method="GET")
        try:
            with self._opener.open(request, timeout=timeout) as reply:
                return Response(reply.status, {k.lower(): v for k, v in reply.headers.items()}, reply.read())
        except HTTPError as error:
            with error:
                body = error.read() if error.fp else b""
                return Response(error.code, {k.lower(): v for k, v in (error.headers or {}).items()}, body)
        except (URLError, TimeoutError, OSError) as error:
            raise TransientError(f"Network error: {type(error).__name__}") from None


# ---------------------------------------------------------------- retry policy

@dataclass(slots=True)
class RetryPolicy:
    max_attempts: int = 4
    base_delay: float = 1.0
    max_delay: float = 30.0
    max_retry_after: float = 120.0
    rng: random.Random = field(default_factory=lambda: random.Random(0))

    def backoff(self, attempt: int) -> float:
        """Full-jitter exponential backoff (AWS architecture blog technique)."""
        ceiling = min(self.max_delay, self.base_delay * (2 ** attempt))
        return self.rng.uniform(ceiling / 2, ceiling)

    def retry_after(self, headers: Mapping[str, str], clock: Clock) -> float | None:
        value = headers.get("retry-after")
        if not value:
            return None
        value = value.strip()
        if value.isdigit():
            return min(float(value), self.max_retry_after)
        try:
            when = email.utils.parsedate_to_datetime(value).timestamp()
        except (TypeError, ValueError):
            return None
        return max(0.0, min(when - clock.time(), self.max_retry_after))
