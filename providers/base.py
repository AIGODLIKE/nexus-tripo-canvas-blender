# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Abstract Tripo provider contract shared across OpenAPI v3 and future channels."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Sequence


class ServiceError(ValueError):
    """Structured error raised on Tripo HTTP/API/download failures."""

    def __init__(
        self,
        message: str,
        *,
        status: int = 0,
        code: int = 0,
        retry_after: float = 0.0,
        rate_limit_reset: float = 0.0,
    ) -> None:
        super().__init__(message)
        self.status = int(status)
        self.code = int(code)
        self.retry_after = float(retry_after)
        self.rate_limit_reset = float(rate_limit_reset)


class TripoProvider(ABC):
    """Channel-agnostic contract consumed by the DAG runner and graph validator."""

    region: str
    account_id: str

    @abstractmethod
    def get_balance(self) -> dict[str, float]:
        """Return {'balance': float, 'frozen': float}."""

    @abstractmethod
    def upload_file(self, path: Path | str) -> str:
        """Upload a local image or 3D model and return a file_token."""

    @abstractmethod
    def import_model(self, file_token_or_url: str) -> str:
        """Submit /models/import to normalize a local model and return task_id."""

    @abstractmethod
    def submit_task(self, endpoint: str, body: dict[str, Any]) -> str:
        """Submit an async generation/processing task and return task_id."""

    @abstractmethod
    def get_task(self, task_id: str) -> dict[str, Any]:
        """Query a single task's status and output."""

    @abstractmethod
    def list_tasks(
        self,
        task_ids: Sequence[str],
        *,
        max_retries: int | None = None,
        stop_event: Any = None,
    ) -> dict[str, Any]:
        """Batch-query task statuses and outputs; returns {'tasks': {...}, 'missed': [...]}."""

    @abstractmethod
    def download_file(self, url: str, dest_path: Path | str) -> Path:
        """Securely download an HTTPS output artifact to dest_path atomically."""
