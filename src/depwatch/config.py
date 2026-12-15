# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Configuration loaded from ``DEPWATCH_*`` environment variables.

Every setting has a safe default. Invalid values raise :class:`ConfigError` at
startup so misconfiguration fails loudly rather than silently.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

ENVIRONMENTS = frozenset({"development", "testing", "production"})
_TOKEN_RE = re.compile(r"[\x21-\x7e]{1,255}")
LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR"})
DEFAULT_DATABASE_URL = "sqlite:///instance/depwatch.db"
DEFAULT_MAX_CONTENT_LENGTH = 1024 * 1024  # 1 MiB; see docs/THREAT_MODEL.md
DEFAULT_MAX_CONCURRENT_ANALYSES = 4
MAX_CONCURRENT_ANALYSES_LIMIT = 64
MAX_ALLOWED_CONTENT_LENGTH = 16 * 1024 * 1024


class ConfigError(ValueError):
    """Raised when configuration is invalid.

    Messages name the setting but never echo its value, so a mistyped secret
    cannot end up in logs or tracebacks.
    """


@dataclass(frozen=True)
class Config:
    """Validated application settings."""

    env: str = "development"
    database_url: str = DEFAULT_DATABASE_URL
    log_level: str = "INFO"
    max_content_length: int = DEFAULT_MAX_CONTENT_LENGTH
    max_concurrent_analyses: int = DEFAULT_MAX_CONCURRENT_ANALYSES
    # Optional. Never shown in repr, logs, or error messages (docs/THREAT_MODEL.md, T-30).
    github_token: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.github_token is not None and not _TOKEN_RE.fullmatch(self.github_token):
            raise ConfigError(
                "DEPWATCH_GITHUB_TOKEN must be 1 to 255 printable characters without spaces"
            )
        if self.env not in ENVIRONMENTS:
            allowed = ", ".join(sorted(ENVIRONMENTS))
            raise ConfigError(f"DEPWATCH_ENV must be one of: {allowed}")
        if self.log_level not in LOG_LEVELS:
            allowed = ", ".join(sorted(LOG_LEVELS))
            raise ConfigError(f"DEPWATCH_LOG_LEVEL must be one of: {allowed}")
        if not 1 <= self.max_concurrent_analyses <= MAX_CONCURRENT_ANALYSES_LIMIT:
            raise ConfigError(
                "DEPWATCH_MAX_CONCURRENT_ANALYSES must be between 1 and "
                f"{MAX_CONCURRENT_ANALYSES_LIMIT}"
            )
        if not 0 < self.max_content_length <= MAX_ALLOWED_CONTENT_LENGTH:
            raise ConfigError(
                "DEPWATCH_MAX_CONTENT_LENGTH must be between 1 and "
                f"{MAX_ALLOWED_CONTENT_LENGTH} bytes"
            )
        _validate_database_url(self.database_url, production=self.env == "production")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Config:
        """Build a Config from environment variables (``os.environ`` by default)."""
        source = os.environ if environ is None else environ
        return cls(
            env=_read(source, "DEPWATCH_ENV", "development").lower(),
            database_url=_read(source, "DEPWATCH_DATABASE_URL", DEFAULT_DATABASE_URL),
            log_level=_read(source, "DEPWATCH_LOG_LEVEL", "INFO").upper(),
            max_content_length=_read_int(
                source, "DEPWATCH_MAX_CONTENT_LENGTH", DEFAULT_MAX_CONTENT_LENGTH
            ),
            max_concurrent_analyses=_read_int(
                source, "DEPWATCH_MAX_CONCURRENT_ANALYSES", DEFAULT_MAX_CONCURRENT_ANALYSES
            ),
            github_token=_read(source, "DEPWATCH_GITHUB_TOKEN", "") or None,
        )


def _read(source: Mapping[str, str], name: str, default: str) -> str:
    value = source.get(name, "").strip()
    return value or default


def _read_int(source: Mapping[str, str], name: str, default: int) -> int:
    raw = _read(source, name, str(default))
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer") from None


def _validate_database_url(url: str, *, production: bool) -> None:
    try:
        parsed = make_url(url)
    except ArgumentError:
        # Suppress the chained exception: its message echoes the raw URL.
        raise ConfigError("DEPWATCH_DATABASE_URL is not a valid database URL") from None
    if parsed.get_backend_name() != "sqlite":
        raise ConfigError("DEPWATCH_DATABASE_URL must be a sqlite URL in this release")
    if production and parsed.database in (None, "", ":memory:"):
        raise ConfigError("DEPWATCH_DATABASE_URL must point to a file when DEPWATCH_ENV=production")
