# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""GitHub REST client: repository metadata, head commit, and default-branch tree.

Read-only. Responses are validated before use and normalized before caching.
Error classification follows docs/API.md section 1.4. The distinct cases are:

- invalid credentials (401): ``github_credentials_invalid``
- rate limiting (429, or 403 with a rate-limit signal): ``github_rate_limited``
- permission restriction (403 without a rate-limit signal): ``github_access_restricted``
- upstream service failure (5xx, connection failure): ``github_service_error``
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote

from depwatch.cache import CacheStore
from depwatch.clock import Clock, utc_now
from depwatch.errors import ApiError
from depwatch.security.outbound import (
    HttpResponse,
    OutboundClient,
    RequestBudget,
    ResponseTooLarge,
    TransportFailure,
    TransportTimeout,
    TransportTLSFailure,
)
from depwatch.security.urls import RepoRef, is_valid_name, is_valid_owner

METADATA_MAX_BYTES = 1024 * 1024
COMMIT_MAX_BYTES = 1024 * 1024
TREE_MAX_BYTES = 10 * 1024 * 1024
METADATA_TTL = timedelta(minutes=5)
TREE_TTL = timedelta(minutes=10)
DESCRIPTION_MAX_LENGTH = 500
API_VERSION = "2022-11-28"
_COMMIT_SHA_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_TREE_ENTRY_TYPES = frozenset({"blob", "tree", "commit"})


@dataclass(frozen=True)
class RepositoryMetadata:
    github_repo_id: int
    owner: str
    name: str
    default_branch: str | None
    description: str | None
    stars: int
    archived: bool
    last_pushed_at: str | None

    @property
    def html_url(self) -> str:
        return f"https://github.com/{self.owner}/{self.name}"

    def to_payload(self) -> dict[str, Any]:
        return {
            "github_repo_id": self.github_repo_id,
            "owner": self.owner,
            "name": self.name,
            "default_branch": self.default_branch,
            "description": self.description,
            "stars": self.stars,
            "archived": self.archived,
            "last_pushed_at": self.last_pushed_at,
        }

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> RepositoryMetadata:
        return cls(
            github_repo_id=payload["github_repo_id"],
            owner=payload["owner"],
            name=payload["name"],
            default_branch=payload["default_branch"],
            description=payload["description"],
            stars=payload["stars"],
            archived=payload["archived"],
            last_pushed_at=payload["last_pushed_at"],
        )


@dataclass(frozen=True)
class TreeEntry:
    path: str
    type: str
    sha: str
    size: int | None


@dataclass(frozen=True)
class TreeListing:
    truncated: bool
    entries: tuple[TreeEntry, ...]

    def to_payload(self) -> dict[str, Any]:
        return {
            "truncated": self.truncated,
            "entries": [
                {"path": e.path, "type": e.type, "sha": e.sha, "size": e.size} for e in self.entries
            ],
        }

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> TreeListing:
        return cls(
            truncated=payload["truncated"],
            entries=tuple(
                TreeEntry(path=e["path"], type=e["type"], sha=e["sha"], size=e["size"])
                for e in payload["entries"]
            ),
        )


