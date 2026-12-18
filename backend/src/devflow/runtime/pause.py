"""Confirm the original pause generation after actual bounded execution finishes."""

from __future__ import annotations

import asyncio
import sqlite3
from typing import Any, cast

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import ModelGateway
from devflow.application.runs.pause import PauseConfirmation, QuiescenceEvidence
from devflow.application.runs.ports import GraphIdentity
from devflow.application.common.errors import StorageError
from devflow.infrastructure.sqlite.repositories import run_control
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.validation import canonical_bytes


class RunPauseService:
    def __init__(
        self,
        scheduler: RunScheduler,
        *,
        coordinator: GraphCoordinator,
        models: ModelGateway,
        tools: ReadOnlyToolGateway,
    ) -> None:
        if (
            coordinator.scheduler is not scheduler
            or models.scheduler is not scheduler
            or tools.scheduler is not scheduler
        ):
            raise ValueError("Pause confirmation requires the actual shared execution owners")
        self.scheduler, self.database = scheduler, scheduler.database
        self.coordinator, self.models, self.tools = coordinator, models, tools

    def _collect(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> QuiescenceEvidence:
        return {
            "graph": self.coordinator.quiescence_check(tx, identity),
            "models": self.models.quiescence_check(tx, identity),
            "tools": self.tools.quiescence_check(tx, identity),
        }

    def _close_activity(self, tx: SqliteUnitOfWork, identity: GraphIdentity, evidence: dict[str, Any]) -> None:
        activity = self.scheduler.activity_for(tx, identity)
        if activity is not None:
            activity.close_pause(tx, identity, evidence)

    async def _wait_quiescent(self, identity: GraphIdentity, timeout: float) -> bool:
        waits = [
            asyncio.create_task(owner.wait_quiescent(identity, timeout))
            for owner in (self.coordinator, self.models, self.tools)
        ]
        try:
            done, _ = await asyncio.wait(waits, return_when=asyncio.FIRST_EXCEPTION)
            errors = [task.exception() for task in done if not task.cancelled() and task.exception() is not None]
            fault = next((error for error in errors if isinstance(error, (StorageError, sqlite3.DatabaseError))), None)
            if fault is not None:
                self.scheduler.health.storage_fault("PAUSE_STORAGE_UNAVAILABLE")
                raise fault
            if errors:
                raise cast(BaseException, errors[0])
            results = [task.result() for task in waits]
        finally:
            for task in waits:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*waits, return_exceptions=True)
        return all(results)

    async def confirm_pause(
        self, identity: GraphIdentity, *, expected_pause_generation: int, timeout: float = 5.0
    ) -> dict[str, Any]:
        with self.scheduler.health.lifecycle.operation():
            confirmation = PauseConfirmation[SqliteUnitOfWork](
                store=run_control,
                transaction=self.database.transaction,
                worker_id=self.scheduler.worker_id,
                clock=lambda: self.scheduler.clock(),
                require_ready=self.scheduler.require_ready,
                wait_quiescent=self._wait_quiescent,
                collect=self._collect,
                encode=canonical_bytes,
                close_activity=self._close_activity,
            )
            try:
                return await confirmation.confirm(
                    identity,
                    expected_pause_generation=expected_pause_generation,
                    timeout=timeout,
                )
            except (StorageError, sqlite3.DatabaseError):
                if self.scheduler.health.snapshot().status != "storage_fault":
                    self.scheduler.health.storage_fault("PAUSE_STORAGE_UNAVAILABLE")
                self.coordinator.signal_stop(identity)
                self.models.signal_stop(identity)
                self.tools.signal_stop(identity)
                raise
