# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""GitHub client: fixture parsing, error classification, validation, and caching.

Recorded fixtures are real responses. Synthetic fixtures are not recorded; see
tests/fixtures/github/README.md.
"""

from __future__ import annotations

import copy
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fakes import FakeClock, FakeTransport, json_response, load_bytes, load_json

from depwatch.cache import CacheStore
from depwatch.database import Database
from depwatch.errors import ApiError
from depwatch.integrations.github import METADATA_TTL, GitHubClient
from depwatch.security.outbound import (
    RequestBudget,
    ResponseTooLarge,
    TransportFailure,
    TransportTimeout,
    TransportTLSFailure,
)
from depwatch.security.urls import RepoRef

SECRET_TOKEN = "ghp_test_SECRET_do_not_leak_123"
REPO_REF = RepoRef(owner="Mwesige256", name="DepWatch")


@pytest.fixture
def database(tmp_path: Path) -> Database:
    db = Database(f"sqlite:///{tmp_path / 'github.db'}")
    db.create_schema()
    yield db
    db.dispose()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def _client(
    transport: FakeTransport, database: Database, clock: FakeClock, token: str | None = None
) -> GitHubClient:
    return GitHubClient(transport, CacheStore(database), token=token, clock=clock)


def _repo_body() -> dict[str, Any]:
    return copy.deepcopy(load_json("captured/repo_depwatch.json"))


def _static(response: Any):
    return lambda path, headers: response


# --- Recorded fixtures -----------------------------------------------------------


def test_captured_metadata_is_parsed(database: Database, clock: FakeClock) -> None:
    transport = FakeTransport(
        _static(json_response(200, load_bytes("captured/repo_depwatch.json")))
    )
    metadata = _client(transport, database, clock).get_repository(REPO_REF, RequestBudget())
    assert metadata.github_repo_id == 1495816505
    assert (metadata.owner, metadata.name) == ("Mwesige256", "DepWatch")
    assert metadata.default_branch == "main"
    assert metadata.archived is False
    assert metadata.stars == 0
    assert metadata.html_url == "https://github.com/Mwesige256/DepWatch"


def test_captured_head_commit_is_parsed(database: Database, clock: FakeClock) -> None:
    transport = FakeTransport(
        _static(json_response(200, load_bytes("captured/commit_depwatch_head.json")))
    )
    sha = _client(transport, database, clock).get_head_commit(
        "Mwesige256", "DepWatch", "main", RequestBudget()
    )
    assert sha == load_json("captured/commit_depwatch_head.json")["sha"]
    assert len(sha) == 64  # this repository uses SHA-256 object identifiers


def test_captured_tree_is_parsed_and_not_truncated(database: Database, clock: FakeClock) -> None:
    transport = FakeTransport(
        _static(json_response(200, load_bytes("captured/tree_depwatch.json")))
    )
    listing = _client(transport, database, clock).get_tree(
        "Mwesige256", "DepWatch", "7" * 64, RequestBudget()
    )
    assert listing.truncated is False
    assert len(listing.entries) == 41


# --- Synthetic fixtures (NOT recorded) -------------------------------------------


def test_synthetic_truncated_tree_is_reported_as_truncated(
    database: Database, clock: FakeClock
) -> None:
    transport = FakeTransport(
        _static(json_response(200, load_bytes("synthetic/truncated_tree.json")))
    )
    listing = _client(transport, database, clock).get_tree("o", "r", "a" * 40, RequestBudget())
    assert listing.truncated is True
    kinds = {entry.path: (entry.type, entry.size) for entry in listing.entries}
    assert kinds == {"README.md": ("blob", 0), "src": ("tree", None)}


@pytest.mark.parametrize(
    ("fixture", "status", "code"),
    [
        ("synthetic/bad_credentials_401.json", 401, "github_credentials_invalid"),
        ("synthetic/access_restricted_403.json", 403, "github_access_restricted"),
        ("synthetic/rate_limited_403.json", 403, "github_rate_limited"),
        ("synthetic/not_found_404.json", 404, "repo_not_found"),
    ],
)
def test_synthetic_error_bodies_are_classified(
    database: Database, clock: FakeClock, fixture: str, status: int, code: str
) -> None:
    transport = FakeTransport(_static(json_response(status, load_bytes(fixture))))
    with pytest.raises(ApiError) as caught:
        _client(transport, database, clock).get_repository(REPO_REF, RequestBudget())
    assert caught.value.code == code


def test_synthetic_redirect_is_unsupported_not_followed(
    database: Database, clock: FakeClock
) -> None:
    transport = FakeTransport(
        _static(
            json_response(
                301,
                load_bytes("synthetic/redirect_301.json"),
                headers={"location": "https://api.github.com/repositories/1"},
            )
        )
    )
    with pytest.raises(ApiError) as caught:
        _client(transport, database, clock).get_repository(REPO_REF, RequestBudget())
    assert caught.value.code == "github_unsupported_response"
    assert len(transport.calls) == 1


def test_synthetic_empty_repository_is_unsupported(database: Database, clock: FakeClock) -> None:
    transport = FakeTransport(
        _static(json_response(409, load_bytes("synthetic/empty_repository_409.json")))
    )
    with pytest.raises(ApiError) as caught:
        _client(transport, database, clock).get_head_commit("o", "r", "main", RequestBudget())
    assert caught.value.code == "github_unsupported_response"


# --- Classification: the distinct cases --------------------------------------------


def test_rate_limit_from_headers_has_retry_after_from_reset(
    database: Database, clock: FakeClock
) -> None:
    reset = int(clock.now.timestamp()) + 90
    transport = FakeTransport(
        _static(
            json_response(
                403,
                {"message": "limit"},
                headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset)},
            )
        )
    )
    with pytest.raises(ApiError) as caught:
        _client(transport, database, clock).get_repository(REPO_REF, RequestBudget())
    assert caught.value.code == "github_rate_limited"
    assert caught.value.status == 503
    assert caught.value.retry_after == 90


def test_429_is_rate_limited_with_retry_after_seconds(database: Database, clock: FakeClock) -> None:
    transport = FakeTransport(
        _static(json_response(429, {"message": "slow down"}, headers={"retry-after": "60"}))
    )
    with pytest.raises(ApiError) as caught:
        _client(transport, database, clock).get_repository(REPO_REF, RequestBudget())
    assert caught.value.code == "github_rate_limited"
    assert caught.value.retry_after == 60


def test_403_without_rate_signal_is_permission_restriction_not_rate_limit(
    database: Database, clock: FakeClock
) -> None:
    transport = FakeTransport(_static(json_response(403, {"message": "Forbidden"})))
    with pytest.raises(ApiError) as caught:
        _client(transport, database, clock).get_repository(REPO_REF, RequestBudget())
    assert caught.value.code == "github_access_restricted"
    assert caught.value.status == 502
    assert caught.value.retry_after is None


def test_401_is_invalid_credentials_and_not_a_rate_limit(
    database: Database, clock: FakeClock
) -> None:
    transport = FakeTransport(_static(json_response(401, {"message": "Bad credentials"})))
    with pytest.raises(ApiError) as caught:
        _client(transport, database, clock).get_repository(REPO_REF, RequestBudget())
    assert caught.value.code == "github_credentials_invalid"
    assert caught.value.status == 502


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_final_upstream_failure_is_service_error(
    database: Database, clock: FakeClock, status: int
) -> None:
    transport = FakeTransport(_static(json_response(status, {"message": "boom"})))
    with pytest.raises(ApiError) as caught:
        _client(transport, database, clock).get_repository(REPO_REF, RequestBudget())
    assert caught.value.code == "github_service_error"
    assert caught.value.status == 502


def test_404_on_commit_lookup_means_no_commits(database: Database, clock: FakeClock) -> None:
    transport = FakeTransport(_static(json_response(404, {"message": "Not Found"})))
    with pytest.raises(ApiError) as caught:
        _client(transport, database, clock).get_head_commit("o", "r", "main", RequestBudget())
    assert caught.value.code == "github_unsupported_response"


@pytest.mark.parametrize(
    ("error", "code", "status"),
    [
        (TransportTimeout(), "github_timeout", 504),
        (TransportFailure(), "github_service_error", 502),
        (TransportTLSFailure(), "github_service_error", 502),
        (ResponseTooLarge(), "github_response_too_large", 502),
    ],
)
def test_transport_outcomes_map_to_stable_codes(
    database: Database, clock: FakeClock, error: BaseException, code: str, status: int
) -> None:
    transport = FakeTransport(_static(error))
    with pytest.raises(ApiError) as caught:
        _client(transport, database, clock).get_repository(REPO_REF, RequestBudget())
    assert caught.value.code == code
    assert caught.value.status == status


# --- Validation of successful responses --------------------------------------------


def _metadata_with(**changes: Any) -> bytes:
    body = _repo_body()
    body.update(changes)
    import json

    return json.dumps(body).encode()


@pytest.mark.parametrize(
    "bad_body",
    [
        b"not json at all",
        b"[1, 2, 3]",
        _metadata_with(id=True),
        _metadata_with(id="1495816505"),
        _metadata_with(owner={"login": "bad/owner"}),
        _metadata_with(owner={"login": ""}),
        _metadata_with(name="has space"),
        _metadata_with(name=".."),
        _metadata_with(default_branch=42),
        _metadata_with(stargazers_count=-1),
        _metadata_with(stargazers_count="5"),
        _metadata_with(archived="no"),
        _metadata_with(pushed_at=12),
    ],
)
def test_malformed_metadata_is_unsupported(
    database: Database, clock: FakeClock, bad_body: bytes
) -> None:
    transport = FakeTransport(_static(json_response(200, bad_body)))
    with pytest.raises(ApiError) as caught:
        _client(transport, database, clock).get_repository(REPO_REF, RequestBudget())
    assert caught.value.code == "github_unsupported_response"


def test_wrong_content_type_is_unsupported(database: Database, clock: FakeClock) -> None:
    transport = FakeTransport(
        _static(json_response(200, b"<html></html>", headers={"content-type": "text/html"}))
    )
    with pytest.raises(ApiError) as caught:
        _client(transport, database, clock).get_repository(REPO_REF, RequestBudget())
    assert caught.value.code == "github_unsupported_response"


def test_malformed_commit_identifier_is_unsupported(database: Database, clock: FakeClock) -> None:
    transport = FakeTransport(_static(json_response(200, {"sha": "not-a-commit"})))
    with pytest.raises(ApiError) as caught:
        _client(transport, database, clock).get_head_commit("o", "r", "main", RequestBudget())
    assert caught.value.code == "github_unsupported_response"


def test_tree_entries_are_validated(database: Database, clock: FakeClock) -> None:
    bad_entries = [
        {"tree": [{"path": "", "type": "blob", "sha": "a"}], "truncated": False},
        {"tree": [{"path": "x", "type": "symlink", "sha": "a"}], "truncated": False},
        {"tree": [{"path": "x", "type": "blob", "sha": "a", "size": -5}], "truncated": False},
        {"tree": "nope", "truncated": False},
        {"tree": [], "truncated": "yes"},
    ]
    for body in bad_entries:
        transport = FakeTransport(_static(json_response(200, body)))
        with pytest.raises(ApiError) as caught:
            _client(transport, database, clock).get_tree("o", "r", "a" * 40, RequestBudget())
        assert caught.value.code == "github_unsupported_response", body


def test_description_is_truncated_to_the_documented_length(
    database: Database, clock: FakeClock
) -> None:
    body = _repo_body()
    body["description"] = "d" * 2000
    transport = FakeTransport(_static(json_response(200, body)))
    metadata = _client(transport, database, clock).get_repository(REPO_REF, RequestBudget())
    assert metadata.description is not None and len(metadata.description) == 500


def test_tree_commit_identifier_must_be_hex(database: Database, clock: FakeClock) -> None:
    transport = FakeTransport(_static(json_response(200, {"tree": [], "truncated": False})))
    with pytest.raises(ValueError):
        _client(transport, database, clock).get_tree("o", "r", "../../etc", RequestBudget())
    assert transport.calls == []


# --- Caching -----------------------------------------------------------------------


def test_fresh_metadata_is_served_from_cache(database: Database, clock: FakeClock) -> None:
    transport = FakeTransport(
        _static(
            json_response(
                200, load_bytes("captured/repo_depwatch.json"), headers={"etag": 'W/"v1"'}
            )
        )
    )
    client = _client(transport, database, clock)
    client.get_repository(REPO_REF, RequestBudget())
    clock.advance(minutes=4)
    client.get_repository(REPO_REF, RequestBudget())
    assert len(transport.calls) == 1


def test_expired_metadata_is_revalidated_with_etag(database: Database, clock: FakeClock) -> None:
    responses = [
        json_response(200, load_bytes("captured/repo_depwatch.json"), headers={"etag": 'W/"v1"'}),
        json_response(304, None),
    ]
    transport = FakeTransport(lambda path, headers: responses.pop(0))
    client = _client(transport, database, clock)
    first = client.get_repository(REPO_REF, RequestBudget())
    clock.advance(minutes=6)
    second = client.get_repository(REPO_REF, RequestBudget())
    assert second == first
    assert transport.calls[1][1].get("If-None-Match") == 'W/"v1"'
    # The 304 refreshed the entry, so the next read within the TTL needs no request.
    clock.advance(minutes=1)
    client.get_repository(REPO_REF, RequestBudget())
    assert len(transport.calls) == 2


def test_expired_metadata_without_etag_is_fully_refetched(
    database: Database, clock: FakeClock
) -> None:
    transport = FakeTransport(
        _static(json_response(200, load_bytes("captured/repo_depwatch.json")))
    )
    client = _client(transport, database, clock)
    client.get_repository(REPO_REF, RequestBudget())
    clock.advance(minutes=6)
    client.get_repository(REPO_REF, RequestBudget())
    assert len(transport.calls) == 2
    assert "If-None-Match" not in transport.calls[1][1]


def test_error_responses_are_never_cached(database: Database, clock: FakeClock) -> None:
    responses = [
        json_response(404, {"message": "Not Found"}),
        json_response(200, load_bytes("captured/repo_depwatch.json")),
    ]
    transport = FakeTransport(lambda path, headers: responses.pop(0))
    client = _client(transport, database, clock)
    with pytest.raises(ApiError):
        client.get_repository(REPO_REF, RequestBudget())
    assert client.get_repository(REPO_REF, RequestBudget()).name == "DepWatch"
    assert len(transport.calls) == 2


def test_head_commit_is_never_cached(database: Database, clock: FakeClock) -> None:
    transport = FakeTransport(
        _static(json_response(200, load_bytes("captured/commit_depwatch_head.json")))
    )
    client = _client(transport, database, clock)
    client.get_head_commit("Mwesige256", "DepWatch", "main", RequestBudget())
    client.get_head_commit("Mwesige256", "DepWatch", "main", RequestBudget())
    assert len(transport.calls) == 2


def test_tree_is_cached_by_commit_for_its_ttl(database: Database, clock: FakeClock) -> None:
    transport = FakeTransport(
        _static(json_response(200, load_bytes("captured/tree_depwatch.json")))
    )
    client = _client(transport, database, clock)
    sha = "c" * 64
    client.get_tree("Mwesige256", "DepWatch", sha, RequestBudget())
    clock.advance(minutes=9)
    client.get_tree("Mwesige256", "DepWatch", sha, RequestBudget())
    assert len(transport.calls) == 1
    clock.advance(minutes=2)
    client.get_tree("Mwesige256", "DepWatch", sha, RequestBudget())
    assert len(transport.calls) == 2


def test_cache_key_is_case_insensitive_for_repository(database: Database, clock: FakeClock) -> None:
    transport = FakeTransport(
        _static(json_response(200, load_bytes("captured/repo_depwatch.json")))
    )
    client = _client(transport, database, clock)
    client.get_repository(RepoRef("Mwesige256", "DepWatch"), RequestBudget())
    client.get_repository(RepoRef("mwesige256", "depwatch"), RequestBudget())
    assert len(transport.calls) == 1
    assert METADATA_TTL == timedelta(minutes=5)


# --- Credentials ---------------------------------------------------------------------


def test_token_is_sent_only_as_authorization_header(database: Database, clock: FakeClock) -> None:
    transport = FakeTransport(
        _static(json_response(200, load_bytes("captured/repo_depwatch.json")))
    )
    _client(transport, database, clock, token=SECRET_TOKEN).get_repository(
        REPO_REF, RequestBudget()
    )
    _path, headers, _limit = transport.calls[0]
    assert headers["Authorization"] == f"Bearer {SECRET_TOKEN}"


def test_no_authorization_header_without_a_token(database: Database, clock: FakeClock) -> None:
    transport = FakeTransport(
        _static(json_response(200, load_bytes("captured/repo_depwatch.json")))
    )
    _client(transport, database, clock).get_repository(REPO_REF, RequestBudget())
    assert "Authorization" not in transport.calls[0][1]


@pytest.mark.parametrize(
    "fixture",
    [
        "synthetic/bad_credentials_401.json",
        "synthetic/rate_limited_403.json",
        "synthetic/access_restricted_403.json",
    ],
)
def test_token_never_appears_in_errors(database: Database, clock: FakeClock, fixture: str) -> None:
    transport = FakeTransport(_static(json_response(401, load_bytes(fixture))))
    with pytest.raises(ApiError) as caught:
        _client(transport, database, clock, token=SECRET_TOKEN).get_repository(
            REPO_REF, RequestBudget()
        )
    assert SECRET_TOKEN not in caught.value.message
    assert SECRET_TOKEN not in caught.value.code
    assert SECRET_TOKEN not in str(caught.value)
