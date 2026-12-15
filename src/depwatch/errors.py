# Copyright 2026 The DepWatch Authors
# SPDX-License-Identifier: Apache-2.0
"""Expected failures that carry a stable code and HTTP status to the API layer."""

from __future__ import annotations


class ApiError(Exception):
    """A failure with a stable, machine-readable code.

    ``message`` is safe to show to clients. It must never contain upstream
    response bodies, tokens, or exception text.
    """

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        retry_after: int | None = None,
    ) -> None:
        # Pass only the code to Exception so that str(error) cannot echo a message
        # that was written for clients.
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after
