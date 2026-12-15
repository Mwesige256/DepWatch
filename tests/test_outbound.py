# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""The outbound guard: fixed host, timeouts, retries, streamed size limits, and budget."""

from __future__ import annotations

import ssl
from dataclasses import dataclass, field
from typing import Any

import pytest

from depwatch.errors import ApiError
from depwatch.security.outbound import (
    CONNECT_TIMEOUT_SECONDS,
    GITHUB_API_HOST,
    MAX_ATTEMPTS,
    READ_TIMEOUT_SECONDS,
    OutboundClient,
    RequestBudget,
    ResponseTooLarge,
    TransportFailure,
    TransportTimeout,
    TransportTLSFailure,
)

MIB = 1024 * 1024


class FakeSock:
    def __init__(self) -> None:
        self.timeouts: list[float] = []

    def settimeout(self, value: float) -> None:
        self.timeouts.append(value)


class FakeRaw:
    """A response whose body is served in chunks, recording how much was requested."""

    def __init__(
        self,
        status: int,
        *,
        headers: list[tuple[str, str]] | None = None,
        chunks: list[bytes] | None = None,
    ) -> None:
        self.status = status
        self._headers = headers or []
        self._pending = b"".join(chunks or [])
        self.requested: list[int] = []
        self.returned = 0

    def getheader(self, name: str, default: Any = None) -> Any:
        for key, value in self._headers:
            if key.lower() == name.lower():
                return value
        return default

    def getheaders(self) -> list[tuple[str, str]]:
        return list(self._headers)

    def read(self, amount: int) -> bytes:
        self.requested.append(amount)
        chunk, self._pending = self._pending[:amount], self._pending[amount:]
        self.returned += len(chunk)
        return chunk


@dataclass
class Step:
    connect_error: BaseException | None = None
    request_error: BaseException | None = None
    response: FakeRaw | BaseException | None = None


@dataclass
class FakeNetwork:
    steps: list[Step]
    hosts: list[str] = field(default_factory=list)
    timeouts: list[float] = field(default_factory=list)
    headers_sent: list[dict[str, str]] = field(default_factory=list)
    socks: list[FakeSock] = field(default_factory=list)
    closed: int = 0

    def factory(self, host: str, timeout: float) -> Any:
        self.hosts.append(host)
        self.timeouts.append(timeout)
        step = self.steps.pop(0)
        network = self

        class Connection:
            def __init__(self) -> None:
                self.sock = FakeSock()
                network.socks.append(self.sock)

            def connect(self) -> None:
                if step.connect_error is not None:
                    raise step.connect_error

            def request(self, method: str, path: str, headers: dict[str, str]) -> None:
                assert method == "GET"
                network.headers_sent.append(headers)
                if step.request_error is not None:
                    raise step.request_error

            def getresponse(self) -> Any:
                if isinstance(step.response, BaseException):
                    raise step.response
                assert step.response is not None
                return step.response

            def close(self) -> None:
                network.closed += 1

        return Connection()


def _client(network: FakeNetwork, *, sleeps: list[float] | None = None) -> OutboundClient:
    return OutboundClient(
        connection_factory=network.factory,
        sleep=(sleeps if sleeps is not None else []).append,
        random_source=lambda: 1.0,
    )


def _get(client: OutboundClient, *, max_bytes: int = MIB, budget: RequestBudget | None = None):
    return client.get(
        "/repos/o/r",
        headers={"Accept": "application/json"},
        max_bytes=max_bytes,
        budget=budget or RequestBudget(),
    )


def test_fixed_host_and_timeouts_are_applied() -> None:
    network = FakeNetwork([Step(response=FakeRaw(200, chunks=[b"{}"]))])
    response = _get(_client(network))
    assert response.status == 200 and response.body == b"{}"
    assert network.hosts == [GITHUB_API_HOST]
    assert network.timeouts == [CONNECT_TIMEOUT_SECONDS]
    # The read timeout is applied after connecting, so reads get their own limit.
    assert network.socks[0].timeouts == [READ_TIMEOUT_SECONDS]
    assert network.closed == 1


def test_only_kept_headers_are_returned() -> None:
    raw = FakeRaw(
        200,
        headers=[("ETag", 'W/"abc"'), ("Set-Cookie", "session=secret"), ("X-Debug", "1")],
        chunks=[b"{}"],
    )
    response = _get(_client(FakeNetwork([Step(response=raw)])))
    assert response.headers == {"etag": 'W/"abc"'}


def test_transient_timeouts_are_retried_with_backoff() -> None:
    network = FakeNetwork(
        [
            Step(connect_error=TimeoutError()),
            Step(connect_error=TimeoutError()),
            Step(response=FakeRaw(200, chunks=[b"ok"])),
        ]
    )
    sleeps: list[float] = []
    budget = RequestBudget()
    response = _get(_client(network, sleeps=sleeps), budget=budget)
    assert response.status == 200
    assert budget.used == 3
    # Full jitter with random_source=1.0: the exponential bound itself (0.5 s, then 1.0 s).
    assert sleeps == [0.5, 1.0]


