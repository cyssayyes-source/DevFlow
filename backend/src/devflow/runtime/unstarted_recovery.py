"""Bind unstarted Run takeover to the registered scheduler and storage fault gate."""

import sqlite3

from devflow.agent.documents.graph import encode_graph_document
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.application.recovery.takeover import UnstartedTakeover
from devflow.application.runs.ports import GraphIdentity
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import recovery
from devflow.runtime.scheduler import RunScheduler


class UnstartedRunRecovery:
    def __init__(self, scheduler: RunScheduler) -> None:
        if scheduler.owner is None:
            raise ValueError("Recovery requires the current registered backend owner")
        self.scheduler, self.database, self.owner = scheduler, scheduler.database, scheduler.owner
        self.takeover = UnstartedTakeover[SqliteUnitOfWork](
            transaction=self.database.transaction, store=recovery, owner=self.owner,
            clock=lambda: scheduler.clock(), require_ready=scheduler.require_ready,
            validate_identity=encode_graph_document,
        )

    async def recover(self, identity: GraphIdentity, *, expected_run_version: int, recovery_id: str) -> GraphIdentity:
        with self.scheduler.health.lifecycle.operation():
            try:
                return await self.takeover.recover(
                    identity, expected_run_version=expected_run_version, recovery_id=recovery_id,
                )
            except IdempotencyConflict:
                raise
            except (sqlite3.Error, OSError, StorageError):
                self.scheduler.health.storage_fault("RECOVERY_STORAGE_FAULT")
                raise
