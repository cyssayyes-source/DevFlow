"""Validation policy capability used by authenticated settings adapters."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from devflow.application.common.health import HealthCapability


class ValidationLease(Protocol):
    @property
    def directory(self) -> Path: ...

    def require_held(self) -> None: ...


class ValidationScheduler(Protocol):
    @property
    def health(self) -> HealthCapability: ...

    @property
    def lease(self) -> ValidationLease: ...

    def require_ready(self) -> None: ...


class ValidationArtifactRegistry(Protocol):
    @property
    def database(self) -> object: ...


class ValidationArtifactStore(Protocol):
    @property
    def registry(self) -> ValidationArtifactRegistry: ...

    @property
    def root(self) -> Path: ...


class WorkspaceValidationPolicyPort(Protocol):
    @property
    def database(self) -> object: ...

    @property
    def scheduler(self) -> ValidationScheduler: ...

    @property
    def store(self) -> ValidationArtifactStore: ...

    def parse_scope(self, value: dict[str, Any]) -> Any: ...

    def configure(
        self, workspace_id: str, scopes: tuple[Any, ...], *, expected_version: int | None, idempotency_key: str
    ) -> Any: ...

    def current(self, workspace_id: str) -> Any | None: ...

    def record_document(self, record: object) -> bytes: ...
