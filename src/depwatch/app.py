# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Flask application factory."""

from __future__ import annotations

import logging

from flask import Flask

from depwatch.api import register_routes
from depwatch.api.analyses import CLOCK_EXTENSION, GITHUB_EXTENSION
from depwatch.api.errors import register_error_handlers
from depwatch.cache import CacheStore
from depwatch.clock import utc_now
from depwatch.config import Config
from depwatch.database import DATABASE_EXTENSION, Database
from depwatch.integrations.github import GitHubClient
from depwatch.security.headers import register_security_headers
from depwatch.security.outbound import OutboundClient
from depwatch.services.capacity import CAPACITY_EXTENSION, AnalysisCapacity

# Key under which the validated Config is stored in ``app.extensions``.
CONFIG_EXTENSION = "depwatch.config"

_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def create_app(config: Config | None = None) -> Flask:
    """Create and configure a DepWatch application.

    Pass an explicit ``config`` in tests. When omitted, settings are read from
    ``DEPWATCH_*`` environment variables.
    """
    settings = config if config is not None else Config.from_env()
    _configure_logging(settings.log_level)

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = settings.max_content_length
    app.extensions[CONFIG_EXTENSION] = settings
    database = Database(settings.database_url)
    database.create_schema()
    app.extensions[DATABASE_EXTENSION] = database
    app.extensions[CLOCK_EXTENSION] = utc_now
    app.extensions[CAPACITY_EXTENSION] = AnalysisCapacity(settings.max_concurrent_analyses)
    # Tests may replace the GitHub client through app.extensions with a fake.
    app.extensions[GITHUB_EXTENSION] = GitHubClient(
        OutboundClient(),
        CacheStore(database),
        token=settings.github_token,
        clock=utc_now,
    )

    register_error_handlers(app)
    register_security_headers(app, production=settings.env == "production")
    register_routes(app)
    return app


def _configure_logging(level: str) -> None:
    logging.basicConfig(level=level, format=_LOG_FORMAT)
    # basicConfig is a no-op when the root logger already has handlers, so set the
    # DepWatch logger explicitly to make the configured level take effect.
    logging.getLogger("depwatch").setLevel(level)
