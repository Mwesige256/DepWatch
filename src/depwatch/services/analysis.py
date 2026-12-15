# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Analysis orchestration for M1: repository identity, reuse, and persistence.

M1 stores only repository metadata, the analyzed commit, and tree coverage. The
summary, scores, and registry or advisory data are returned as ``null`` with
coverage marked ``not_implemented`` (docs/API.md section 3.1.3).
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from depwatch.clock import Clock, format_timestamp, utc_now
from depwatch.database import Database
from depwatch.errors import ApiError
from depwatch.ids import new_analysis_id
from depwatch.integrations.github import GitHubClient, RepositoryMetadata, TreeListing
from depwatch.models import Analysis, Repository
from depwatch.security.outbound import RequestBudget
from depwatch.security.urls import parse_repo_url

MAX_PERSIST_ATTEMPTS = 3
_STORED_STATUSES = ("complete", "incomplete")
_NULL_SUMMARY_KEYS = (
    "manifests",
    "dependencies_total",
    "dependencies_direct",
    "dependencies_with_resolved_version",
    "outdated",
    "advisories_matched",
    "licenses_missing",
    "licenses_for_review",
)
_NULL_SCORE_KEYS = ("health", "security", "license")


class AnalysisService:
    def __init__(self, database: Database, github: GitHubClient, clock: Clock = utc_now) -> None:
        self._database = database
        self._github = github
        self._clock = clock

    def create(self, raw_url: object) -> tuple[dict[str, Any], bool]:
        """Analyze a repository. Returns the response body and whether it was reused."""
        ref = parse_repo_url(raw_url)
        budget = RequestBudget()
        metadata = self._github.get_repository(ref, budget)
        if metadata.default_branch is None:
            raise ApiError(
                502,
                "github_unsupported_response",
                "The repository has no default branch to analyze.",
            )
        commit_sha = self._github.get_head_commit(
            metadata.owner, metadata.name, metadata.default_branch, budget
        )

        # Reuse is checked before the tree is fetched, so a repeat request costs
        # only the metadata and commit lookups.
        reused = self._find_reusable(metadata, commit_sha)
        if reused is not None:
            return reused, True

        tree = self._github.get_tree(metadata.owner, metadata.name, commit_sha, budget)
        return self._persist(metadata, commit_sha, tree)

    def get(self, analysis_id: str) -> dict[str, Any] | None:
        """Return a stored analysis, or None when it does not exist. Makes no upstream calls."""
        with self._database.session() as session:
            analysis = session.get(Analysis, analysis_id)
            if analysis is None:
                return None
            return _view(analysis)

    def _find_reusable(
        self, metadata: RepositoryMetadata, commit_sha: str
    ) -> dict[str, Any] | None:
        # The lookup is read-only: a request that fails later must leave no record behind.
        with self._database.session() as session:
            repository = _find_repository(session, metadata)
            if repository is None:
                return None
            existing = self._find_analysis(session, repository.id, commit_sha)
            if existing is None:
                return None
            view = _view(existing)

        # A successful reuse refreshes the repository row (for example after a rename).
        # Best-effort: a concurrent insert of the same row is not a failure for a reuse.
        try:
            with self._database.session() as session:
                _upsert_repository(session, metadata, self._clock())
                session.commit()
        except IntegrityError:
            pass
        return view

    def _persist(
        self, metadata: RepositoryMetadata, commit_sha: str, tree: TreeListing
    ) -> tuple[dict[str, Any], bool]:
        """Store the analysis in one transaction, or return the stored one if it already exists."""
        for _attempt in range(MAX_PERSIST_ATTEMPTS):
            now = self._clock()
            try:
                with self._database.session() as session:
                    repository = _upsert_repository(session, metadata, now)
                    existing = self._find_analysis(session, repository.id, commit_sha)
                    if existing is not None:
                        session.commit()
                        return _view(existing), True

                    stamp = format_timestamp(now)
                    truncated = tree.truncated
                    analysis = Analysis(
                        id=new_analysis_id(),
                        repository_id=repository.id,
                        status="incomplete" if truncated else "complete",
                        commit_sha=commit_sha,
                        repository_json=json.dumps(
                            _repository_snapshot(metadata), sort_keys=True, separators=(",", ":")
                        ),
                        coverage_json=json.dumps(
                            _coverage(truncated), sort_keys=True, separators=(",", ":")
                        ),
                        created_at=stamp,
                        finished_at=stamp,
                    )
                    session.add(analysis)
                    session.commit()
                    return _view(analysis), False
            except IntegrityError:
                # A concurrent request inserted the repository or the same commit first.
                # Retry: the next attempt finds both and returns the stored analysis.
                continue
        raise RuntimeError("analysis persistence did not converge")

    def _find_analysis(
        self, session: Session, repository_id: int, commit_sha: str
    ) -> Analysis | None:
        return session.scalar(
            select(Analysis).where(
                Analysis.repository_id == repository_id,
                Analysis.commit_sha == commit_sha,
                Analysis.status.in_(_STORED_STATUSES),
            )
        )


