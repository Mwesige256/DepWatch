# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Test doubles for the outbound transport, the GitHub client, and the clock.

Recorded and synthetic fixtures are loaded from ``tests/fixtures/github``. See that
directory's README for which fixtures are recorded and which are synthetic.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from depwatch.security.outbound import HttpResponse, RequestBudget

FIXTURES = Path(__file__).parent / "fixtures" / "github"
JSON_HEADERS = {"content-type": "application/json; charset=utf-8"}


def load_bytes(relative: str) -> bytes:
    return (FIXTURES / relative).read_bytes()


def load_json(relative: str) -> Any:
    return json.loads(load_bytes(relative))


def json_response(
    status: int, body: Any = None, *, headers: Mapping[str, str] | None = None
) -> HttpResponse:
    raw = b"" if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    merged = {**JSON_HEADERS, **(headers or {})}
    return HttpResponse(status=status, headers=merged, body=raw)


class FakeClock:
    """A controllable UTC clock."""

    def __init__(self, start: datetime | None = None) -> None:
        self.now = start or datetime(2026, 12, 14, 12, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now = self.now + timedelta(**kwargs)


Handler = Callable[[str, Mapping[str, str]], "HttpResponse | BaseException"]


class FakeTransport:
    """Stands in for OutboundClient. Records calls and returns scripted responses."""

    def __init__(self, handler: Handler) -> None:
        self._handler = handler
        self.calls: list[tuple[str, dict[str, str], int]] = []

    def get(
        self,
        path: str,
        *,
        headers: Mapping[str, str],
        max_bytes: int,
        budget: RequestBudget,
    ) -> HttpResponse:
        budget.consume()
        self.calls.append((path, dict(headers), max_bytes))
        outcome = self._handler(path, headers)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    def paths(self) -> list[str]:
        return [path for path, _headers, _limit in self.calls]


def route(path: str, routes: Iterable[tuple[str, Any]]) -> Any:
    """Return the first route whose prefix matches ``path``, case-insensitively."""
    lowered = path.lower()
    for prefix, value in routes:
        if lowered.startswith(prefix.lower()):
            return value
    raise AssertionError(f"unexpected upstream request: {path}")
