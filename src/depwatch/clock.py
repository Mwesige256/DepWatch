# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Injectable clock and the UTC timestamp format used in storage and responses."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

Clock = Callable[[], datetime]
TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def utc_now() -> datetime:
    return datetime.now(UTC)


def format_timestamp(moment: datetime) -> str:
    """Format a timezone-aware datetime as ISO 8601 UTC, e.g. ``2026-12-14T04:21:38Z``.

    Fixed-width output means that string comparison matches time order.
    """
    if moment.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return moment.astimezone(UTC).strftime(TIMESTAMP_FORMAT)


def add_seconds(moment: datetime, seconds: int) -> datetime:
    return moment + timedelta(seconds=seconds)
