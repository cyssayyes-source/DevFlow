"""Application-facing persistence capability for workspace protection."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from devflow.application.workspace_protection.models import (
    WorkspaceCheckpointPosition,
    WorkspaceProtectionCleanup,
    WorkspaceProtectionRollback,
)


@runtime_checkable
class ProtectionTransaction(Protocol):
    """Minimal transaction operations used by checkpoint persistence."""

    def execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> Any: ...

    def commit(self) -> None: ...


@runtime_checkable
class WorkspaceProtectionRepository(Protocol):
    """Checkpoint and rollback persistence operations required by the service."""

    def run(self, run_id: str) -> Any: ...

    def register_task(
        self, transaction: ProtectionTransaction, *, workspace_id: str, root_identity: str,
        run_id: str, created_at: str,
    ) -> bool: ...

    def record_error(self, transaction: ProtectionTransaction, run_id: str, code: str) -> None: ...

    def task_and_baseline(self, run_id: str) -> tuple[Any, Any]: ...

    def has_task(self, run_id: str) -> bool: ...

    def checkpoint_position(self, run_id: str, phase: str, call_id: str | None) -> WorkspaceCheckpointPosition: ...

    def insert_checkpoint(
        self, transaction: ProtectionTransaction, *, checkpoint_id: str, run_id: str, ordinal: int,
        phase: str, call_id: str | None, backend: str, revision: str | None, created_at: str,
        exclusions: dict[str, str], files: list[tuple[Any, ...]],
    ) -> None: ...

    def list_checkpoints(self, workspace_id: str, run_id: str | None, limit: int) -> tuple[Any, list[Any]]: ...

    def begin_cleanup(
        self, transaction: ProtectionTransaction, *, workspace_id: str, operation_id: str,
        retain_tasks: int,
    ) -> WorkspaceProtectionCleanup | None: ...

    def finish_maintenance(
        self, transaction: ProtectionTransaction, workspace_id: str, operation_id: str,
    ) -> None: ...

    def rollback_context(
        self, transaction: ProtectionTransaction, *, workspace_id: str, run_id: str,
        target_id: str, operation_id: str,
    ) -> WorkspaceProtectionRollback: ...

    def start_rollback(
        self, transaction: ProtectionTransaction, *, workspace_id: str, run_id: str,
        target_id: str, operation_id: str,
    ) -> None: ...

    def finish_rollback(
        self, transaction: ProtectionTransaction, *, workspace_id: str, operation_id: str,
        status: str, result: dict[str, Any],
    ) -> None: ...

    def rollback_steps(self, run_id: str, target_ordinal: int) -> list[Any]: ...

    def checkpoint_files(self, checkpoint_id: str) -> dict[str, dict[str, Any]]: ...

    def latest_files(self, run_id: str) -> dict[str, dict[str, Any]]: ...
