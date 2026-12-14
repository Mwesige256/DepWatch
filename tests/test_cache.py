# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Cache expiry, revalidation, and limits (docs/DATABASE_SCHEMA.md section 3)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from fakes import FakeClock

from depwatch import cache as cache_module
from depwatch.cache import CacheStore
from depwatch.database import Database
from depwatch.models import CacheEntry


@pytest.fixture
def database(tmp_path: Path) -> Database:
    db = Database(f"sqlite:///{tmp_path / 'cache.db'}")
    db.create_schema()
    yield db
    db.dispose()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def _count(database: Database) -> int:
    with database.session() as session:
        return len(session.query(CacheEntry).all())


def test_fresh_entry_is_returned_as_fresh(database: Database, clock: FakeClock) -> None:
    store = CacheStore(database)
    store.put("k", {"a": 1}, etag='W/"1"', ttl=timedelta(minutes=5), now=clock.now)
    hit = store.get("k", clock.now)
    assert hit is not None and hit.fresh and hit.payload == {"a": 1} and hit.etag == 'W/"1"'


def test_expired_entry_is_stale_never_fresh(database: Database, clock: FakeClock) -> None:
    store = CacheStore(database)
    store.put("k", {"a": 1}, etag=None, ttl=timedelta(minutes=5), now=clock.now)
    clock.advance(minutes=5)
    hit = store.get("k", clock.now)
    assert hit is not None and hit.fresh is False


def test_missing_key_is_a_miss(database: Database, clock: FakeClock) -> None:
    assert CacheStore(database).get("absent", clock.now) is None


def test_refresh_extends_expiry_and_keeps_payload(database: Database, clock: FakeClock) -> None:
    store = CacheStore(database)
    store.put("k", {"a": 1}, etag="e", ttl=timedelta(minutes=5), now=clock.now)
    clock.advance(minutes=4)
    store.refresh("k", ttl=timedelta(minutes=5), now=clock.now)
    clock.advance(minutes=4)
    hit = store.get("k", clock.now)
    assert hit is not None and hit.fresh and hit.payload == {"a": 1}


def test_writes_that_expire_are_removed(database: Database, clock: FakeClock) -> None:
    store = CacheStore(database)
    store.put("old", {"a": 1}, etag=None, ttl=timedelta(minutes=1), now=clock.now)
    clock.advance(minutes=2)
    store.put("new", {"b": 2}, etag=None, ttl=timedelta(minutes=1), now=clock.now)
    assert _count(database) == 1


def test_entry_over_the_per_entry_limit_is_not_stored(
    database: Database, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cache_module, "MAX_ENTRY_BYTES", 50)
    store = CacheStore(database)
    stored = store.put(
        "big", {"data": "x" * 200}, etag=None, ttl=timedelta(minutes=5), now=clock.now
    )
    assert stored is False
    assert store.get("big", clock.now) is None


def test_count_limit_removes_the_oldest_entries(
    database: Database, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cache_module, "MAX_ENTRIES", 3)
    store = CacheStore(database)
    for index in range(5):
        store.put(f"k{index}", {"i": index}, etag=None, ttl=timedelta(hours=1), now=clock.now)
        clock.advance(seconds=1)
    assert _count(database) == 3
    assert store.get("k0", clock.now) is None
    assert store.get("k1", clock.now) is None
    assert store.get("k4", clock.now) is not None


def test_byte_limit_removes_the_oldest_entries(
    database: Database, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cache_module, "MAX_TOTAL_BYTES", 400)
    monkeypatch.setattr(cache_module, "MAX_ENTRY_BYTES", 400)
    store = CacheStore(database)
    for index in range(10):
        store.put(f"k{index}", {"pad": "x" * 100}, etag=None, ttl=timedelta(hours=1), now=clock.now)
        clock.advance(seconds=1)
    with database.session() as session:
        total = sum(row.size_bytes for row in session.query(CacheEntry).all())
    assert total <= 400
    assert store.get("k9", clock.now) is not None
    assert store.get("k0", clock.now) is None


def test_corrupt_payload_is_treated_as_a_miss_and_removed(
    database: Database, clock: FakeClock
) -> None:
    store = CacheStore(database)
    with database.session() as session:
        session.add(
            CacheEntry(
                cache_key="broken",
                payload_json="{not json",
                size_bytes=9,
                etag=None,
                fetched_at="2026-12-14T12:00:00Z",
                expires_at="2026-12-14T13:00:00Z",
            )
        )
        session.commit()
    assert store.get("broken", clock.now) is None
    assert _count(database) == 0


def test_non_object_payload_is_treated_as_a_miss(database: Database, clock: FakeClock) -> None:
    store = CacheStore(database)
    with database.session() as session:
        session.add(
            CacheEntry(
                cache_key="list",
                payload_json="[1, 2]",
                size_bytes=6,
                etag=None,
                fetched_at="2026-12-14T12:00:00Z",
                expires_at="2026-12-14T13:00:00Z",
            )
        )
        session.commit()
    assert store.get("list", clock.now) is None
