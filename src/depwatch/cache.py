# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Response cache for upstream calls, backed by the ``cache_entries`` table.

Limits, enforced on every write:

- at most :data:`MAX_ENTRIES` rows, and at most :data:`MAX_TOTAL_BYTES` of payload;
- a single payload above :data:`MAX_ENTRY_BYTES` is not stored at all;
- expired rows are removed first, then the oldest rows by ``fetched_at``.

The byte limits are provisional. They are recorded in docs/THREAT_MODEL.md (R-5).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select

from depwatch.clock import format_timestamp
from depwatch.database import Database
from depwatch.models import CacheEntry

MAX_ENTRIES = 1000
MAX_TOTAL_BYTES = 128 * 1024 * 1024  # provisional
MAX_ENTRY_BYTES = 8 * 1024 * 1024  # provisional


@dataclass(frozen=True)
class CacheHit:
    payload: dict[str, Any]
    etag: str | None
    fresh: bool


class CacheStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    def get(self, key: str, now: datetime) -> CacheHit | None:
        """Return the entry for ``key``, marked fresh or stale. Never marks expired data fresh."""
        with self._database.session() as session:
            row = session.get(CacheEntry, key)
            if row is None:
                return None
            try:
                payload = json.loads(row.payload_json)
            except ValueError:
                # A corrupt row is treated as a miss, never as data.
                session.delete(row)
                session.commit()
                return None
            if not isinstance(payload, dict):
                session.delete(row)
                session.commit()
                return None
            fresh = row.expires_at > format_timestamp(now)
            return CacheHit(payload=payload, etag=row.etag, fresh=fresh)

    def put(
        self,
        key: str,
        payload: dict[str, Any],
        *,
        etag: str | None,
        ttl: timedelta,
        now: datetime,
    ) -> bool:
        """Store ``payload``. Returns False when the payload is over the per-entry limit."""
        data = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        size = len(data.encode("utf-8"))
        if size > MAX_ENTRY_BYTES:
            return False
        stamp = format_timestamp(now)
        expires = format_timestamp(now + ttl)
        with self._database.session() as session:
            row = session.get(CacheEntry, key)
            if row is None:
                row = CacheEntry(cache_key=key)
                session.add(row)
            row.payload_json = data
            row.size_bytes = size
            row.etag = etag
            row.fetched_at = stamp
            row.expires_at = expires
            session.flush()
            _prune(session, now)
            session.commit()
        return True

    def refresh(self, key: str, *, ttl: timedelta, now: datetime) -> None:
        """Extend an entry after a 304 Not Modified response, keeping its payload."""
        with self._database.session() as session:
            row = session.get(CacheEntry, key)
            if row is None:
                return
            row.fetched_at = format_timestamp(now)
            row.expires_at = format_timestamp(now + ttl)
            session.commit()


def _prune(session: Any, now: datetime) -> None:
    session.execute(delete(CacheEntry).where(CacheEntry.expires_at <= format_timestamp(now)))
    rows = session.execute(
        select(CacheEntry.cache_key, CacheEntry.size_bytes, CacheEntry.fetched_at).order_by(
            CacheEntry.fetched_at, CacheEntry.cache_key
        )
    ).all()
    count = len(rows)
    total = sum(size for _key, size, _fetched in rows)
    for key, size, _fetched in rows:
        if count <= MAX_ENTRIES and total <= MAX_TOTAL_BYTES:
            break
        session.execute(delete(CacheEntry).where(CacheEntry.cache_key == key))
        count -= 1
        total -= size
