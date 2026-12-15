# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Admission control for analysis requests (N-4): saturation, refusal, and recovery."""

from __future__ import annotations

import threading
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient

from depwatch.api.analyses import GITHUB_EXTENSION
from depwatch.app import create_app
from depwatch.config import Config, ConfigError
from depwatch.database import DATABASE_EXTENSION
from depwatch.errors import ApiError
from depwatch.models import Analysis, Repository
from depwatch.services.capacity import CAPACITY_EXTENSION, AnalysisCapacity


class Failing:
    """Stands in for GitHub: every call fails, and each call is counted."""

    def __init__(self) -> None:
        self.calls = 0

    def __getattr__(self, name: str) -> Any:
        def call(*args: Any, **kwargs: Any) -> None:
            self.calls += 1
            raise ApiError(502, "github_service_error", "Upstream failed.")

        return call


@pytest.fixture
def limited(db_path: Path) -> Flask:
    config = Config(
        env="testing",
        database_url=f"sqlite:///{db_path}",
        log_level="WARNING",
        max_concurrent_analyses=1,
    )
    application = create_app(config)
    application.config["TESTING"] = True
    application.extensions[GITHUB_EXTENSION] = Failing()
    yield application
    application.extensions[DATABASE_EXTENSION].dispose()


def _post(client: FlaskClient) -> Any:
    return client.post("/api/v1/analyses", json={"repo_url": "https://github.com/o/r"})


def _stored_counts(app: Flask) -> tuple[int, int]:
    session = app.extensions[DATABASE_EXTENSION].session()
    try:
        return session.query(Analysis).count(), session.query(Repository).count()
    finally:
        session.close()


def test_saturated_request_is_refused_before_any_work(limited: Flask) -> None:
    client = limited.test_client()
    github: Failing = limited.extensions[GITHUB_EXTENSION]
    with limited.extensions[CAPACITY_EXTENSION].admit():
        response = _post(client)
    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "analysis_capacity"
    assert response.headers["Retry-After"] == "1"
    assert github.calls == 0
    assert _stored_counts(limited) == (0, 0)


def test_refusal_message_does_not_echo_the_request(limited: Flask) -> None:
    client = limited.test_client()
    with limited.extensions[CAPACITY_EXTENSION].admit():
        response = client.post("/api/v1/analyses", json={"repo_url": "https://github.com/o/r"})
    assert "github.com" not in response.get_data(as_text=True)


def test_slot_is_released_after_a_failed_admitted_request(limited: Flask) -> None:
    client = limited.test_client()
    first = _post(client)
    assert first.status_code == 502  # admitted, then GitHub failed
    second = _post(client)
    assert second.status_code == 502  # not 503: the slot came back
    assert _stored_counts(limited) == (0, 0)  # failed requests are not persisted


def test_capacity_recovers_once_the_holder_releases(limited: Flask) -> None:
    client = limited.test_client()
    capacity = limited.extensions[CAPACITY_EXTENSION]
    with capacity.admit():
        assert _post(client).status_code == 503
    assert _post(client).status_code == 502


def test_the_limit_counts_all_concurrent_holders(db_path: Path) -> None:
    config = Config(
        env="testing",
        database_url=f"sqlite:///{db_path}",
        log_level="WARNING",
        max_concurrent_analyses=2,
    )
    application = create_app(config)
    application.extensions[GITHUB_EXTENSION] = Failing()
    try:
        capacity = application.extensions[CAPACITY_EXTENSION]
        client = application.test_client()
        with ExitStack() as held:
            held.enter_context(capacity.admit())
            held.enter_context(capacity.admit())
            assert _post(client).status_code == 503
        assert _post(client).status_code == 502
    finally:
        application.extensions[DATABASE_EXTENSION].dispose()


def test_reads_are_not_limited_by_saturation(limited: Flask) -> None:
    client = limited.test_client()
    with limited.extensions[CAPACITY_EXTENSION].admit():
        response = client.get("/api/v1/analyses/not-a-valid-id")
    assert response.status_code == 404


