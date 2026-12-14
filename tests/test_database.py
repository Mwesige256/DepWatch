# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""SQLite integration: connection settings, file creation, and connectivity."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from depwatch.config import ConfigError
from depwatch.database import Database


def test_foreign_keys_are_enforced_on_every_connection(tmp_path: Path) -> None:
    database = Database(f"sqlite:///{tmp_path / 'fk.db'}")
    try:
        for _ in range(2):  # Check on more than one checkout from the pool.
            with database.engine.connect() as conn:
                assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
    finally:
        database.dispose()


def test_file_database_uses_wal_journal_mode(tmp_path: Path) -> None:
    database = Database(f"sqlite:///{tmp_path / 'wal.db'}")
    try:
        with database.engine.connect() as conn:
            assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
    finally:
        database.dispose()


def test_missing_parent_directory_is_created(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "dir" / "depwatch.db"
    database = Database(f"sqlite:///{target}")
    try:
        database.ping()
        assert target.exists()
    finally:
        database.dispose()


def test_in_memory_database_is_usable_across_sessions() -> None:
    database = Database("sqlite:///:memory:")
    try:
        database.ping()
        with database.session() as first:
            first.execute(text("CREATE TABLE probe (id INTEGER PRIMARY KEY)"))
            first.execute(text("INSERT INTO probe (id) VALUES (1)"))
            first.commit()
        with database.session() as second:
            assert second.execute(text("SELECT COUNT(*) FROM probe")).scalar() == 1
    finally:
        database.dispose()


def test_session_factory_returns_working_session(tmp_path: Path) -> None:
    database = Database(f"sqlite:///{tmp_path / 'session.db'}")
    try:
        with database.session() as session:
            assert session.execute(text("SELECT 1")).scalar() == 1
    finally:
        database.dispose()


def test_non_sqlite_url_is_rejected_by_database_class() -> None:
    with pytest.raises(ConfigError):
        Database("postgresql://localhost/depwatch")
