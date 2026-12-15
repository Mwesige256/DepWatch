# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""HTTP routes. Blueprints here translate HTTP to service calls and contain no business logic."""

from __future__ import annotations

from flask import Flask

from depwatch.api.analyses import bp as analyses_bp
from depwatch.api.health import bp as health_bp


def register_routes(app: Flask) -> None:
    app.register_blueprint(health_bp)
    app.register_blueprint(analyses_bp)
