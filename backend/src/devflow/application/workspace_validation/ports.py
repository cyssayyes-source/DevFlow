"""Validation policy capability used by authenticated settings adapters."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from devflow.application.common.ports import BusinessUnitOfWork
from devflow.application.runs.execution import SchedulerIdentity


@dataclass(frozen=True, slots=True)
class PolicyDocument:
    workspace_id: str
    version: int
    document: str
    sha256: str
    created_at: str


class PolicyLedger(Protocol):
    """Policy history and command receipts in the same caller-owned transaction."""

    @property
    def tx(self) -> BusinessUnitOfWork: ...

    def workspace_exists(self, workspace_id: str) -> bool: ...

    def current_version(self, workspace_id: str) -> int | None: ...

    def original(self, workspace_id: str, version: int) -> PolicyDocument | None: ...

    def insert(self, policy: PolicyDocument) -> None: ...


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
