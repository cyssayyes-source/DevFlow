"""Validation policy capability used by authenticated settings adapters."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from devflow.application.runs.execution import SchedulerIdentity


class WorkspaceValidationPolicyPort(Protocol):
    @property
    def database(self) -> object: ...

    @property
    def scheduler(self) -> SchedulerIdentity: ...

    @property
    def store(self) -> object: ...

    def owns_artifacts(self, directory: Path) -> bool: ...

    def parse_scope(self, value: dict[str, Any]) -> Any: ...

    def configure(
        self, workspace_id: str, scopes: tuple[Any, ...], *, expected_version: int | None, idempotency_key: str
    ) -> Any: ...

    def current(self, workspace_id: str) -> Any | None: ...

    def record_document(self, record: object) -> bytes: ...
