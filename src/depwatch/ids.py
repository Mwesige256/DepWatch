# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Opaque analysis identifiers in UUIDv7 form (RFC 9562).

Layout: 48-bit Unix millisecond timestamp, 4-bit version (7), 12 random bits,
2-bit variant (0b10), and 62 random bits.
"""

from __future__ import annotations

import re
import secrets
import time
import uuid

_CANONICAL_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
_TIMESTAMP_MASK = (1 << 48) - 1


def new_analysis_id(now_ms: int | None = None) -> str:
    """Return a new canonical lowercase UUIDv7 string."""
    millis = (time.time_ns() // 1_000_000) if now_ms is None else now_ms
    random_bits = int.from_bytes(secrets.token_bytes(10), "big")
    rand_a = (random_bits >> 68) & 0xFFF
    rand_b = random_bits & ((1 << 62) - 1)
    value = (
        ((millis & _TIMESTAMP_MASK) << 80) | (0x7 << 76) | (rand_a << 64) | (0b10 << 62) | rand_b
    )
    return str(uuid.UUID(int=value))


def is_analysis_id(candidate: str) -> bool:
    """Return True only for canonical lowercase UUIDv7 strings."""
    return bool(_CANONICAL_UUID_RE.fullmatch(candidate))
