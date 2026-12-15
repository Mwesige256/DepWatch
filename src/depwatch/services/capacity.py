# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Admission control for analysis requests (docs/API.md section 3.1, N-4).

A process-wide limit on analysis requests that may run at the same time. The
check is non-blocking: a request that finds no free slot is refused at once with
``503 analysis_capacity`` and a ``Retry-After`` header, before any database write
or GitHub request. Nothing about a refused request is stored.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from depwatch.errors import ApiError

CAPACITY_EXTENSION = "depwatch.capacity"
DEFAULT_MAX_CONCURRENT_ANALYSES = 4
MAX_CONCURRENT_ANALYSES_LIMIT = 64
RETRY_AFTER_SECONDS = 1


class AnalysisCapacity:
    """Non-blocking slot pool. Each admitted request holds one slot until it finishes."""

    def __init__(self, limit: int) -> None:
        if not 1 <= limit <= MAX_CONCURRENT_ANALYSES_LIMIT:
            raise ValueError("limit is outside the supported range")
        self.limit = limit
        self._slots = threading.BoundedSemaphore(limit)

    @contextmanager
    def admit(self) -> Iterator[None]:
        if not self._slots.acquire(blocking=False):
            raise ApiError(
                503,
                "analysis_capacity",
                "Too many analyses are in progress. Try again shortly.",
                retry_after=RETRY_AFTER_SECONDS,
            )
        try:
            yield
        finally:
            self._slots.release()
