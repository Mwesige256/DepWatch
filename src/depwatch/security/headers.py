# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Secure default HTTP response headers."""

from __future__ import annotations

from flask import Flask, Response

# The M0 application serves only JSON. The frontend (M7) will need its own policy,
# set on the HTML responses that serve it.
API_CONTENT_SECURITY_POLICY = "default-src 'none'; frame-ancestors 'none'"
PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=()"
HSTS_VALUE = "max-age=31536000"


def register_security_headers(app: Flask, *, production: bool) -> None:
    @app.after_request
    def _add_security_headers(response: Response) -> Response:
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        headers.setdefault("Content-Security-Policy", API_CONTENT_SECURITY_POLICY)
        headers.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
        headers.setdefault("Cache-Control", "no-store")
        if production:
            # HSTS is set only in production: it is sticky in browsers, and a local
            # development server served over plain HTTP should not be affected.
            headers.setdefault("Strict-Transport-Security", HSTS_VALUE)
        return response