class GitHubClient:
    """Fetches and validates GitHub data. Caches successful, normalized responses."""

    def __init__(
        self,
        transport: OutboundClient,
        cache: CacheStore,
        *,
        token: str | None,
        clock: Clock = utc_now,
    ) -> None:
        self._transport = transport
        self._cache = cache
        self._token = token
        self._clock = clock

    def get_repository(self, ref: RepoRef, budget: RequestBudget) -> RepositoryMetadata:
        key = f"github:repo:{ref.owner.lower()}/{ref.name.lower()}"
        path = f"/repos/{ref.owner}/{ref.name}"
        now = self._clock()
        cached = self._cache.get(key, now)
        if cached is not None and cached.fresh:
            return RepositoryMetadata.from_payload(cached.payload)

        headers = self._headers(etag=cached.etag if cached else None)
        response = self._get(path, headers=headers, max_bytes=METADATA_MAX_BYTES, budget=budget)
        if response.status == 304 and cached is not None:
            self._cache.refresh(key, ttl=METADATA_TTL, now=now)
            return RepositoryMetadata.from_payload(cached.payload)
        self._raise_for_status(response, repository=True, now=now)
        metadata = _parse_repository(_decode_json(response))
        self._cache.put(
            key,
            metadata.to_payload(),
            etag=response.headers.get("etag"),
            ttl=METADATA_TTL,
            now=now,
        )
        return metadata

    def get_head_commit(self, owner: str, name: str, branch: str, budget: RequestBudget) -> str:
        """Return the head commit SHA of ``branch``. Never cached: reuse depends on it."""
        path = f"/repos/{owner}/{name}/commits/{quote(branch, safe='')}"
        response = self._get(
            path, headers=self._headers(), max_bytes=COMMIT_MAX_BYTES, budget=budget
        )
        self._raise_for_status(response, repository=False, now=self._clock())
        data = _decode_json(response)
        if not isinstance(data, dict):
            raise _unsupported("GitHub returned an unexpected commit response.")
        sha = data.get("sha")
        if not isinstance(sha, str) or _COMMIT_SHA_RE.fullmatch(sha) is None:
            raise _unsupported("GitHub returned an unexpected commit identifier.")
        return sha

    def get_tree(
        self, owner: str, name: str, commit_sha: str, budget: RequestBudget
    ) -> TreeListing:
        if _COMMIT_SHA_RE.fullmatch(commit_sha) is None:
            raise ValueError("commit_sha must be a lowercase hexadecimal commit identifier")
        key = f"github:tree:{commit_sha}"
        now = self._clock()
        cached = self._cache.get(key, now)
        if cached is not None and cached.fresh:
            return TreeListing.from_payload(cached.payload)

        path = f"/repos/{owner}/{name}/git/trees/{commit_sha}?recursive=1"
        headers = self._headers(etag=cached.etag if cached else None)
        response = self._get(path, headers=headers, max_bytes=TREE_MAX_BYTES, budget=budget)
        if response.status == 304 and cached is not None:
            self._cache.refresh(key, ttl=TREE_TTL, now=now)
            return TreeListing.from_payload(cached.payload)
        self._raise_for_status(response, repository=False, now=now)
        listing = _parse_tree(_decode_json(response))
        self._cache.put(
            key,
            listing.to_payload(),
            etag=response.headers.get("etag"),
            ttl=TREE_TTL,
            now=now,
        )
        return listing

    def _headers(self, *, etag: str | None = None) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "DepWatch",
        }
        if self._token is not None:
            # Sent only by the outbound guard, which only reaches api.github.com.
            headers["Authorization"] = f"Bearer {self._token}"
        if etag is not None:
            headers["If-None-Match"] = etag
        return headers

    def _get(
        self,
        path: str,
        *,
        headers: dict[str, str],
        max_bytes: int,
        budget: RequestBudget,
    ) -> HttpResponse:
        try:
            return self._transport.get(path, headers=headers, max_bytes=max_bytes, budget=budget)
        except TransportTimeout:
            raise ApiError(
                504, "github_timeout", "GitHub did not respond in time. Try again later."
            ) from None
        except TransportTLSFailure:
            raise ApiError(
                502,
                "github_service_error",
                "A secure connection to GitHub could not be established.",
            ) from None
        except TransportFailure:
            raise ApiError(
                502, "github_service_error", "GitHub could not be reached. Try again later."
            ) from None
        except ResponseTooLarge:
            raise ApiError(
                502,
                "github_response_too_large",
                "GitHub's response was larger than DepWatch accepts.",
            ) from None

    def _raise_for_status(self, response: HttpResponse, *, repository: bool, now: datetime) -> None:
        status = response.status
        if status == 200:
            return
        if status == 401:
            raise ApiError(
                502, "github_credentials_invalid", "The server's GitHub credentials were rejected."
            )
        if status == 404 and repository:
            raise ApiError(404, "repo_not_found", "The repository was not found or is not public.")
        if status in (404, 409):
            raise _unsupported("The repository has no commits to analyze.")
        if status == 429 or (status == 403 and _is_rate_limited(response)):
            raise ApiError(
                503,
                "github_rate_limited",
                "GitHub's rate limit was reached. Try again later.",
                retry_after=_retry_after_seconds(response, now),
            )
        if status == 403:
            raise ApiError(
                502,
                "github_access_restricted",
                "GitHub refused access to this repository for the server's credentials.",
            )
        if 300 <= status < 400:
            raise _unsupported(
                "GitHub redirected the request. Redirects are not followed in this release."
            )
        raise ApiError(502, "github_service_error", "GitHub returned an error. Try again later.")


