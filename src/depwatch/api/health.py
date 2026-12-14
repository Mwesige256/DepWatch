# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Liveness and dependency health endpoint."""

from __future__ import annotations

from flask import Blueprint, Response, current_app, jsonify
from sqlalchemy.exc import SQLAlchemyError

from depwatch import __version__
from depwatch.database import DATABASE_EXTENSION

bp = Blueprint("health", __name__, url_prefix="/api/v1")


@bp.get("/health")
def health() -> tuple[Response, int] | Response:
    """Report service status. Returns 503 when the database cannot be reached."""
    database = current_app.extensions[DATABASE_EXTENSION]
    try:
        database.ping()
    except SQLAlchemyError:
        # Details go to the server log only; the response must not expose them.
        current_app.logger.exception("Health check: database ping failed")
        body = {
            "status": "degraded",
            "version": __version__,
            "checks": {"database": "unavailable"},
        }
        return jsonify(body), 503

    return jsonify(
        {
            "status": "ok",
            "version": __version__,
            "checks": {"database": "ok"},
        }
    )