def _find_repository(session: Session, metadata: RepositoryMetadata) -> Repository | None:
    """Read-only lookup, keyed by GitHub's numeric ID first.

    Keying by ID means a rename finds the existing row instead of a second one. A name
    held by a different repository ID is a conflict, not an overwrite.
    """
    by_id = session.scalar(
        select(Repository).where(Repository.github_repo_id == metadata.github_repo_id)
    )
    by_name = session.scalar(
        select(Repository).where(
            Repository.owner == metadata.owner, Repository.name == metadata.name
        )
    )
    if by_id is not None:
        if by_name is not None and by_name.id != by_id.id:
            raise _identity_conflict()
        return by_id
    if by_name is not None:
        if by_name.github_repo_id is not None and by_name.github_repo_id != metadata.github_repo_id:
            raise _identity_conflict()
        return by_name
    return None


def _upsert_repository(session: Session, metadata: RepositoryMetadata, now: datetime) -> Repository:
    """Create or update the repository row. Called only inside the persistence transaction."""
    row = _find_repository(session, metadata)
    if row is None:
        row = Repository(owner=metadata.owner, name=metadata.name, html_url=metadata.html_url)
        session.add(row)

    row.github_repo_id = metadata.github_repo_id
    row.owner = metadata.owner
    row.name = metadata.name
    row.html_url = metadata.html_url
    row.default_branch = metadata.default_branch
    row.description = metadata.description
    row.stars = metadata.stars
    row.archived = metadata.archived
    row.last_pushed_at = metadata.last_pushed_at
    row.metadata_fetched_at = format_timestamp(now)
    session.flush()
    return row


def _identity_conflict() -> ApiError:
    return ApiError(
        409,
        "repository_identity_conflict",
        "Another stored repository record uses this name. The conflict must be resolved before "
        "this repository can be analyzed again.",
    )


def _repository_snapshot(metadata: RepositoryMetadata) -> dict[str, Any]:
    return {
        "owner": metadata.owner,
        "name": metadata.name,
        "html_url": metadata.html_url,
        "default_branch": metadata.default_branch,
        "stars": metadata.stars,
        "archived": metadata.archived,
        "last_pushed_at": metadata.last_pushed_at,
    }


def _coverage(truncated: bool) -> dict[str, Any]:
    tree: dict[str, Any] = {"status": "complete"}
    if truncated:
        tree = {
            "status": "incomplete",
            "note": (
                "GitHub truncated the file tree; entries past the returned list were not inspected."
            ),
        }
    return {
        "github": {"status": "complete"},
        "tree": tree,
        "osv": {"status": "not_implemented", "note": "Planned for M4."},
        "npm": {"status": "not_implemented", "note": "Planned for M3."},
        "pypi": {"status": "not_implemented", "note": "Planned for M3."},
    }


def _view(analysis: Analysis) -> dict[str, Any]:
    """Build the response body from stored data only, so it never changes after storage."""
    snapshot = json.loads(analysis.repository_json)
    return {
        "id": analysis.id,
        "status": analysis.status,
        "created_at": analysis.created_at,
        "finished_at": analysis.finished_at,
        "repository": {
            "owner": snapshot["owner"],
            "name": snapshot["name"],
            "html_url": snapshot["html_url"],
            "default_branch": snapshot["default_branch"],
            "stars": snapshot["stars"],
            "archived": snapshot["archived"],
            "last_pushed_at": snapshot["last_pushed_at"],
        },
        "commit_sha": analysis.commit_sha,
        "summary": dict.fromkeys(_NULL_SUMMARY_KEYS),
        "scores": {kind: {"value": None, "explanation_url": None} for kind in _NULL_SCORE_KEYS},
        "coverage": json.loads(analysis.coverage_json),
        "links": {"self": f"/api/v1/analyses/{analysis.id}"},
        "error": None,
    }
