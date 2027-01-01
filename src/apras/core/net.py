"""One HTTP client for every model, and one vocabulary for everything that can go wrong.

There is deliberately no retrying here. Client libraries like to retry on their own, silently and
for as long as a server tells them to, which to the person waiting looks like a frozen app. What
to do about a failure is decided in one place, `core.router`, where another model is available.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import threading
import time
from collections.abc import Iterator
from typing import Any

import httpx2 as httpx

from apras import __version__

log = logging.getLogger(__name__)

KEEP_ALIVE = 100.0  # seconds. Shorter than the time after which servers hang up by themselves.
CONNECT, SILENCE = 5.0, 45.0
ASLEEP = 4.0  # seconds the wall clock may run ahead before the computer must have been asleep

# Kinds of failure. The router knows what to do about each.
LIMIT = "limit"  # too many requests this minute
DAY = "day"  # nothing left today
NEVER = "never"  # this key cannot use this model
KEY = "key"  # the key is wrong
CREDIT = "credit"  # a paid account has run dry
BUSY = "busy"  # the server is overloaded or broken
REJECTED = "rejected"  # the request itself was refused
NETWORK = "network"  # no connection could be made
CUT = "cut"  # the other side hung up
TIMEOUT = "timeout"  # nothing answered in time
EMPTY = "empty"  # an answer with nothing in it


class Failure(Exception):
    """Why a request did not work. Carries no part of the conversation."""

    def __init__(self, kind: str, wait: float | None = None, *, status: int = 0, limit: int = 0):
        super().__init__(f"{kind} status={status} wait={wait}")
        self.kind, self.wait, self.status = kind, wait, status
        self.limit = limit  # requests per minute, when the server says so


class Net:
    """A pool of open connections. Safe to use from any thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._client: httpx.Client | None = None
        self._wall, self._steady = time.time(), time.monotonic()

    def _open(self) -> httpx.Client:
        return httpx.Client(
            timeout=httpx.Timeout(SILENCE, connect=CONNECT, pool=CONNECT),
            limits=httpx.Limits(max_connections=12, keepalive_expiry=KEEP_ALIVE),
            headers={"User-Agent": f"apras/{__version__}"},
            follow_redirects=False,
        )

    def client(self, fresh: bool = False) -> httpx.Client:
        """The shared client. A new one is made after sleep, because old connections are dead.

        The steady clock stops while a computer sleeps and the wall clock does not. A connection
        from before the nap still looks open, and a request on it would hang until it times out.
        """
        with self._lock:
            wall, steady = time.time(), time.monotonic()
            slept = (wall - self._wall) - (steady - self._steady) > ASLEEP
            self._wall, self._steady = wall, steady
            if self._client is None or slept or fresh:
                # The old one is not closed here: another thread may still be reading from it.
                self._client = self._open()
            return self._client

    def get(self, url: str, headers: dict[str, str], timeout: float = 8.0) -> dict[str, Any]:
        """A small lookup. Raises Failure."""
        try:
            answer = self.client().get(url, headers=headers, timeout=timeout)
        except httpx.HTTPError as exc:
            raise _unreachable(exc) from exc
        if answer.status_code >= 400:
            raise read_failure(answer.status_code, answer.headers, answer.text)
        with contextlib.suppress(ValueError):
            found = answer.json()
            if isinstance(found, dict):
                return found
        return {}

    def events(
        self,
        url: str,
        headers: dict[str, str],
        body: dict[str, Any],
        *,
        fresh: bool = False,
        silence: float = SILENCE,
    ) -> Iterator[dict[str, Any]]:
        """Send one request and yield the JSON of each server-sent event. Raises Failure."""
        content = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        head = {**headers, "Content-Type": "application/json", "Accept": "text/event-stream"}
        limits = httpx.Timeout(silence, connect=CONNECT, pool=CONNECT)
        try:
            with self.client(fresh).stream(
                "POST", url, headers=head, content=content, timeout=limits
            ) as answer:
                if answer.status_code >= 400:
                    answer.read()
                    raise read_failure(answer.status_code, answer.headers, answer.text)
                # Reading to the very end, past the last event, keeps the connection usable.
                for line in answer.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        event = json.loads(data)
                    except ValueError as exc:
                        raise Failure(BUSY) from exc
                    if isinstance(event, dict):
                        yield event
        except httpx.HTTPError as exc:
            raise _unreachable(exc) from exc


