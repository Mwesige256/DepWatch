# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Strict validation and normalization of GitHub repository URLs.

Validation runs before any network request. The rules are documented in
``docs/API.md`` section 3.1.1 and in ``docs/THREAT_MODEL.md`` (T-01, T-06).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from depwatch.errors import ApiError

MAX_URL_LENGTH = 200
MAX_OWNER_LENGTH = 39
MAX_NAME_LENGTH = 100

_PRINTABLE_ASCII_RE = re.compile(r"[\x21-\x7e]+")
_OWNER_RE = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")
_NAME_RE = re.compile(r"[A-Za-z0-9._-]+")
_GIT_SUFFIX = ".git"


@dataclass(frozen=True)
class RepoRef:
    """A validated GitHub repository reference, with casing as submitted."""

    owner: str
    name: str

    @property
    def html_url(self) -> str:
        return f"https://github.com/{self.owner}/{self.name}"


def is_valid_owner(owner: str) -> bool:
    """Return True when ``owner`` follows GitHub's owner rules."""
    return len(owner) <= MAX_OWNER_LENGTH and _OWNER_RE.fullmatch(owner) is not None


def is_valid_name(name: str) -> bool:
    """Return True when ``name`` follows GitHub's repository-name rules."""
    return (
        1 <= len(name) <= MAX_NAME_LENGTH
        and name not in (".", "..")
        and _NAME_RE.fullmatch(name) is not None
    )


def parse_repo_url(raw: object) -> RepoRef:
    """Validate a submitted repository URL and return its owner and name.

    Raises :class:`ApiError` with code ``invalid_repo_url`` for any input that
    does not match the strict form ``https://github.com/{owner}/{name}``.
    """
    if not isinstance(raw, str):
        raise _invalid()
    if len(raw) > MAX_URL_LENGTH:
        raise ApiError(
            400,
            "invalid_repo_url",
            f"repo_url must be at most {MAX_URL_LENGTH} characters.",
        )
    if _PRINTABLE_ASCII_RE.fullmatch(raw) is None:
        raise _invalid()
    # Percent-encoding and backslashes are rejected outright in M1.
    if "%" in raw or "\\" in raw:
        raise _invalid()

    scheme, separator, rest = raw.partition("://")
    if not separator or scheme.lower() != "https":
        raise _invalid()
    if "?" in rest or "#" in rest:
        raise _invalid()

    authority, slash, path = rest.partition("/")
    if not slash or authority.lower() != "github.com":
        # Also rejects user information ("@"), ports (":"), subdomains, and IP literals.
        raise _invalid()

    owner, name = _split_path("/" + path)
    if not is_valid_owner(owner) or not is_valid_name(name):
        raise _invalid()
    return RepoRef(owner=owner, name=name)


def _split_path(path: str) -> tuple[str, str]:
    """Split ``/owner/name`` with an optional single trailing slash or ``.git``."""
    segments = path.split("/")
    trailing_slash = len(segments) == 4 and segments[3] == ""
    if trailing_slash:
        segments = segments[:3]
    if len(segments) != 3 or segments[0] != "":
        raise _invalid()

    owner, name_part = segments[1], segments[2]
    if name_part.endswith(_GIT_SUFFIX):
        if trailing_slash:
            # ``/owner/repo.git/`` is not an accepted form.
            raise _invalid()
        return owner, name_part[: -len(_GIT_SUFFIX)]
    return owner, name_part


def _invalid() -> ApiError:
    return ApiError(
        400,
        "invalid_repo_url",
        "The repository URL must be of the form https://github.com/{owner}/{name}.",
    )
