# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Health endpoint behaviour against a real SQLite database."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from flask import Flask
from flask.testing import FlaskClient
from sqlalchemy.exc import OperationalError

from depwatch import __version__
from depwatch.database import DATABASE_EXTENSION


def test_health_reports_ok_when_database_is_reachable(client: FlaskClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.is_json
    assert response.get_json() == {
        "status": "ok",
        "version": __version__,
        "checks": {"database": "ok"},
    }


def test_health_creates_the_database_file(client: FlaskClient, db_path: Path) -> None:
    assert client.get("/api/v1/health").status_code == 200
    assert db_path.exists()


def test_health_returns_503_when_database_is_unreachable(
    app: Flask, client: FlaskClient, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    database = app.extensions[DATABASE_EXTENSION]

    def failing_ping() -> None:
        raise OperationalError("SELECT 1", {}, Exception("unable to open database file"))

    monkeypatch.setattr(database, "ping", failing_ping)

    with caplog.at_level(logging.ERROR, logger="depwatch"):
        response = client.get("/api/v1/health")

    assert response.status_code == 503
    body = response.get_json()
    assert body == {
        "status": "degraded",
        "version": __version__,
        "checks": {"database": "unavailable"},
    }
    # The driver error detail goes to the log, not to the client.
    assert "unable to open database file" not in response.get_data(as_text=True)
    assert any("database ping failed" in record.getMessage() for record in caplog.records)


def test_unknown_query_parameters_are_ignored_and_not_echoed(client: FlaskClient) -> None:
    response = client.get("/api/v1/health?verbose=1")
    assert response.status_code == 200
    assert "verbose" not in response.get_data(as_text=True)
