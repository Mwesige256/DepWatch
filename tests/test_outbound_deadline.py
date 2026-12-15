# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Per-attempt total time cap (N-1), tested against real local sockets.

Each test runs a loopback server that misbehaves in one specific way. The
client's attempt cap is small so the tests stay fast. Elapsed time is measured
on the monotonic clock. Backoff sleeps are no-ops so only attempt time counts.
"""

from __future__ import annotations

import http.client
import socket
import ssl
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from depwatch.security.outbound import (
    ATTEMPT_SECONDS,
    MAX_ATTEMPTS,
    OutboundClient,
    RequestBudget,
    TransportTimeout,
    _WatchedHTTPSConnection,
)

ATTEMPT = 0.4
# Generous ceiling: MAX_ATTEMPTS attempts plus scheduling noise, but far below
# what an unbounded trickle would take (the server below runs for up to 8 s).
CEILING = MAX_ATTEMPTS * ATTEMPT + 1.0
HANDLER_SAFETY_SECONDS = 8.0

Handler = Callable[[socket.socket], None]


def _read_request(conn: socket.socket) -> None:
    conn.settimeout(2.0)
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(1024)
        if not chunk:
            return
        data += chunk


@contextmanager
def _server(handler: Handler) -> Iterator[int]:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(16)
    port = listener.getsockname()[1]
    stop = threading.Event()

    def serve() -> None:
        listener.settimeout(0.1)
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except (TimeoutError, OSError):
                continue
            threading.Thread(target=_run, args=(conn,), daemon=True).start()

    def _run(conn: socket.socket) -> None:
        try:
            _read_request(conn)
            handler(conn)
        except OSError:
            pass  # the client gave up first, which is expected in these tests
        finally:
            conn.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        stop.set()
        thread.join(timeout=2)
        listener.close()


def _trickle(conn: socket.socket, payload: bytes, interval: float = 0.02) -> None:
    """Send ``payload`` one byte at a time until the client disconnects."""
    end = time.monotonic() + HANDLER_SAFETY_SECONDS
    for index in range(len(payload)):
        conn.sendall(payload[index : index + 1])
        time.sleep(interval)
    while time.monotonic() < end:
        conn.sendall(b"x")
        time.sleep(interval)


def _plain_client(port: int, *, read_timeout: float = 30.0) -> OutboundClient:
    """Plain HTTP to loopback, so only the attempt cap can end these requests."""

    def factory(host: str, timeout: float) -> http.client.HTTPConnection:
        return http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)

    return OutboundClient(
        connection_factory=factory,
        read_timeout=read_timeout,
        attempt_seconds=ATTEMPT,
        sleep=lambda _: None,
        random_source=lambda: 0.0,
    )


def _get(client: OutboundClient, budget: RequestBudget | None = None) -> None:
    client.get(
        "/repos/o/r",
        headers={"Accept": "application/json"},
        max_bytes=1024 * 1024,
        budget=budget or RequestBudget(),
    )


def _timed_timeout(client: OutboundClient) -> tuple[float, RequestBudget]:
    budget = RequestBudget()
    started = time.monotonic()
    with pytest.raises(TransportTimeout):
        _get(client, budget)
    return time.monotonic() - started, budget


def _live_timers() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if isinstance(t, threading.Timer) and t.is_alive()]


def test_attempt_cap_is_the_documented_total() -> None:
    assert ATTEMPT_SECONDS == 13.0


def test_attempt_cap_cannot_be_raised_above_the_documented_total() -> None:
    with pytest.raises(ValueError):
        OutboundClient(attempt_seconds=ATTEMPT_SECONDS + 0.1)
    with pytest.raises(ValueError):
        OutboundClient(attempt_seconds=0)


def test_trickling_body_cannot_exceed_the_attempt_cap() -> None:
    body = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n"
    with _server(lambda conn: _trickle(conn, body)) as port:
        elapsed, budget = _timed_timeout(_plain_client(port))
    assert elapsed < CEILING
    assert budget.used == MAX_ATTEMPTS  # each attempt is retried, then reported


def test_trickling_headers_cannot_exceed_the_attempt_cap() -> None:
    # Header lines never end, so each byte arrives inside the per-read timeout.
    headers = b"HTTP/1.1 200 OK\r\nX-Slow: " + b"a" * 4096
    with _server(lambda conn: _trickle(conn, headers)) as port:
        elapsed, _ = _timed_timeout(_plain_client(port))
    assert elapsed < CEILING


def test_stalled_response_is_cut_off_by_the_cap_not_the_read_timeout() -> None:
    def stall(conn: socket.socket) -> None:
        time.sleep(HANDLER_SAFETY_SECONDS)

    with _server(stall) as port:
        # Per-operation read timeout is far longer than the cap. Only the cap can fire.
        elapsed, _ = _timed_timeout(_plain_client(port, read_timeout=30.0))
    assert elapsed < CEILING


def test_timeout_during_streaming_after_partial_body() -> None:
    def partial(conn: socket.socket) -> None:
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{partial")
        time.sleep(HANDLER_SAFETY_SECONDS)

    with _server(partial) as port:
        elapsed, _ = _timed_timeout(_plain_client(port))
    assert elapsed < CEILING


def test_fast_response_is_unaffected_and_its_watchdog_is_cleaned_up() -> None:
    def ok(conn: socket.socket) -> None:
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")

    with _server(ok) as port:
        client = _plain_client(port)
        started = time.monotonic()
        response = client.get(
            "/repos/o/r",
            headers={},
            max_bytes=1024,
            budget=RequestBudget(),
        )
        assert response.status == 200 and response.body == b"{}"
        assert time.monotonic() - started < ATTEMPT
    time.sleep(0.05)
    assert _live_timers() == []


def test_interrupted_attempts_close_the_connection_and_leave_no_timer() -> None:
    closed: list[int] = []

    class Counting(http.client.HTTPConnection):
        def close(self) -> None:
            closed.append(1)
            super().close()

    def factory(host: str, timeout: float) -> Counting:
        return Counting("127.0.0.1", port, timeout=timeout)

    def stall(conn: socket.socket) -> None:
        time.sleep(HANDLER_SAFETY_SECONDS)

    with _server(stall) as port:
        client = OutboundClient(
            connection_factory=factory,
            attempt_seconds=ATTEMPT,
            sleep=lambda _: None,
            random_source=lambda: 0.0,
        )
        with pytest.raises(TransportTimeout):
            _get(client)
    assert len(closed) >= MAX_ATTEMPTS  # each attempt closed its connection
    time.sleep(0.05)
    assert _live_timers() == []


def test_stalled_tls_handshake_is_cut_off_by_the_cap() -> None:
    """A server that accepts TCP and never answers the TLS ClientHello."""

    def stall(conn: socket.socket) -> None:
        time.sleep(HANDLER_SAFETY_SECONDS)

    with _server(stall) as port:

        def factory(host: str, timeout: float) -> _WatchedHTTPSConnection:
            connection = _WatchedHTTPSConnection(
                "127.0.0.1", timeout=timeout, context=ssl.create_default_context()
            )
            connection.port = port
            return connection

        client = OutboundClient(
            connection_factory=factory,
            connect_timeout=30.0,  # the per-operation connect timeout is not the limit here
            attempt_seconds=ATTEMPT,
            sleep=lambda _: None,
            random_source=lambda: 0.0,
        )
        elapsed, _ = _timed_timeout(client)
    assert elapsed < CEILING


def test_retry_and_backoff_remain_bounded_by_the_attempt_count() -> None:
    def stall(conn: socket.socket) -> None:
        time.sleep(HANDLER_SAFETY_SECONDS)

    sleeps: list[float] = []
    with _server(stall) as port:
        client = _plain_client(port)
        client._sleep = sleeps.append  # type: ignore[attr-defined]
        budget = RequestBudget()
        with pytest.raises(TransportTimeout):
            _get(client, budget)
    assert budget.used == MAX_ATTEMPTS
    assert len(sleeps) == MAX_ATTEMPTS - 1
    assert all(0 <= value <= 1.0 for value in sleeps)


def test_attempt_cap_applies_to_the_default_constructor() -> None:
    client: Any = OutboundClient()
    assert client._attempt_seconds == ATTEMPT_SECONDS
