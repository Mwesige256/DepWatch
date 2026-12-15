# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Outbound HTTP guard for GitHub requests.

Only ``api.github.com`` is reachable, and the host is fixed in code. Automatic
redirects are never followed. Response bodies are read as a stream and stop at
the size limit, so an oversized response is never buffered in full.
"""

from __future__ import annotations

import http.client
import os
import random
import socket
import ssl
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from depwatch.errors import ApiError

GITHUB_API_HOST = "api.github.com"
CONNECT_TIMEOUT_SECONDS = 3.0
READ_TIMEOUT_SECONDS = 10.0
# Hard cap on the total wall-clock time of one network attempt, from the start of
# connecting until the response body is fully read. Enforced by a monotonic watchdog
# that shuts the socket down, so a slow drip cannot extend an attempt past it.
ATTEMPT_SECONDS = CONNECT_TIMEOUT_SECONDS + READ_TIMEOUT_SECONDS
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
    """A connect or read timeout, or the attempt's total time cap. Retryable."""


class TransportFailure(Exception):
    """A connection-level failure. Retryable."""


class TransportTLSFailure(Exception):
    """TLS negotiation or certificate verification failed. Not retried."""


class TransportRejected(Exception):
    """The request could not be formed, for example a header value with a line break.

    Not retried. Carries no text from the request, so a secret in a header cannot
    reach logs through this exception.
    """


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


class _WatchedHTTPSConnection(http.client.HTTPSConnection):
    """An HTTPS connection that reports each socket to a watcher as soon as it exists.

    ``HTTPSConnection.connect`` assigns the raw socket and then the TLS-wrapped socket
    to ``self.sock``. Reporting both lets the attempt watchdog interrupt a stalled
    TCP connect or TLS handshake, not only the later request and body reads.
    """

    def __init__(self, host: str, timeout: float, context: ssl.SSLContext) -> None:
        self._watcher: Callable[[Any], None] | None = None
        super().__init__(host, timeout=timeout, context=context)

    @property  # type: ignore[override]
    def sock(self) -> Any:
        return self.__dict__.get("_sock")

    @sock.setter
    def sock(self, value: Any) -> None:
        self.__dict__["_sock"] = value
        watcher = self.__dict__.get("_watcher")
        if watcher is not None and value is not None:
            watcher(value)

    def watch(self, watcher: Callable[[Any], None]) -> None:
        self._watcher = watcher


def _default_connection(host: str, timeout: float) -> _Connection:
    # create_default_context verifies certificates and host names; never disabled.
    context = ssl.create_default_context()
    return _WatchedHTTPSConnection(host, timeout=timeout, context=context)  # type: ignore[return-value]


def _shutdown(sock: Any) -> None:
    """Abort blocked I/O on a socket. Uses the base class so an SSL wrapper is not reset."""
    if isinstance(sock, socket.socket):
        try:
            socket.socket.shutdown(sock, socket.SHUT_RDWR)
        except OSError:
            pass  # already closed or never connected: nothing left to abort


def _shutdown_fd(fd: int) -> None:
    """Shut down the socket behind a duplicated descriptor, then release the wrapper."""
    wrapper = socket.socket(fileno=fd)
    try:
        wrapper.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    finally:
        wrapper.detach()  # the descriptor is owned by the guard, not by this wrapper


class _AttemptGuard:
    """Owns the watchdog's view of one attempt's sockets.

    ``ssl`` takes over the original socket's file descriptor when it wraps it for
    TLS, so the watchdog keeps a duplicate of every descriptor it has seen. Shutting
    down a duplicate affects the same connection, including a handshake that is still
    blocked. A lock keeps the watchdog from touching a descriptor once it is closed.
    """

    def __init__(self) -> None:
        self.expired = threading.Event()
        self._lock = threading.Lock()
        self._fds: list[int] = []
        self._closed = False

    def watch_socket(self, sock: Any) -> None:
        with self._lock:
            if self._closed:
                return
            fd = os.dup(sock.fileno())
            self._fds.append(fd)
            if self.expired.is_set():
                _shutdown_fd(fd)

    def expire(self, connection: Any) -> None:
        # The connection's own socket is shut down under the lock too. close() takes
        # the same lock before the connection is closed, so a descriptor number that
        # is freed and reused elsewhere can never be shut down by mistake.
        with self._lock:
            if self._closed:
                return
            self.expired.set()
            for fd in self._fds:
                _shutdown_fd(fd)
            _shutdown(getattr(connection, "sock", None))

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for fd in self._fds:
                os.close(fd)
            self._fds.clear()


