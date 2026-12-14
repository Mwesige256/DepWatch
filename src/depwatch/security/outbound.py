# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Outbound HTTP guard for GitHub requests.

Only ``api.github.com`` is reachable, and the host is fixed in code. Automatic
redirects are never followed. Response bodies are read as a stream and stop at
the size limit, so an oversized response is never buffered in full.
"""

from __future__ import annotations

import http.client
import random
import ssl
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from depwatch.errors import ApiError

GITHUB_API_HOST = "api.github.com"
CONNECT_TIMEOUT_SECONDS = 3.0
READ_TIMEOUT_SECONDS = 10.0
MAX_ATTEMPTS = 3  # one request plus two retries
RETRYABLE_STATUSES = frozenset({500, 502, 503, 504})
BACKOFF_BASE_SECONDS = 0.5
BACKOFF_CAP_SECONDS = 4.0
MAX_REQUESTS_PER_ANALYSIS = 10
CHUNK_SIZE = 64 * 1024
_KEPT_HEADERS = frozenset(
    {
        "content-type",
        "etag",
        "location",
        "retry-after",
        "x-ratelimit-remaining",
        "x-ratelimit-reset",
    }
)


class TransportTimeout(Exception):
    """A connect or read timeout. Retryable."""


class TransportFailure(Exception):
    """A connection-level failure. Retryable."""


class TransportTLSFailure(Exception):
    """TLS negotiation or certificate verification failed. Not retried."""


class ResponseTooLarge(Exception):
    """The response exceeded its byte limit. Reading stopped at the limit."""


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes


@dataclass
class RequestBudget:
    """Counts outbound requests for one analysis, including retries and redirects."""

    limit: int = MAX_REQUESTS_PER_ANALYSIS
    used: int = field(default=0)

    def consume(self) -> None:
        if self.used >= self.limit:
            raise ApiError(
                503,
                "github_request_budget_exceeded",
                "This analysis needed more GitHub requests than the limit allows.",
            )
        self.used += 1


class _Connection(Protocol):
    sock: Any

    def connect(self) -> None: ...
    def request(self, method: str, url: str, headers: Mapping[str, str]) -> None: ...
    def getresponse(self) -> Any: ...
    def close(self) -> None: ...


ConnectionFactory = Callable[[str, float], _Connection]


def _default_connection(host: str, timeout: float) -> _Connection:
    # create_default_context verifies certificates and host names; never disabled.
    context = ssl.create_default_context()
    return http.client.HTTPSConnection(host, timeout=timeout, context=context)


class OutboundClient:
    """Performs GET requests to the fixed GitHub API host."""

    def __init__(
        self,
        *,
        host: str = GITHUB_API_HOST,
        connect_timeout: float = CONNECT_TIMEOUT_SECONDS,
        read_timeout: float = READ_TIMEOUT_SECONDS,
        connection_factory: ConnectionFactory | None = None,
        sleep: Callable[[float], None] = time.sleep,
        random_source: Callable[[], float] | None = None,
    ) -> None:
        self._host = host
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._connection_factory = connection_factory or _default_connection
        self._sleep = sleep
        self._random = random_source or random.SystemRandom().random

    def get(
        self,
        path: str,
        *,
        headers: Mapping[str, str],
        max_bytes: int,
        budget: RequestBudget,
    ) -> HttpResponse:
        """GET ``path`` on the fixed host, with retries for transient failures.

        Returns the final response, including non-2xx responses, so the caller can
        classify it. Raises :class:`TransportTimeout`, :class:`TransportFailure`,
        :class:`TransportTLSFailure`, or :class:`ResponseTooLarge` when no usable
        response was received.
        """
        _validate_path(path)
        for attempt in range(MAX_ATTEMPTS):
            budget.consume()
            is_last = attempt == MAX_ATTEMPTS - 1
            try:
                response = self._send(path, headers, max_bytes)
            except (TransportTimeout, TransportFailure):
                if is_last:
                    raise
                self._backoff(attempt)
                continue
            if response.status in RETRYABLE_STATUSES and not is_last:
                self._backoff(attempt)
                continue
            return response
        raise AssertionError("unreachable: the final attempt always returns or raises")

    def _backoff(self, attempt: int) -> None:
        # Full jitter: a uniform delay between zero and the exponential bound.
        bound = min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * (2**attempt))
        self._sleep(self._random() * bound)

    def _send(self, path: str, headers: Mapping[str, str], max_bytes: int) -> HttpResponse:
        connection = self._connection_factory(self._host, self._connect_timeout)
        try:
            _connect(connection)
            # The connect timeout applies only while connecting; reads get their own limit.
            connection.sock.settimeout(self._read_timeout)
            raw = _request(connection, path, headers)
            declared = raw.getheader("Content-Length")
            if declared is not None and declared.isdigit() and int(declared) > max_bytes:
                raise ResponseTooLarge
            body = _read_limited(raw, max_bytes)
            kept = {k.lower(): v for k, v in raw.getheaders() if k.lower() in _KEPT_HEADERS}
            return HttpResponse(status=raw.status, headers=kept, body=body)
        finally:
            connection.close()


def _connect(connection: _Connection) -> None:
    try:
        connection.connect()
    except ssl.SSLError:
        raise TransportTLSFailure from None
    except TimeoutError:
        raise TransportTimeout from None
    except OSError:
        raise TransportFailure from None


def _request(connection: _Connection, path: str, headers: Mapping[str, str]) -> Any:
    try:
        connection.request("GET", path, dict(headers))
        return connection.getresponse()
    except ssl.SSLError:
        raise TransportTLSFailure from None
    except TimeoutError:
        raise TransportTimeout from None
    except (OSError, http.client.HTTPException):
        raise TransportFailure from None


def _read_limited(raw: Any, max_bytes: int) -> bytes:
    """Read the body in chunks, never requesting more than the remaining limit."""
    chunks: list[bytes] = []
    total = 0
    while True:
        # Ask for one byte past the limit so that an oversized body is detected
        # without reading more than necessary.
        wanted = min(CHUNK_SIZE, max_bytes + 1 - total)
        try:
            chunk = raw.read(wanted)
        except TimeoutError:
            raise TransportTimeout from None
        except (OSError, http.client.HTTPException):
            raise TransportFailure from None
        if not chunk:
            return b"".join(chunks)
        total += len(chunk)
        if total > max_bytes:
            raise ResponseTooLarge
        chunks.append(chunk)


def _validate_path(path: str) -> None:
    """Reject anything that could change the destination host or the request shape."""
    forbidden = ("://", "@", "#", "\\", "/../", "/./")
    if (
        not path.startswith("/")
        or path.startswith("//")
        or any(token in path for token in forbidden)
        or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in path)
    ):
        raise ValueError("outbound path failed validation")
