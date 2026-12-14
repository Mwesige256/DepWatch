# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""The ``repositories`` table: one row per GitHub repository (M1)."""

from __future__ import annotations

from sqlalchemy import Boolean, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from depwatch.models.base import Base


class Repository(Base):
    __tablename__ = "repositories"
    __table_args__ = (
        # NOCASE collation on the columns makes this case-insensitive, matching GitHub.
        UniqueConstraint("owner", "name", name="uq_repositories_owner_name"),
        # GitHub's numeric ID survives renames, so it identifies a repository even
        # after its owner or name changes. Partial, because the column may be null.
        Index(
            "ux_repositories_github_repo_id",
            "github_repo_id",
            unique=True,
            sqlite_where=text("github_repo_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    github_repo_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    owner: Mapped[str] = mapped_column(String(39, collation="NOCASE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100, collation="NOCASE"), nullable=False)
    html_url: Mapped[str] = mapped_column(Text, nullable=False)
    default_branch: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    stars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_pushed_at: Mapped[str | None] = mapped_column(String(20), nullable=True)
    metadata_fetched_at: Mapped[str] = mapped_column(String(20), nullable=False)
