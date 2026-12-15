# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""The ``analyses`` table. M1 writes only ``complete`` and ``incomplete`` rows."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from depwatch.models.base import Base


class Analysis(Base):
    __tablename__ = "analyses"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'complete', 'incomplete', 'failed')",
            name="ck_analyses_status",
        ),
        CheckConstraint("length(commit_sha) IN (40, 64)", name="ck_analyses_commit_sha_length"),
        Index("ix_analyses_repository_created", "repository_id", "created_at"),
        Index("ix_analyses_status", "status"),
        # Idempotent reuse: at most one stored analysis per repository and commit.
        Index(
            "ux_analyses_repository_commit_stored",
            "repository_id",
            "commit_sha",
            unique=True,
            sqlite_where=text("status IN ('complete', 'incomplete')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    repository_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    # Snapshot of the repository fields as they were when the analysis ran, so that
    # a stored analysis stays immutable when the repository row later changes.
    repository_json: Mapped[str] = mapped_column(Text, nullable=False)
    coverage_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(String(20), nullable=False)
    started_at: Mapped[str | None] = mapped_column(String(20), nullable=True)
    finished_at: Mapped[str] = mapped_column(String(20), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    health_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    security_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    license_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    score_explanation_json: Mapped[str | None] = mapped_column(Text, nullable=True)