def test_timeouts_stop_after_three_attempts() -> None:
    network = FakeNetwork([Step(connect_error=TimeoutError())] * MAX_ATTEMPTS)
    with pytest.raises(TransportTimeout):
        _get(_client(network))
    assert len(network.hosts) == MAX_ATTEMPTS


def test_read_timeout_is_retried_as_transient() -> None:
    network = FakeNetwork(
        [Step(response=TimeoutError()), Step(response=FakeRaw(200, chunks=[b"ok"]))]
    )
    assert _get(_client(network)).status == 200


def test_connection_failures_are_retried_and_then_reported() -> None:
    network = FakeNetwork([Step(connect_error=ConnectionResetError())] * MAX_ATTEMPTS)
    with pytest.raises(TransportFailure):
        _get(_client(network))
    assert len(network.hosts) == MAX_ATTEMPTS


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_transient_statuses_are_retried(status: int) -> None:
    network = FakeNetwork(
        [
            Step(response=FakeRaw(status)),
            Step(response=FakeRaw(status)),
            Step(response=FakeRaw(200, chunks=[b"ok"])),
        ]
    )
    assert _get(_client(network)).status == 200


def test_final_transient_status_is_returned_for_classification() -> None:
    network = FakeNetwork([Step(response=FakeRaw(503))] * MAX_ATTEMPTS)
    response = _get(_client(network))
    assert response.status == 503
    assert len(network.hosts) == MAX_ATTEMPTS


def test_non_transient_statuses_are_not_retried() -> None:
    for status in (301, 401, 403, 404, 409, 429):
        network = FakeNetwork([Step(response=FakeRaw(status))])
        assert _get(_client(network)).status == status
        assert len(network.hosts) == 1


def test_redirects_are_returned_not_followed() -> None:
    network = FakeNetwork(
        [Step(response=FakeRaw(301, headers=[("Location", "https://evil.example/")]))]
    )
    response = _get(_client(network))
    assert response.status == 301
    assert response.headers == {"location": "https://evil.example/"}
    assert len(network.hosts) == 1


def test_tls_failures_are_not_retried() -> None:
    network = FakeNetwork([Step(connect_error=ssl.SSLError("certificate verify failed"))])
    with pytest.raises(TransportTLSFailure):
        _get(_client(network))
    assert len(network.hosts) == 1


def test_streaming_stops_at_the_limit_and_does_not_read_the_rest() -> None:
    chunks = [b"x" * MIB for _ in range(10)]
    raw = FakeRaw(200, chunks=chunks)
    network = FakeNetwork([Step(response=raw)])
    with pytest.raises(ResponseTooLarge):
        _get(_client(network), max_bytes=int(2.5 * MIB))
    # Reading never requests more than the remaining limit plus one byte.
    assert max(raw.requested) <= 64 * 1024
    assert raw.returned <= int(2.5 * MIB) + 1
    assert raw.returned < 10 * MIB


def test_declared_length_over_limit_is_rejected_before_reading() -> None:
    raw = FakeRaw(200, headers=[("Content-Length", str(5 * MIB))], chunks=[b"x"])
    with pytest.raises(ResponseTooLarge):
        _get(_client(FakeNetwork([Step(response=raw)])), max_bytes=MIB)
    assert raw.requested == []


def test_body_exactly_at_the_limit_is_accepted() -> None:
    raw = FakeRaw(200, chunks=[b"x" * 1000])
    response = _get(_client(FakeNetwork([Step(response=raw)])), max_bytes=1000)
    assert len(response.body) == 1000


def test_request_budget_is_enforced_across_retries() -> None:
    network = FakeNetwork([Step(connect_error=TimeoutError())] * 3)
    with pytest.raises(ApiError) as caught:
        _get(_client(network), budget=RequestBudget(limit=2))
    assert caught.value.code == "github_request_budget_exceeded"
    assert caught.value.status == 503
    assert len(network.hosts) == 2


@pytest.mark.parametrize(
    "path",
    [
        "https://evil.example/repos/o/r",
        "//evil.example/repos/o/r",
        "repos/o/r",
        "/repos/o@evil.example/r",
        "/repos/o/r#frag",
        "/repos/o\\r",
        "/repos/o/../r",
        "/repos/o/./r",
        "/repos/o/r with space",
        "/repos/o/r\n",
    ],
)
def test_paths_that_could_change_the_destination_are_refused(path: str) -> None:
    network = FakeNetwork([])
    with pytest.raises(ValueError):
        OutboundClient(connection_factory=network.factory).get(
            path, headers={}, max_bytes=MIB, budget=RequestBudget()
        )
    assert network.hosts == []


def test_query_strings_are_allowed_for_known_endpoints() -> None:
    network = FakeNetwork([Step(response=FakeRaw(200, chunks=[b"{}"]))])
    client = _client(network)
    client.get(
        "/repos/o/r/git/trees/abc?recursive=1", headers={}, max_bytes=MIB, budget=RequestBudget()
    )
    assert network.hosts == [GITHUB_API_HOST]


def test_connect_timeout_is_separate_from_read_timeout() -> None:
    assert CONNECT_TIMEOUT_SECONDS == 3.0
    assert READ_TIMEOUT_SECONDS == 10.0