def test_invalid_requests_do_not_take_a_slot(limited: Flask) -> None:
    client = limited.test_client()
    response = client.post("/api/v1/analyses", json={"repo_url": 5})
    assert response.status_code == 400
    # The slot is still free, so a valid request is admitted (and fails upstream).
    assert _post(client).status_code == 502


def test_threads_never_exceed_the_limit() -> None:
    capacity = AnalysisCapacity(3)
    inside = 0
    peak = 0
    refused = 0
    guard = threading.Lock()

    def worker() -> None:
        nonlocal inside, peak, refused
        try:
            with capacity.admit():
                with guard:
                    inside += 1
                    peak = max(peak, inside)
                time.sleep(0.02)
                with guard:
                    inside -= 1
        except ApiError:
            with guard:
                refused += 1

    threads = [threading.Thread(target=worker) for _ in range(30)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert peak <= 3
    assert refused > 0
    assert inside == 0
    # After the burst, the pool is whole again.
    with ExitStack() as all_slots:
        for _ in range(3):
            all_slots.enter_context(capacity.admit())


@pytest.mark.parametrize("limit", [0, 65])
def test_analysis_capacity_out_of_range_is_rejected(limit: int) -> None:
    with pytest.raises(ValueError):
        AnalysisCapacity(limit)


def test_config_default_and_validation(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'x.db'}"
    assert Config(database_url=url).max_concurrent_analyses == 4
    assert Config.from_env({"DEPWATCH_MAX_CONCURRENT_ANALYSES": "8"}).max_concurrent_analyses == 8
    for bad in ("0", "65", "many"):
        with pytest.raises(ConfigError):
            Config.from_env({"DEPWATCH_MAX_CONCURRENT_ANALYSES": bad})


def test_threaded_http_burst_is_bounded_refused_cleanly_and_recovers(db_path: Path) -> None:
    """Real HTTP server with concurrent clients. Admission must hold under contention."""
    import json
    import urllib.error
    import urllib.request

    from werkzeug.serving import make_server

    class Slow:
        def __init__(self) -> None:
            self.lock = threading.Lock()
            self.inside = 0
            self.peak = 0
            self.calls = 0

        def __getattr__(self, name: str) -> Any:
            def call(*args: Any, **kwargs: Any) -> None:
                with self.lock:
                    self.calls += 1
                    self.inside += 1
                    self.peak = max(self.peak, self.inside)
                try:
                    time.sleep(0.3)
                    raise ApiError(502, "github_service_error", "Upstream failed.")
                finally:
                    with self.lock:
                        self.inside -= 1

            return call

    config = Config(
        env="testing",
        database_url=f"sqlite:///{db_path}",
        log_level="ERROR",
        max_concurrent_analyses=2,
    )
    application = create_app(config)
    upstream = Slow()
    application.extensions[GITHUB_EXTENSION] = upstream
    server = make_server("127.0.0.1", 0, application, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"

    def post(index: int) -> tuple[int, str | None, str | None]:
        body = json.dumps({"repo_url": f"https://github.com/o/r{index}"}).encode()
        request = urllib.request.Request(
            base + "/api/v1/analyses",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, None, None
        except urllib.error.HTTPError as error:
            payload = json.loads(error.read() or b"{}")
            return error.code, error.headers.get("Retry-After"), payload["error"]["code"]

    try:
        results: list[tuple[int, str | None, str | None]] = [(0, None, None)] * 10
        threads = [
            threading.Thread(target=lambda i=i: results.__setitem__(i, post(i))) for i in range(10)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        admitted = [r for r in results if r[0] == 502]
        refused = [r for r in results if r[0] == 503]
        assert len(admitted) + len(refused) == 10
        assert len(admitted) == 2  # exactly the limit ran upstream at the same time
        assert all(r[2] == "analysis_capacity" and r[1] == "1" for r in refused)
        assert upstream.peak <= 2 and upstream.calls == 2
        assert _stored_counts(application) == (0, 0)  # nothing from refused or failed work
        assert application.extensions[CAPACITY_EXTENSION]._slots._value == 2  # all released

        # Recovery: a fresh burst is admitted again.
        assert post(100)[0] == 502
    finally:
        server.shutdown()
        application.extensions[DATABASE_EXTENSION].dispose()
