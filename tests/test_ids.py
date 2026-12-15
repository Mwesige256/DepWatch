# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Opaque analysis identifiers in UUIDv7 form."""

from __future__ import annotations

import uuid

from depwatch.ids import is_analysis_id, new_analysis_id


def test_identifiers_are_uuidv7_canonical_lowercase() -> None:
    for _ in range(50):
        value = new_analysis_id()
        parsed = uuid.UUID(value)
        assert parsed.version == 7
        assert parsed.variant == uuid.RFC_4122
        assert value == value.lower()
        assert is_analysis_id(value)


def test_timestamp_prefix_orders_identifiers() -> None:
    earlier = new_analysis_id(now_ms=1_000_000)
    later = new_analysis_id(now_ms=1_000_001)
    assert earlier < later


def test_identifiers_are_unique_within_a_millisecond() -> None:
    values = {new_analysis_id(now_ms=5_000) for _ in range(500)}
    assert len(values) == 500


def test_validator_rejects_other_shapes() -> None:
    valid = new_analysis_id()
    assert not is_analysis_id(valid.upper())
    assert not is_analysis_id("an_" + valid)
    assert not is_analysis_id(str(uuid.uuid4()))  # version 4
    assert not is_analysis_id("not-a-uuid")
    assert not is_analysis_id("")
