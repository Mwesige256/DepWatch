# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""End-to-end analysis endpoints: real GitHub client and storage, scripted upstream.

The upstream is replaced with a FakeTransport that answers from the recorded
DepWatch fixtures, or from synthetic overrides where the real case cannot be recorded.
"""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest
from fakes import FakeClock, FakeTransport, json_response, load_bytes, load_json
from flask import Flask
from flask.testing import FlaskClient

from depwatch.api.analyses import CLOCK_EXTENSION, GITHUB_EXTENSION
from depwatch.cache import CacheStore
from depwatch.config import Config
from depwatch.database import DATABASE_EXTENSION
from depwatch.integrations.github import GitHubClient
from depwatch.models import Analysis, Repository
from depwatch.services.analysis import AnalysisService

RENAMED_TREE_SHA = "e" * 64
REPO_URL = "https://github.com/Mwesige256/DepWatch"
SECRET_TOKEN = "ghp_api_SECRET_do_not_leak_456"


class Upstream:
    """Answers GitHub REST paths from fixtures, with per-test overrides."""

    def __init__(self) -> None:
        self.repo: dict[str, Any] = copy.deepcopy(load_json("captured/repo_depwatch.json"))
        self.commit: dict[str, Any] = copy.deepcopy(load_json("captured/commit_depwatch_head.json"))
        self.tree: dict[str, Any] = copy.deepcopy(load_json("captured/tree_depwatch.json"))
        self.overrides: dict[str, Any] = {}

    def handle(self, path: str, headers: Any) -> Any:
        lowered = path.lower()
        if "/git/trees/" in lowered:
            return self.overrides.get("tree") or json_response(200, self.tree)
        if "/commits/" in lowered:
            return self.overrides.get("commit") or json_response(200, self.commit)
        if lowered.count("/") == 3:
            return self.overrides.get("metadata") or json_response(200, self.repo)
        raise AssertionError(f"unexpected upstream request: {path}")


@pytest.fixture
def upstream() -> Upstream:
    return Upstream()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def transport(upstream: Upstream) -> FakeTransport:
    return FakeTransport(upstream.handle)


@pytest.fixture
def api_app(app: Flask, transport: FakeTransport, clock: FakeClock) -> Flask:
    database = app.extensions[DATABASE_EXTENSION]
    app.extensions[CLOCK_EXTENSION] = clock
    app.extensions[GITHUB_EXTENSION] = GitHubClient(
        transport, CacheStore(database), token=None, clock=clock
    )
    return app


@pytest.fixture
def api(api_app: Flask) -> FlaskClient:
    return api_app.test_client()


def _rows(app: Flask, model: type) -> int:
    with app.extensions[DATABASE_EXTENSION].session() as session:
        return len(session.query(model).all())


def _post(api: FlaskClient, url: str = REPO_URL):
    return api.post("/api/v1/analyses", json={"repo_url": url})


# --- Contract ----------------------------------------------------------------------


def test_create_returns_200_with_the_contract_shape(api: FlaskClient) -> None:
    response = _post(api)
    assert response.status_code == 200
    body = response.get_json()
    assert set(body) == {
        "id",
        "status",
        "reused",
        "created_at",
        "finished_at",
        "repository",
        "commit_sha",
        "summary",
        "scores",
        "coverage",
        "links",
        "error",
    }
    assert body["status"] == "complete"
    assert body["reused"] is False
    assert body["error"] is None
    assert body["repository"] == {
        "owner": "Mwesige256",
        "name": "DepWatch",
        "html_url": "https://github.com/Mwesige256/DepWatch",
        "default_branch": "main",
        "stars": 0,
        "archived": False,
        "last_pushed_at": load_json("captured/repo_depwatch.json")["pushed_at"],
    }
    assert len(body["commit_sha"]) == 64
    assert body["links"] == {"self": f"/api/v1/analyses/{body['id']}"}


def test_identifier_is_an_opaque_uuidv7(api: FlaskClient) -> None:
    import uuid

    body = _post(api).get_json()
    parsed = uuid.UUID(body["id"])
    assert parsed.version == 7
    assert body["id"] == str(parsed)


def test_summary_and_scores_are_null_and_coverage_says_not_implemented(api: FlaskClient) -> None:
    body = _post(api).get_json()
    assert all(value is None for value in body["summary"].values())
    assert set(body["summary"]) == {
        "manifests",
        "dependencies_total",
        "dependencies_direct",
        "dependencies_with_resolved_version",
        "outdated",
        "advisories_matched",
        "licenses_missing",
        "licenses_for_review",
    }
    assert all(s == {"value": None, "explanation_url": None} for s in body["scores"].values())
    assert body["coverage"]["github"] == {"status": "complete"}
    assert body["coverage"]["tree"] == {"status": "complete"}
    for source in ("osv", "npm", "pypi"):
        assert body["coverage"][source]["status"] == "not_implemented"


def test_repeat_request_is_reused_without_fetching_the_tree(
    api: FlaskClient, transport: FakeTransport
) -> None:
    first = _post(api).get_json()
    tree_calls = sum("/git/trees/" in path for path in transport.paths())
    second = _post(api)
    assert second.status_code == 200
    body = second.get_json()
    assert body["id"] == first["id"]
    assert body["reused"] is True
    assert sum("/git/trees/" in path for path in transport.paths()) == tree_calls
    assert _rows(api.application, Analysis) == 1


def test_get_returns_the_stored_analysis_without_upstream_calls(
    api: FlaskClient, transport: FakeTransport
) -> None:
    created = _post(api).get_json()
    calls_before = len(transport.calls)
    fetched = api.get(f"/api/v1/analyses/{created['id']}")
    assert fetched.status_code == 200
    assert len(transport.calls) == calls_before
    body = fetched.get_json()
    assert "reused" not in body
    created.pop("reused")
    assert body == created


def test_get_unknown_or_malformed_identifiers_are_not_found(api: FlaskClient) -> None:
    for identifier in ("an_01J0000000000000000000000000", "not-a-uuid", "0" * 36):
        response = api.get(f"/api/v1/analyses/{identifier}")
        assert response.status_code == 404
        assert response.get_json()["error"]["code"] == "analysis_not_found"


# --- Input validation ----------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/Mwesige256/DepWatch",
        "https://user@github.com/Mwesige256/DepWatch",
        "https://169.254.169.254/latest/meta-data",
        "https://github.com/Mwesige256/DepWatch?x=1",
        "https://github.com/Mwesige256/%44epWatch",
    ],
)
def test_invalid_urls_are_rejected_before_any_upstream_call(
    api: FlaskClient, transport: FakeTransport, url: str
) -> None:
    response = _post(api, url)
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "invalid_repo_url"
    assert transport.calls == []
    assert _rows(api.application, Analysis) == 0


def test_overlong_url_is_rejected_before_any_upstream_call(
    api: FlaskClient, transport: FakeTransport
) -> None:
    response = _post(api, "https://github.com/o/" + "n" * 200)
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "invalid_repo_url"
    assert transport.calls == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {"data": "repo_url=https://github.com/o/r", "content_type": "text/plain"},
        {"data": "not json", "content_type": "application/json"},
        {"json": ["https://github.com/o/r"]},
        {"json": {}},
        {"json": {"repo_url": "https://github.com/o/r", "extra": True}},
        {"json": {"repo_url": 42}},
        {"json": {"repo_url": None}},
    ],
)
def test_malformed_bodies_are_invalid_requests(
    api: FlaskClient, transport: FakeTransport, kwargs: dict[str, Any]
) -> None:
    response = api.post("/api/v1/analyses", **kwargs)
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "invalid_request"
    assert transport.calls == []


# --- Upstream outcomes ---------------------------------------------------------------


def test_missing_repository_is_not_found_and_stores_nothing(
    api: FlaskClient, upstream: Upstream
) -> None:
    upstream.overrides["metadata"] = json_response(404, load_bytes("synthetic/not_found_404.json"))
    response = _post(api)
    assert response.status_code == 404
    assert response.get_json()["error"]["code"] == "repo_not_found"
    assert _rows(api.application, Analysis) == 0


def test_rate_limit_returns_503_with_retry_after(
    api: FlaskClient, upstream: Upstream, clock: FakeClock
) -> None:
    reset = int(clock.now.timestamp()) + 45
    upstream.overrides["metadata"] = json_response(
        403,
        load_bytes("synthetic/rate_limited_403.json"),
        headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset)},
    )
    response = _post(api)
    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "github_rate_limited"
    assert response.headers["Retry-After"] == "45"
    assert _rows(api.application, Analysis) == 0


def test_invalid_credentials_are_reported_distinctly(api: FlaskClient, upstream: Upstream) -> None:
    upstream.overrides["metadata"] = json_response(
        401, load_bytes("synthetic/bad_credentials_401.json")
    )
    response = _post(api)
    assert response.status_code == 502
    assert response.get_json()["error"]["code"] == "github_credentials_invalid"
    assert _rows(api.application, Analysis) == 0


def test_permission_restriction_is_reported_distinctly(
    api: FlaskClient, upstream: Upstream
) -> None:
    upstream.overrides["metadata"] = json_response(
        403, load_bytes("synthetic/access_restricted_403.json")
    )
    response = _post(api)
    assert response.status_code == 502
    assert response.get_json()["error"]["code"] == "github_access_restricted"
    assert _rows(api.application, Analysis) == 0


def test_upstream_failure_is_reported_as_service_error(
    api: FlaskClient, upstream: Upstream
) -> None:
    upstream.overrides["metadata"] = json_response(500, {"message": "internal"})
    response = _post(api)
    assert response.status_code == 502
    assert response.get_json()["error"]["code"] == "github_service_error"


def test_empty_repository_is_unsupported_and_skips_the_commit_lookup(
    api: FlaskClient, upstream: Upstream, transport: FakeTransport
) -> None:
    upstream.repo["default_branch"] = None
    response = _post(api)
    assert response.status_code == 502
    assert response.get_json()["error"]["code"] == "github_unsupported_response"
    assert not any("/commits/" in path for path in transport.paths())
    assert _rows(api.application, Analysis) == 0


def test_truncated_tree_is_stored_and_reported_as_incomplete(
    api: FlaskClient, upstream: Upstream
) -> None:
    upstream.overrides["tree"] = json_response(200, load_bytes("synthetic/truncated_tree.json"))
    body = _post(api).get_json()
    assert body["status"] == "incomplete"
    assert body["coverage"]["tree"]["status"] == "incomplete"
    assert "truncated" in body["coverage"]["tree"]["note"]

    reused = _post(api).get_json()
    assert reused["status"] == "incomplete"
    assert reused["reused"] is True


def test_truncated_tree_is_never_reported_complete(api: FlaskClient, upstream: Upstream) -> None:
    upstream.overrides["tree"] = json_response(200, load_bytes("synthetic/truncated_tree.json"))
    body = _post(api).get_json()
    assert body["status"] != "complete"
    assert body["coverage"]["tree"]["status"] != "complete"


def test_failed_requests_leave_no_analysis_behind(api: FlaskClient, upstream: Upstream) -> None:
    failures = [
        json_response(404, {"message": "Not Found"}),
        json_response(401, {"message": "Bad credentials"}),
        json_response(500, {"message": "boom"}),
    ]
    for failure in failures:
        upstream.overrides["metadata"] = failure
        assert _post(api).status_code >= 400
    assert _rows(api.application, Analysis) == 0


def test_stored_analysis_is_not_changed_by_a_later_metadata_change(
    api: FlaskClient, upstream: Upstream
) -> None:
    first = _post(api).get_json()
    upstream.repo["stargazers_count"] = 9999
    upstream.repo["archived"] = True
    stored = api.get(f"/api/v1/analyses/{first['id']}").get_json()
    assert stored["repository"]["stars"] == 0
    assert stored["repository"]["archived"] is False


# --- Renames and repository identity -------------------------------------------------


def test_rename_updates_the_single_repository_row_without_a_duplicate(
    api: FlaskClient, upstream: Upstream
) -> None:
    first = _post(api).get_json()
    upstream.repo["name"] = "DepWatch-Renamed"
    upstream.repo["html_url"] = "https://github.com/Mwesige256/DepWatch-Renamed"
    renamed = _post(api, "https://github.com/Mwesige256/DepWatch-Renamed")
    assert renamed.status_code == 200
    body = renamed.get_json()
    # A reused analysis is immutable: it keeps the name it was stored under.
    assert body["repository"]["name"] == "DepWatch"
    assert body["reused"] is True
    assert body["id"] == first["id"]

    app = api.application
    with app.extensions[DATABASE_EXTENSION].session() as session:
        rows = session.query(Repository).all()
        assert len(rows) == 1
        assert rows[0].name == "DepWatch-Renamed"
        assert rows[0].github_repo_id == 1495816505


def test_stored_analysis_after_rename_keeps_the_name_it_was_made_under(
    api: FlaskClient, upstream: Upstream
) -> None:
    first = _post(api).get_json()
    upstream.repo["name"] = "DepWatch-Renamed"
    _post(api, "https://github.com/Mwesige256/DepWatch-Renamed")
    stored = api.get(f"/api/v1/analyses/{first['id']}").get_json()
    assert stored["repository"]["name"] == "DepWatch"


def test_new_commit_after_rename_adds_an_analysis_to_the_same_repository(
    api: FlaskClient, upstream: Upstream
) -> None:
    _post(api)
    upstream.repo["name"] = "DepWatch-Renamed"
    upstream.commit["sha"] = RENAMED_TREE_SHA
    _post(api, "https://github.com/Mwesige256/DepWatch-Renamed")
    assert _rows(api.application, Repository) == 1
    assert _rows(api.application, Analysis) == 2


def test_name_held_by_another_repository_is_a_conflict_not_an_overwrite(
    api: FlaskClient, app: Flask
) -> None:
    database = app.extensions[DATABASE_EXTENSION]
    with database.session() as session:
        session.add(
            Repository(
                github_repo_id=999,
                owner="Mwesige256",
                name="DepWatch",
                html_url="https://github.com/Mwesige256/DepWatch",
                archived=False,
                metadata_fetched_at="2026-12-14T11:00:00Z",
            )
        )
        session.commit()
    response = _post(api)
    assert response.status_code == 409
    assert response.get_json()["error"]["code"] == "repository_identity_conflict"
    assert _rows(app, Analysis) == 0
    with database.session() as session:
        row = session.query(Repository).one()
        assert row.github_repo_id == 999


# --- Concurrency -------------------------------------------------------------------


def test_concurrent_insert_of_the_same_commit_returns_the_stored_analysis(
    api: FlaskClient, app: Flask, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _post(api).get_json()

    # Simulate a request that checked for reuse before a concurrent request stored the
    # same commit: skip the early reuse check, and hide the stored row from the first
    # lookup inside the persistence transaction. The insert then violates the partial
    # unique index, and the retry must return the stored analysis.
    monkeypatch.setattr(AnalysisService, "_find_reusable", lambda self, metadata, sha: None)
    original = AnalysisService._find_analysis
    calls = {"count": 0}

    def hide_first_lookup(self, session, repository_id, commit_sha):
        calls["count"] += 1
        if calls["count"] == 1:
            return None
        return original(self, session, repository_id, commit_sha)

    monkeypatch.setattr(AnalysisService, "_find_analysis", hide_first_lookup)
    response = _post(api)
    assert response.status_code == 200
    body = response.get_json()
    assert body["id"] == first["id"]
    assert body["reused"] is True
    assert calls["count"] == 2
    assert _rows(app, Analysis) == 1


def test_persistence_gives_up_after_bounded_attempts(
    api: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _post(api)  # store one analysis for the commit
    # Hide the stored row from every lookup, so each insert conflicts on the partial
    # unique index. The service must stop after its bounded attempts, not loop forever.
    monkeypatch.setattr(AnalysisService, "_find_reusable", lambda self, metadata, sha: None)
    monkeypatch.setattr(AnalysisService, "_find_analysis", lambda self, s, r, c: None)
    response = _post(api)
    assert response.status_code == 500
    assert response.get_json()["error"]["code"] == "internal_error"
    assert _rows(api.application, Analysis) == 1


# --- Secrets -------------------------------------------------------------------------


def test_token_is_sent_upstream_but_never_returned_to_clients(
    api_app: Flask, transport: FakeTransport, clock: FakeClock
) -> None:
    api_app.extensions[GITHUB_EXTENSION] = GitHubClient(
        transport,
        CacheStore(api_app.extensions[DATABASE_EXTENSION]),
        token=SECRET_TOKEN,
        clock=clock,
    )
    client = api_app.test_client()
    created = _post(client)
    stored = client.get(f"/api/v1/analyses/{created.get_json()['id']}")
    for response in (created, stored):
        assert SECRET_TOKEN.encode() not in response.data
    assert all(
        headers.get("Authorization") == f"Bearer {SECRET_TOKEN}"
        for _path, headers, _limit in transport.calls
    )


def test_config_repr_does_not_reveal_the_token() -> None:
    config = Config(env="testing", github_token=SECRET_TOKEN)
    assert SECRET_TOKEN not in repr(config)
    assert config.github_token == SECRET_TOKEN


def test_json_bodies_round_trip_as_utf8(api: FlaskClient) -> None:
    response = _post(api)
    assert response.mimetype == "application/json"
    json.loads(response.data.decode("utf-8"))


# --- Review regressions (PR #8) ----------------------------------------------------


def test_failure_after_metadata_leaves_no_repository_record(
    api: FlaskClient, app: Flask, upstream: Upstream
) -> None:
    # Metadata and the head commit succeed; the tree lookup then fails. A failed
    # request must not leave a repository row behind (docs/API.md section 3.1.2).
    upstream.overrides["tree"] = json_response(401, {"message": "Bad credentials"})
    response = _post(api)
    assert response.status_code == 502
    assert response.get_json()["error"]["code"] == "github_credentials_invalid"
    assert _rows(app, Repository) == 0
    assert _rows(app, Analysis) == 0


def test_failure_at_commit_lookup_leaves_no_repository_record(
    api: FlaskClient, app: Flask, upstream: Upstream
) -> None:
    upstream.overrides["commit"] = json_response(
        403, {"message": "Resource not accessible by integration"}
    )
    response = _post(api)
    assert response.status_code == 502
    assert response.get_json()["error"]["code"] == "github_access_restricted"
    assert _rows(app, Repository) == 0


def test_concurrent_first_insert_of_the_repository_returns_the_stored_analysis(
    api: FlaskClient, app: Flask, monkeypatch: pytest.MonkeyPatch
) -> None:
    from depwatch.services import analysis as analysis_module

    first = _post(api).get_json()

    # Skip the early reuse check, and make the first repository lookup inside the
    # persistence transaction miss the row. The insert then violates the repository
    # unique constraints. That must be retried, not surfaced as a 500.
    monkeypatch.setattr(AnalysisService, "_find_reusable", lambda self, metadata, sha: None)
    original = analysis_module._find_repository
    calls = {"count": 0}

    def hide_first_lookup(session, metadata):
        calls["count"] += 1
        if calls["count"] == 1:
            return None
        return original(session, metadata)

    monkeypatch.setattr(analysis_module, "_find_repository", hide_first_lookup)
    response = _post(api)
    assert response.status_code == 200
    body = response.get_json()
    assert body["id"] == first["id"]
    assert body["reused"] is True
    assert _rows(app, Repository) == 1
    assert _rows(app, Analysis) == 1
