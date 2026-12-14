# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Declarative base shared by all ORM models."""

from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class for DepWatch ORM models."""
