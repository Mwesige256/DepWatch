# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Shared pytest fixtures. Every test gets its own SQLite file under pytest's tmp_path."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from flask import Flask
from flask.testing import FlaskClient

from depwatch.app import create_app
from depwatch.config import Config
from depwatch.database import DATABASE_EXTENSION


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "depwatch-test.db"


@pytest.fixture
def config(db_path: Path) -> Config:
    return Config(
        env="testing",
        database_url=f"sqlite:///{db_path}",
        log_level="WARNING",
    )


@pytest.fixture
def app(config: Config) -> Iterator[Flask]:
    application = create_app(config)
    application.config["TESTING"] = True
    yield application
    application.extensions[DATABASE_EXTENSION].dispose()


@pytest.fixture
def client(app: Flask) -> FlaskClient:
    return app.test_client()
