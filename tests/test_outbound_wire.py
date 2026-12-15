# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Wire-level checks on the outbound request, using a real loopback socket and
``http.client``. These catch a header sent as a body or a header that is not sent at all,
which the fake connections in other tests cannot see."""

from __future__ import annotations

import http.client
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from depwatch.security import outbound
from depwatch.security.outbound import (
    OutboundClient,
    RequestBudget,
    TransportRejected,
)

TOKEN = "ghp_WIRE_TEST_TOKEN_0123456789"
OK_RESPONSE = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nContent-Type: application/json\r\n\r\n{}"


@contextmanager
def _one_shot_server(reply: bytes) -> Iterator[tuple[int, list[bytes]]]:
    """Accept one connection, record the raw request bytes, send ``reply``."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    captured: list[bytes] = []

    def serve() -> None:
        conn, _ = listener.accept()
        with conn:
            conn.settimeout(5)
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            captured.append(data)
            if reply:
                conn.sendall(reply)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield listener.getsockname()[1], captured
    finally:
        thread.join(timeout=5)
        listener.close()


def _client(port: int) -> OutboundClient:
    def factory(host: str, timeout: float) -> http.client.HTTPConnection:
        return http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)

    return OutboundClient(connection_factory=factory, sleep=lambda _: None)


def test_headers_reach_the_wire_as_headers_and_no_body_is_sent() -> None:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "DepWatch",
        "Authorization": f"Bearer {TOKEN}",
    }
    with _one_shot_server(OK_RESPONSE) as (port, captured):
        response = _client(port).get(
            "/repos/o/r", headers=headers, max_bytes=1024, budget=RequestBudget()
        )
    assert response.status == 200 and response.body == b"{}"
    raw = captured[0]
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    assert lines[0] == "GET /repos/o/r HTTP/1.1"
    assert f"Authorization: Bearer {TOKEN}" in lines
    assert "Accept: application/vnd.github+json" in lines
    assert "User-Agent: DepWatch" in lines
    assert not any(line.lower().startswith("content-length") for line in lines)
    assert body == b""


def test_header_value_with_a_line_break_is_rejected_without_echoing_it() -> None:
    budget = RequestBudget()
    with _one_shot_server(b"") as (port, _):
        with pytest.raises(TransportRejected) as caught:
            _client(port).get(
                "/repos/o/r",
                headers={"Authorization": f"Bearer {TOKEN}\r\nX-Injected: 1"},
                max_bytes=1024,
                budget=budget,
            )
    assert TOKEN not in str(caught.value)
    assert TOKEN not in repr(caught.value)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__
    assert budget.used == 1  # rejected once, not retried


def test_guard_does_not_shut_down_anything_after_the_attempt_is_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[object] = []
    monkeypatch.setattr(outbound, "_shutdown", lambda sock: calls.append(sock))

    class Connection:
        sock = object()

    guard = outbound._AttemptGuard()
    guard.close()
    guard.expire(Connection())
    assert calls == []
    assert guard.expired.is_set() is False

    open_guard = outbound._AttemptGuard()
    connection = Connection()
    open_guard.expire(connection)
    assert calls == [connection.sock]
    assert open_guard.expired.is_set()
