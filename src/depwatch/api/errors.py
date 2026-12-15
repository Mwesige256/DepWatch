# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Uniform JSON error responses.

Every error body has the shape ``{"error": {"code": str, "message": str}}``.
Stack traces and exception text are never sent to clients.
"""

from __future__ import annotations

import re

from flask import Flask, Response, jsonify
from werkzeug.exceptions import HTTPException

from depwatch.errors import ApiError


def error_response(status: int, code: str, message: str) -> tuple[Response, int]:
    return jsonify({"error": {"code": code, "message": message}}), status


def register_error_handlers(app: Flask) -> None:
    @app.errorhandler(ApiError)
    def _handle_api_error(err: ApiError) -> tuple[Response, int]:
        response, status = error_response(err.status, err.code, err.message)
        if err.retry_after is not None:
            response.headers["Retry-After"] = str(err.retry_after)
        return response, status

    @app.errorhandler(HTTPException)
    def _handle_http_error(err: HTTPException) -> tuple[Response, int]:
        name = err.name or "error"
        code = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
        message = err.description or name
        return error_response(err.code or 500, code, message)

    @app.errorhandler(Exception)
    def _handle_unexpected(err: Exception) -> tuple[Response, int]:
        app.logger.exception("Unhandled error while processing request")
        return error_response(500, "internal_error", "An unexpected error occurred.")
