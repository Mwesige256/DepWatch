# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Analysis endpoints (docs/API.md section 3). Parses requests and shapes responses only."""

from __future__ import annotations

from typing import Any

from flask import Blueprint, Response, current_app, jsonify, request

from depwatch.database import DATABASE_EXTENSION
from depwatch.errors import ApiError
from depwatch.ids import is_analysis_id
from depwatch.security.urls import MAX_URL_LENGTH
from depwatch.services.analysis import AnalysisService
from depwatch.services.capacity import CAPACITY_EXTENSION

GITHUB_EXTENSION = "depwatch.github"
CLOCK_EXTENSION = "depwatch.clock"

bp = Blueprint("analyses", __name__, url_prefix="/api/v1/analyses")


@bp.post("")
def create_analysis() -> tuple[Response, int]:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ApiError(400, "invalid_request", "The request body must be a JSON object.")
    unknown = set(body) - {"repo_url"}
    if unknown:
        raise ApiError(400, "invalid_request", "The request contains unknown fields.")
    repo_url = body.get("repo_url")
    if not isinstance(repo_url, str):
        raise ApiError(400, "invalid_request", "repo_url must be a string.")
    if len(repo_url) > MAX_URL_LENGTH:
        raise ApiError(
            400, "invalid_repo_url", f"repo_url must be at most {MAX_URL_LENGTH} characters."
        )

    # Admission comes after validation, so an invalid request never takes a slot.
    with current_app.extensions[CAPACITY_EXTENSION].admit():
        record, reused = _service().create(repo_url)
    record["reused"] = reused
    return jsonify(record), 200


@bp.get("/<analysis_id>")
def get_analysis(analysis_id: str) -> tuple[Response, int] | Response:
    if not is_analysis_id(analysis_id):
        raise ApiError(404, "analysis_not_found", "No analysis with this identifier exists.")
    record: dict[str, Any] | None = _service().get(analysis_id)
    if record is None:
        raise ApiError(404, "analysis_not_found", "No analysis with this identifier exists.")
    return jsonify(record)


def _service() -> AnalysisService:
    extensions = current_app.extensions
    return AnalysisService(
        extensions[DATABASE_EXTENSION],
        extensions[GITHUB_EXTENSION],
        extensions[CLOCK_EXTENSION],
    )