def _unreachable(exc: Exception) -> Failure:
    log.info("Connection problem: %s", type(exc).__name__)
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.ProxyError)):
        return Failure(NETWORK)
    return Failure(TIMEOUT if isinstance(exc, httpx.TimeoutException) else CUT)


def _seconds(text: str) -> float | None:
    """A time as servers write it: "34", "34.5s", "2m59.56s" or "1h2m3s"."""
    match = re.fullmatch(r"\s*(?:(\d+)h)?(?:(\d+)m(?!s))?(?:([\d.]+)s?)?\s*", text or "")
    if match is None or not any(match.groups()):
        return None
    hours, minutes, seconds = (float(part or 0) for part in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def _error(text: str) -> dict[str, Any]:
    try:
        body = json.loads(text)
    except ValueError:
        return {}
    if isinstance(body, list) and body:
        body = body[0]
    error = body.get("error", body) if isinstance(body, dict) else {}
    return error if isinstance(error, dict) else {"message": str(error)}


def read_failure(status: int, headers: Any, text: str) -> Failure:
    """Work out what an error response means. Every supplier words this differently."""
    error = _error(text)
    said = f"{error.get('code', '')} {error.get('status', '')} {error.get('message', '')}".lower()
    details = [d for d in error.get("details") or [] if isinstance(d, dict)]
    quotas = [v for d in details for v in d.get("violations") or [] if isinstance(v, dict)]
    wait = _seconds(str(headers.get("retry-after", "")))
    for detail in details:
        wait = _seconds(str(detail.get("retryDelay", ""))) or wait
    if wait is None and (again := re.search(r"(?:retry|try again) in ([\dhms.]+\d*s)", said)):
        wait = _seconds(again.group(1))

    if status in (401, 403) or "api key not valid" in said or "api_key_invalid" in said:
        return Failure(KEY, status=status)
    # "Check your plan and billing details" is how Google words an ordinary free limit, so the
    # word billing proves nothing.
    if status == 402 or re.search(r"(insufficient|depleted|exhausted|out of)\W.*credit", said):
        return Failure(CREDIT, status=status)
    if status == 429:
        names = " ".join(str(q.get("quotaId", "")) for q in quotas)
        values = [str(q.get("quotaValue", "")) for q in quotas]
        if "0" in values or re.search(r"\blimit: 0\b", said):
            return Failure(NEVER, status=status)
        daily = (
            "PerDay" in names
            or "quota_exceeded" in said
            or "per day" in said
            or headers.get("x-ratelimit-remaining-requests") == "0"
            or (wait or 0) > 3600
        )
        if daily:
            return Failure(DAY, wait, status=status)
        minute = [v for q, v in zip(quotas, values, strict=True) if _per_minute(q) and v.isdigit()]
        return Failure(LIMIT, wait, status=status, limit=int(minute[0]) if minute else 0)
    if status == 404:
        return Failure(NEVER, status=status)
    if status in (400, 413, 422):
        return Failure(REJECTED, status=status)
    return Failure(BUSY, wait, status=status)


def _per_minute(quota: dict[str, Any]) -> bool:
    name = str(quota.get("quotaId", ""))
    return "PerMinute" in name and "Token" not in name


def event_failure(error: Any) -> Failure:
    """The same, for an error that arrives in the middle of a stream."""
    error = error if isinstance(error, dict) else {}
    code = str(error.get("code", "")).lower()
    named = {"rate_limit_exceeded": 429, "quota_exceeded": 429, "invalid_request": 400}
    status = int(code) if code.isdigit() else named.get(code, 503)
    return read_failure(status, {}, json.dumps({"error": error}))