class OutboundClient:
    """Performs GET requests to the fixed GitHub API host."""

    def __init__(
        self,
        *,
        host: str = GITHUB_API_HOST,
        connect_timeout: float = CONNECT_TIMEOUT_SECONDS,
        read_timeout: float = READ_TIMEOUT_SECONDS,
        attempt_seconds: float = ATTEMPT_SECONDS,
        connection_factory: ConnectionFactory | None = None,
        sleep: Callable[[float], None] = time.sleep,
        random_source: Callable[[], float] | None = None,
    ) -> None:
        if not 0 < attempt_seconds <= ATTEMPT_SECONDS:
            raise ValueError("attempt_seconds must be greater than 0 and at most ATTEMPT_SECONDS")
        self._host = host
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._attempt_seconds = attempt_seconds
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
        """One network attempt, bounded in total by ``self._attempt_seconds``.

        The watchdog uses the monotonic clock. When it fires, it sets ``expired`` and
        shuts the socket down, which aborts any blocked connect, TLS, header or body
        read. Every outcome of an expired attempt is reported as a timeout.
        """
        guard = _AttemptGuard()
        connection = self._connection_factory(self._host, self._connect_timeout)
        if isinstance(connection, _WatchedHTTPSConnection):
            connection.watch(guard.watch_socket)
        watchdog = threading.Timer(self._attempt_seconds, guard.expire, (connection,))
        watchdog.daemon = True
        watchdog.start()
        try:
            return self._exchange(connection, path, headers, max_bytes, guard.expired)
        except (TransportFailure, TransportTLSFailure):
            if guard.expired.is_set():
                raise TransportTimeout from None
            raise
        finally:
            watchdog.cancel()
            guard.close()
            connection.close()

    def _exchange(
        self,
        connection: _Connection,
        path: str,
        headers: Mapping[str, str],
        max_bytes: int,
        expired: threading.Event,
    ) -> HttpResponse:
        _connect(connection)
        if expired.is_set():
            raise TransportTimeout
        # The connect timeout applies only while connecting; reads get their own limit.
        connection.sock.settimeout(self._read_timeout)
        raw = _request(connection, path, headers)
        if expired.is_set():
            raise TransportTimeout
        declared = raw.getheader("Content-Length")
        if declared is not None and declared.isdigit() and int(declared) > max_bytes:
            raise ResponseTooLarge
        body = _read_limited(raw, max_bytes, expired)
        kept = {k.lower(): v for k, v in raw.getheaders() if k.lower() in _KEPT_HEADERS}
        return HttpResponse(status=raw.status, headers=kept, body=body)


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
        connection.request("GET", path, headers=dict(headers))
        return connection.getresponse()
    except ssl.SSLError:
        raise TransportTLSFailure from None
    except TimeoutError:
        raise TransportTimeout from None
    except (OSError, http.client.HTTPException):
        raise TransportFailure from None
    except ValueError:
        # http.client puts the offending header value in its message. Discard it.
        raise TransportRejected from None


def _read_limited(raw: Any, max_bytes: int, expired: threading.Event) -> bytes:
    """Read the body in chunks, never requesting more than the remaining limit.

    ``read1`` returns after one underlying read, so a trickling body is checked
    against the attempt deadline after every chunk rather than blocking until a
    full chunk has arrived.
    """
    reader = getattr(raw, "read1", raw.read)
    chunks: list[bytes] = []
    total = 0
    while True:
        if expired.is_set():
            raise TransportTimeout
        # Ask for one byte past the limit so that an oversized body is detected
        # without reading more than necessary.
        wanted = min(CHUNK_SIZE, max_bytes + 1 - total)
        try:
            chunk = reader(wanted)
        except TimeoutError:
            raise TransportTimeout from None
        except (OSError, http.client.HTTPException):
            raise TransportFailure from None
        if not chunk:
            if expired.is_set():
                raise TransportTimeout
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