def _is_rate_limited(response: HttpResponse) -> bool:
    headers = response.headers
    if headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers:
        return True
    return b"rate limit" in response.body.lower()


def _retry_after_seconds(response: HttpResponse, now: datetime) -> int | None:
    retry_after = response.headers.get("retry-after", "")
    if retry_after.isdigit():
        return int(retry_after)
    reset = response.headers.get("x-ratelimit-reset", "")
    if reset.isdigit():
        return max(0, int(reset) - int(now.timestamp()))
    return None


def _decode_json(response: HttpResponse) -> Any:
    content_type = response.headers.get("content-type", "")
    if not content_type.lower().startswith("application/json"):
        raise _unsupported("GitHub returned an unexpected content type.")
    try:
        return json.loads(response.body)
    except ValueError:
        raise _unsupported("GitHub returned a response that is not valid JSON.") from None


def _parse_repository(data: Any) -> RepositoryMetadata:
    if not isinstance(data, dict):
        raise _unsupported("GitHub returned an unexpected repository response.")
    repo_id = data.get("id")
    owner_obj = data.get("owner")
    owner = owner_obj.get("login") if isinstance(owner_obj, dict) else None
    name = data.get("name")
    if (
        not _is_int(repo_id)
        or not isinstance(owner, str)
        or not isinstance(name, str)
        or not is_valid_owner(owner)
        or not is_valid_name(name)
    ):
        raise _unsupported("GitHub returned an unexpected repository identity.")

    default_branch = data.get("default_branch")
    if default_branch is not None and (not isinstance(default_branch, str) or not default_branch):
        raise _unsupported("GitHub returned an unexpected default branch.")
    description = data.get("description")
    if description is not None and not isinstance(description, str):
        raise _unsupported("GitHub returned an unexpected description.")
    stars = data.get("stargazers_count")
    archived = data.get("archived")
    pushed_at = data.get("pushed_at")
    if not _is_int(stars) or stars < 0 or not isinstance(archived, bool):
        raise _unsupported("GitHub returned unexpected repository counters.")
    if pushed_at is not None and not isinstance(pushed_at, str):
        raise _unsupported("GitHub returned an unexpected push time.")

    return RepositoryMetadata(
        github_repo_id=repo_id,
        owner=owner,
        name=name,
        default_branch=default_branch,
        description=description[:DESCRIPTION_MAX_LENGTH] if description else None,
        stars=stars,
        archived=archived,
        last_pushed_at=pushed_at,
    )


def _parse_tree(data: Any) -> TreeListing:
    if not isinstance(data, dict):
        raise _unsupported("GitHub returned an unexpected tree response.")
    truncated = data.get("truncated")
    raw_entries = data.get("tree")
    if not isinstance(truncated, bool) or not isinstance(raw_entries, list):
        raise _unsupported("GitHub returned an unexpected tree structure.")

    entries: list[TreeEntry] = []
    for raw in raw_entries:
        if not isinstance(raw, dict):
            raise _unsupported("GitHub returned an unexpected tree entry.")
        path, kind, sha = raw.get("path"), raw.get("type"), raw.get("sha")
        size = raw.get("size")
        if (
            not isinstance(path, str)
            or not path
            or kind not in _TREE_ENTRY_TYPES
            or not isinstance(sha, str)
        ):
            raise _unsupported("GitHub returned an unexpected tree entry.")
        if size is not None and (not _is_int(size) or size < 0):
            raise _unsupported("GitHub returned an unexpected file size.")
        entries.append(TreeEntry(path=path, type=kind, sha=sha, size=size))
    return TreeListing(truncated=truncated, entries=tuple(entries))


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _unsupported(message: str) -> ApiError:
    return ApiError(502, "github_unsupported_response", message)
