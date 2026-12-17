"""Retention orchestration for workspace checkpoint data."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from devflow.workspaces.models import WorkspaceError

from devflow.application.workspace_protection.errors import protection_error
from devflow.application.workspace_protection.ports import (
    ProtectionObjectStore,
    ProtectionTransactionFactory,
    ShadowGitCheckpoints,
    WorkspaceProtectionRepository,
)


def require_separate_cache(root: Path, cache: Path) -> None:
    if cache.is_relative_to(root) or root.is_relative_to(cache):
        raise protection_error("PROTECTION_STORE_OVERLAP")


def require_checkpoint_capacity(phase: str, ordinal: int, limit: int) -> None:
    """Admit new writes only with space for after, terminal and one rollback.

    Already dispatched writes from older versions still need their after and
    terminal evidence even when there is no longer room for a rollback.
    """
    reserve = {"before": 3, "after": 1}.get(phase, 0)
    if ordinal + reserve >= limit:
        raise protection_error("PROTECTION_CHECKPOINT_LIMIT")


class WorkspaceProtectionRetention:
    def __init__(
        self,
        transactions: ProtectionTransactionFactory,
        objects: ProtectionObjectStore,
        shadow_git: ShadowGitCheckpoints,
        repository: WorkspaceProtectionRepository,
        *,
        retain_tasks: int,
    ) -> None:
        self.transactions = transactions
        self.objects = objects
        self.shadow_git = shadow_git
        self.repository = repository
        self.retain_tasks = retain_tasks

    def prune(self, workspace_id: str) -> None:
        """Retire completed task history only while holding its maintenance claim."""
        self._prune(workspace_id, "cleanup_" + uuid4().hex, None)

    def cleanup(self, workspace_id: str, root_identity: str, operation: str) -> dict[str, str]:
        self._prune(workspace_id, operation, root_identity)
        return {"workspace_id": workspace_id, "operation_id": operation, "status": "completed"}

    def _prune(self, workspace_id: str, operation: str, root_identity: str | None) -> None:
        with self.transactions.transaction() as tx:
            registered, canonical_root, previous = self.repository.cleanup_context(tx, workspace_id, operation)
            if registered is None or canonical_root is None:
                raise protection_error("WORKSPACE_NOT_FOUND")
            require_separate_cache(Path(canonical_root), self.objects.root)
            if root_identity is not None:
                if registered != root_identity:
                    raise protection_error("WORKSPACE_IDENTITY_CHANGED")
                if previous is not None:
                    if previous["workspace_id"] != workspace_id:
                        raise protection_error("PROTECTION_OPERATION_CONFLICT")
                    if previous["status"] == "completed":
                        return
                    raise protection_error(previous["error_code"] or "WORKSPACE_BUSY")
            cleanup = self.repository.begin_cleanup(
                tx,
                workspace_id=workspace_id,
                operation_id=operation,
                retain_tasks=self.retain_tasks,
            )
            if cleanup is None:
                if root_identity is not None:
                    raise protection_error("WORKSPACE_BUSY")
                return
            tx.commit()
        failure: str | None = "PROTECTION_CLEANUP_FAILED"
        try:
            directory = self.objects.directory(workspace_id)
            self.shadow_git.prune_revisions(directory, list(cleanup.revisions))
            self.objects.prune_unreferenced(directory, cleanup.referenced_objects)
            failure = None
        except WorkspaceError as error:
            failure = error.code
            raise
        except OSError as error:
            raise protection_error("PROTECTION_CLEANUP_FAILED") from error
        finally:
            with self.transactions.transaction() as tx:
                self.repository.finish_maintenance(tx, workspace_id, operation, failure)
                tx.commit()
