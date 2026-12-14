# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Configuration parsing and validation."""

from __future__ import annotations

import pytest

from depwatch.config import (
    DEFAULT_DATABASE_URL,
    DEFAULT_MAX_CONTENT_LENGTH,
    Config,
    ConfigError,
)


def test_defaults_when_environment_is_empty() -> None:
    cfg = Config.from_env({})
    assert cfg.env == "development"
    assert cfg.database_url == DEFAULT_DATABASE_URL
    assert cfg.log_level == "INFO"
    assert cfg.max_content_length == DEFAULT_MAX_CONTENT_LENGTH


def test_values_are_read_from_environment() -> None:
    cfg = Config.from_env(
        {
            "DEPWATCH_ENV": "production",
            "DEPWATCH_DATABASE_URL": "sqlite:////var/lib/depwatch/depwatch.db",
            "DEPWATCH_LOG_LEVEL": "warning",
            "DEPWATCH_MAX_CONTENT_LENGTH": "2048",
        }
    )
    assert cfg.env == "production"
    assert cfg.database_url == "sqlite:////var/lib/depwatch/depwatch.db"
    assert cfg.log_level == "WARNING"
    assert cfg.max_content_length == 2048


def test_blank_values_fall_back_to_defaults() -> None:
    cfg = Config.from_env({"DEPWATCH_ENV": "   ", "DEPWATCH_LOG_LEVEL": ""})
    assert cfg.env == "development"
    assert cfg.log_level == "INFO"


def test_unknown_environment_is_rejected() -> None:
    with pytest.raises(ConfigError, match="DEPWATCH_ENV"):
        Config.from_env({"DEPWATCH_ENV": "staging"})


def test_unknown_log_level_is_rejected() -> None:
    with pytest.raises(ConfigError, match="DEPWATCH_LOG_LEVEL"):
        Config.from_env({"DEPWATCH_LOG_LEVEL": "VERBOSE"})


@pytest.mark.parametrize("raw", ["abc", "1.5"])
def test_non_integer_content_length_is_rejected(raw: str) -> None:
    with pytest.raises(ConfigError, match="must be an integer"):
        Config.from_env({"DEPWATCH_MAX_CONTENT_LENGTH": raw})


@pytest.mark.parametrize("raw", ["0", "-1", str(16 * 1024 * 1024 + 1)])
def test_out_of_range_content_length_is_rejected(raw: str) -> None:
    with pytest.raises(ConfigError, match="DEPWATCH_MAX_CONTENT_LENGTH"):
        Config.from_env({"DEPWATCH_MAX_CONTENT_LENGTH": raw})


def test_non_sqlite_database_is_rejected() -> None:
    with pytest.raises(ConfigError, match="sqlite"):
        Config.from_env({"DEPWATCH_DATABASE_URL": "postgresql://user:pw@localhost/db"})


def test_invalid_database_url_error_does_not_echo_the_url() -> None:
    secret_url = "not a url with a password: hunter2"
    with pytest.raises(ConfigError) as info:
        Config.from_env({"DEPWATCH_DATABASE_URL": secret_url})
    assert "hunter2" not in str(info.value)
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True


def test_in_memory_database_is_rejected_in_production() -> None:
    with pytest.raises(ConfigError, match="must point to a file"):
        Config(env="production", database_url="sqlite:///:memory:")


def test_in_memory_database_is_allowed_for_testing() -> None:
    cfg = Config(env="testing", database_url="sqlite:///:memory:")
    assert cfg.database_url == "sqlite:///:memory:"


def test_config_is_immutable() -> None:
    cfg = Config()
    with pytest.raises(AttributeError):
        cfg.env = "production"  # type: ignore[misc]


def test_github_token_is_absent_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEPWATCH_GITHUB_TOKEN", raising=False)
    assert Config.from_env().github_token is None


def test_blank_github_token_is_treated_as_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEPWATCH_GITHUB_TOKEN", "")
    assert Config.from_env().github_token is None


def test_github_token_is_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEPWATCH_GITHUB_TOKEN", "ghp_example_token_value")
    assert Config.from_env().github_token == "ghp_example_token_value"


def test_github_token_is_hidden_from_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEPWATCH_GITHUB_TOKEN", "ghp_example_token_value")
    assert "ghp_example_token_value" not in repr(Config.from_env())


@pytest.mark.parametrize("raw", ["has space", "tab\there", "non-ascii-é", "x" * 256])
def test_malformed_github_token_is_rejected_without_echoing_it(raw: str) -> None:
    with pytest.raises(ConfigError) as info:
        Config(github_token=raw)
    assert raw not in str(info.value)
    assert "DEPWATCH_GITHUB_TOKEN" in str(info.value)
