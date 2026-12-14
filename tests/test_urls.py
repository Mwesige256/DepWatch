# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Strict repository URL validation (docs/API.md section 3.1.1)."""

from __future__ import annotations

import pytest

from depwatch.errors import ApiError
from depwatch.security.urls import parse_repo_url


@pytest.mark.parametrize(
    ("raw", "owner", "name"),
    [
        ("https://github.com/octocat/Hello-World", "octocat", "Hello-World"),
        ("https://github.com/octocat/Hello-World/", "octocat", "Hello-World"),
        ("https://github.com/octocat/Hello-World.git", "octocat", "Hello-World"),
        ("https://GitHub.com/octocat/hello-world", "octocat", "hello-world"),
        ("HTTPS://github.com/octocat/hello-world", "octocat", "hello-world"),
        ("https://github.com/a/b", "a", "b"),
        (
            "https://github.com/" + "a" * 39 + "/repo_name.with-dots",
            "a" * 39,
            "repo_name.with-dots",
        ),
        ("https://github.com/o/" + "n" * 100, "o", "n" * 100),
    ],
)
def test_accepts_strict_forms(raw: str, owner: str, name: str) -> None:
    ref = parse_repo_url(raw)
    assert (ref.owner, ref.name) == (owner, name)
    assert ref.html_url == f"https://github.com/{owner}/{name}"


@pytest.mark.parametrize(
    "raw",
    [
        # Scheme
        "http://github.com/o/r",
        "ftp://github.com/o/r",
        "github.com/o/r",
        "//github.com/o/r",
        # Credentials and ports
        "https://user@github.com/o/r",
        "https://user:secret@github.com/o/r",
        "https://github.com:443/o/r",
        # Host
        "https://www.github.com/o/r",
        "https://api.github.com/o/r",
        "https://github.com.evil.example/o/r",
        "https://github.com./o/r",
        "https://evil.example/github.com/o/r",
        "https:///o/r",
        # IP literals and metadata endpoints
        "https://127.0.0.1/o/r",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/o/r",
        "https://2130706433/o/r",
        # Query and fragment
        "https://github.com/o/r?tab=readme",
        "https://github.com/o/r?",
        "https://github.com/o/r#readme",
        "https://github.com/o/r#",
        # Path shape
        "https://github.com/",
        "https://github.com",
        "https://github.com/o",
        "https://github.com/o/r/extra",
        "https://github.com/o/r.git/",
        "https://github.com/o//r",
        "https://github.com/o/r//",
        "https://github.com//r",
        # Percent-encoding and backslashes (rejected in M1)
        "https://github.com/o/%2e%2e",
        "https://github.com/%6fo/r",
        "https://github.com/o/r%00",
        "https://github.com\\o\\r",
        "https://github.com/o/r\\..",
        # Whitespace and control characters
        " https://github.com/o/r",
        "https://github.com/o/r ",
        "https://github.com/o/r\n",
        "https://github.com/o/r\t",
        "https://github.com/o\x00/r",
        # Owner rules
        "https://github.com/-o/r",
        "https://github.com/o-/r",
        "https://github.com/o--x/r",
        "https://github.com/o_x/r",
        "https://github.com/o.x/r",
        "https://github.com/" + "a" * 40 + "/r",
        # Name rules
        "https://github.com/o/.",
        "https://github.com/o/..",
        "https://github.com/o/.git",
        "https://github.com/o/r name",
        "https://github.com/o/r*",
        "https://github.com/o/" + "n" * 101,
        # Length
        "https://github.com/o/" + "n" * 200,
    ],
)
def test_rejects_unsafe_or_unsupported_forms(raw: str) -> None:
    with pytest.raises(ApiError) as caught:
        parse_repo_url(raw)
    assert caught.value.status == 400
    assert caught.value.code == "invalid_repo_url"


def test_rejects_non_string_input() -> None:
    for value in (None, 5, ["https://github.com/o/r"], {"url": "x"}):
        with pytest.raises(ApiError) as caught:
            parse_repo_url(value)
        assert caught.value.code == "invalid_repo_url"


def test_length_limit_is_reported_with_the_limit() -> None:
    too_long = "https://github.com/o/" + "n" * 190
    with pytest.raises(ApiError) as caught:
        parse_repo_url(too_long)
    assert caught.value.code == "invalid_repo_url"
    assert "200" in caught.value.message


def test_rejection_message_never_echoes_the_input() -> None:
    hostile = "https://attacker.example/?token=SECRET-VALUE"
    with pytest.raises(ApiError) as caught:
        parse_repo_url(hostile)
    assert "SECRET-VALUE" not in caught.value.message
    assert "SECRET-VALUE" not in caught.value.code
