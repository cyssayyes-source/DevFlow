"""Retention orchestration for workspace checkpoint data."""

from __future__ import annotations

from uuid import uuid4

from devflow.workspaces.models import WorkspaceError

from devflow.application.workspace_protection.errors import protection_error
from devflow.application.workspace_protection.ports import (
    ProtectionObjectStore,
    ProtectionTransactionFactory,
    ShadowGitCheckpoints,
    WorkspaceProtectionRepository,
)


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
        operation = "cleanup_" + uuid4().hex
        with self.transactions.transaction() as tx:
            cleanup = self.repository.begin_cleanup(
                tx,
                workspace_id=workspace_id,
                operation_id=operation,
                retain_tasks=self.retain_tasks,
            )
            if cleanup is None:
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
