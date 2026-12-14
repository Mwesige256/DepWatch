# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""The ``cache_entries`` table: normalized upstream responses with expiry."""

from __future__ import annotations

from sqlalchemy import Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from depwatch.models.base import Base


class CacheEntry(Base):
    __tablename__ = "cache_entries"
    __table_args__ = (Index("ix_cache_entries_expires_at", "expires_at"),)

    cache_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    # UTF-8 byte length of payload_json, stored so that byte limits can be enforced
    # without measuring every row.
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    etag: Mapped[str | None] = mapped_column(String(255), nullable=True)
    fetched_at: Mapped[str] = mapped_column(String(20), nullable=False)
    expires_at: Mapped[str] = mapped_column(String(20), nullable=False)
