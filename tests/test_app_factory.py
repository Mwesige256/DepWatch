# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Application factory wiring, error responses, and security headers."""

from __future__ import annotations

from pathlib import Path

from flask import Flask
from flask.testing import FlaskClient

from depwatch import __version__
from depwatch.app import CONFIG_EXTENSION, create_app
from depwatch.config import Config
from depwatch.database import DATABASE_EXTENSION


def test_factory_returns_flask_app_with_config_and_database(
    app: Flask, config: Config, db_path: Path
) -> None:
    assert isinstance(app, Flask)
    assert app.extensions[CONFIG_EXTENSION] is config
    assert app.extensions[DATABASE_EXTENSION].engine.url.database == str(db_path)
    assert app.config["MAX_CONTENT_LENGTH"] == config.max_content_length


def test_factory_instances_are_independent(config: Config) -> None:
    first = create_app(config)
    second = create_app(config)
    assert first is not second
    assert first.extensions[DATABASE_EXTENSION] is not second.extensions[DATABASE_EXTENSION]
    first.extensions[DATABASE_EXTENSION].dispose()
    second.extensions[DATABASE_EXTENSION].dispose()


def test_unknown_route_returns_json_404(client: FlaskClient) -> None:
    response = client.get("/does-not-exist")
    assert response.status_code == 404
    assert response.is_json
    body = response.get_json()
    assert body["error"]["code"] == "not_found"
    assert isinstance(body["error"]["message"], str)


def test_wrong_method_returns_json_405(client: FlaskClient) -> None:
    response = client.post("/api/v1/health")
    assert response.status_code == 405
    assert response.get_json()["error"]["code"] == "method_not_allowed"


def test_unexpected_exception_returns_generic_500(app: Flask) -> None:
    @app.get("/boom")
    def boom() -> str:
        raise RuntimeError("internal detail that must not leak")

    response = app.test_client().get("/boom")
    assert response.status_code == 500
    body = response.get_json()
    assert body == {
        "error": {
            "code": "internal_error",
            "message": "An unexpected error occurred.",
        }
    }
    assert b"internal detail" not in response.data


def test_security_headers_are_present_on_api_responses(client: FlaskClient) -> None:
    response = client.get("/api/v1/health")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert response.headers["Content-Security-Policy"] == (
        "default-src 'none'; frame-ancestors 'none'"
    )
    assert response.headers["Permissions-Policy"] == "camera=(), microphone=(), geolocation=()"
    assert response.headers["Cache-Control"] == "no-store"


def test_security_headers_apply_to_error_responses(client: FlaskClient) -> None:
    response = client.get("/missing")
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_hsts_is_set_only_in_production(tmp_path: Path) -> None:
    prod = create_app(Config(env="production", database_url=f"sqlite:///{tmp_path / 'prod.db'}"))
    dev = create_app(Config(env="development", database_url=f"sqlite:///{tmp_path / 'dev.db'}"))
    try:
        assert (
            prod.test_client().get("/api/v1/health").headers["Strict-Transport-Security"]
            == "max-age=31536000"
        )
        assert "Strict-Transport-Security" not in dev.test_client().get("/api/v1/health").headers
    finally:
        prod.extensions[DATABASE_EXTENSION].dispose()
        dev.extensions[DATABASE_EXTENSION].dispose()


def test_version_is_exposed_as_package_attribute() -> None:
    assert __version__ == "0.1.0.dev0"
