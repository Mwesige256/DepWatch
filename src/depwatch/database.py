# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""SQLite connection management.

:class:`Database` owns one SQLAlchemy engine and session factory per
application instance. SQLite foreign-key enforcement is switched on for every
connection, because SQLite leaves it off by default.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from depwatch.config import ConfigError
from depwatch.models import Base

# Key under which the Database instance is stored in ``app.extensions``.
DATABASE_EXTENSION = "depwatch.database"


class Database:
    """Engine and session factory for a single SQLite database."""

    def __init__(self, url: str) -> None:
        parsed = make_url(url)
        if parsed.get_backend_name() != "sqlite":
            raise ConfigError("Only sqlite databases are supported in this release")

        self._in_memory = parsed.database in (None, "", ":memory:")
        if not self._in_memory:
            Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)

        # A single shared connection is required for in-memory databases,
        # otherwise each pooled connection would see its own empty database.
        options: dict[str, Any] = {"connect_args": {"check_same_thread": False}}
        if self._in_memory:
            options["poolclass"] = StaticPool
        self._engine = create_engine(url, **options)

        event.listen(self._engine, "connect", _set_sqlite_pragmas)
        if not self._in_memory:
            event.listen(self._engine, "connect", _enable_wal)

        self._session_factory = sessionmaker(bind=self._engine, expire_on_commit=False)

    @property
    def engine(self) -> Engine:
        return self._engine

    def session(self) -> Session:
        """Return a new session. The caller is responsible for closing it."""
        return self._session_factory()

    def ping(self) -> None:
        """Run a trivial query. Raises SQLAlchemy errors if the database is unusable."""
        with self._engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    def create_schema(self) -> None:
        """Create missing tables. Before M6 the application owns the schema (DATABASE_SCHEMA.md)."""
        Base.metadata.create_all(self._engine)

    def dispose(self) -> None:
        """Close pooled connections."""
        self._engine.dispose()


def _set_sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.execute("PRAGMA busy_timeout = 5000")
    finally:
        cursor.close()


def _enable_wal(dbapi_connection: Any, _record: Any) -> None:
    # WAL lets readers proceed while a writer commits; it applies to file databases only.
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode = WAL")
    finally:
        cursor.close()
