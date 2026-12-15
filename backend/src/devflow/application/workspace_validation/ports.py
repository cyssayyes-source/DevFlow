"""Validation policy capability used by authenticated settings adapters."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from devflow.application.common.health import HealthCapability


class ValidationLease(Protocol):
    directory: Path

    def require_held(self) -> None: ...


class ValidationScheduler(Protocol):
    health: HealthCapability
    lease: ValidationLease

    def require_ready(self) -> None: ...


class ValidationArtifactRegistry(Protocol):
    database: object


class ValidationArtifactStore(Protocol):
    registry: ValidationArtifactRegistry
    root: Path


class WorkspaceValidationPolicyPort(Protocol):
    database: object
    scheduler: ValidationScheduler
    store: ValidationArtifactStore

    def parse_scope(self, value: dict[str, Any]) -> Any: ...

    def configure(self, workspace_id: str, scopes: tuple[Any, ...], *,
                  expected_version: int | None, idempotency_key: str) -> Any: ...

    def current(self, workspace_id: str) -> Any | None: ...

    def record_document(self, record: object) -> bytes: ...
