"""Confirm the original pause generation after actual bounded execution finishes."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
import math
import sqlite3
from typing import Any, cast

from contracts.validation import validate
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import StorageError
from devflow.infrastructure.sqlite.repositories import run_control
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.validation import canonical_bytes


class RunPauseService:
    def __init__(self, scheduler: RunScheduler, *, coordinator: GraphCoordinator,
                 models: ModelGateway, tools: ReadOnlyToolGateway) -> None:
        if (coordinator._scheduler is not scheduler or models.scheduler is not scheduler
                or tools._scheduler is not scheduler):
            raise ValueError("Pause confirmation requires the actual shared execution owners")
        self.scheduler, self.database = scheduler, scheduler.database
        self.coordinator, self.models, self.tools = coordinator, models, tools

    def _run(self, tx: SqliteUnitOfWork, identity: GraphIdentity, generation: int) -> sqlite3.Row:
        self.scheduler.require_ready()
        row = run_control.execution_run(tx, identity.run_id)
        if row is None or (row["graph_thread_id"], row["execution_epoch"], row["worker_id"],
                            row["graph_version"], row["state_schema_version"]) != (
                identity.graph_thread_id, identity.execution_epoch, self.scheduler.worker_id,
                identity.graph_version, identity.state_schema_version):
            raise AdmissionDenied("EXECUTION_IDENTITY_CONFLICT")
        if row["pause_generation"] != generation:
            raise AdmissionDenied("PAUSE_GENERATION_CONFLICT")
        if (row["pause_status"] not in {"requested", "paused"}
                or row["status"] not in {"running", "waiting_approval", "waiting_input"}
                or row["cancel_requested_at"] is not None or row["stop_reason"] is not None):
            raise AdmissionDenied("PAUSE_CONFIRMATION_NOT_READY")
        return row

    def _prior(self, tx: SqliteUnitOfWork, run: sqlite3.Row, identity: GraphIdentity) -> dict[str, Any] | None:
        row = run_control.pause_confirmation(tx, identity.run_id, run["pause_generation"])
        if row is None:
            if run["pause_status"] == "paused":
                raise AdmissionDenied("PAUSE_EVIDENCE_REQUIRED")
            return None
        if (row["execution_epoch"] != identity.execution_epoch or row["worker_id"] != self.scheduler.worker_id
                or run["pause_status"] != "paused"):
            raise AdmissionDenied("PAUSE_EVIDENCE_CONFLICT")
        return {"run_id": identity.run_id, "pause_generation": run["pause_generation"], "pause_status": "paused",
                "run_version": row["run_version"], "paused_at": row["confirmed_at"]}

    def _evidence(self, tx: SqliteUnitOfWork, identity: GraphIdentity, run: sqlite3.Row) -> dict[str, Any]:
        if not run_control.has_workspace_claim(tx, run["workspace_id"], identity.run_id):
            raise AdmissionDenied("WORKSPACE_CLAIM_REQUIRED")
        facts = {"identity": asdict(identity), "worker_id": self.scheduler.worker_id,
                 "graph": self.coordinator.quiescence_check(tx, identity),
                 "models": self.models.quiescence_check(tx, identity),
                 "tools": self.tools.quiescence_check(tx, identity)}
        if run_control.has_unsettled_files(tx, identity.run_id):
            raise AdmissionDenied("PAUSE_FILE_UNSETTLED")
        if run_control.has_unsettled_processes(tx, identity.run_id):
            raise AdmissionDenied("PAUSE_PROCESS_UNSETTLED")
        if run_control.has_unsettled_budget(tx, identity.run_id):
            raise AdmissionDenied("PAUSE_BUDGET_UNSETTLED")
        if len(canonical_bytes(facts)) > 8 * 1024 * 1024:
            raise AdmissionDenied("PAUSE_EVIDENCE_TOO_LARGE")
        return facts

    async def confirm_pause(self, identity: GraphIdentity, *, expected_pause_generation: int,
                            timeout: float = 5.0) -> dict[str, Any]:
        with self.scheduler.health.lifecycle.operation():
            return await self._confirm_pause(identity, expected_pause_generation=expected_pause_generation, timeout=timeout)

    async def _confirm_pause(self, identity: GraphIdentity, *, expected_pause_generation: int,
                             timeout: float) -> dict[str, Any]:
        validate("api.schema.json", {"expected_pause_generation": expected_pause_generation}, "PauseRequest", version=2)
        if isinstance(timeout, bool) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Pause confirmation timeout must be in (0, 60]")
        try:
            with self.database.transaction() as tx:
                run = self._run(tx, identity, expected_pause_generation)
                prior = self._prior(tx, run, identity)
                if prior is not None:
                    return prior
            waits = [asyncio.create_task(owner.wait_quiescent(identity, timeout))
                     for owner in (self.coordinator, self.models, self.tools)]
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
            if not all(results):
                raise AdmissionDenied("PAUSE_QUIESCENCE_UNVERIFIED")
            with self.database.transaction() as tx:
                run = self._run(tx, identity, expected_pause_generation)
                prior = self._prior(tx, run, identity)
                if prior is not None:
                    return prior
                evidence, now = self._evidence(tx, identity, run), utc_timestamp(self.scheduler.clock())
                activity = self.scheduler.activity_for(tx, identity)
                if activity is not None:
                    activity.close_pause(tx, identity, evidence)
                run_control.confirm_pause(
                    tx, identity.run_id, expected_pause_generation, identity.execution_epoch,
                    self.scheduler.worker_id, run["version"] + 1, canonical_bytes(evidence).decode(), now,
                )
                self.scheduler.require_ready()
                tx.commit()
                return {"run_id": identity.run_id, "pause_generation": expected_pause_generation, "pause_status": "paused",
                        "run_version": run["version"] + 1, "paused_at": now}
        except (StorageError, sqlite3.DatabaseError):
            if self.scheduler.health.snapshot().status != "storage_fault":
                self.scheduler.health.storage_fault("PAUSE_STORAGE_UNAVAILABLE")
            self.coordinator.signal_stop(identity)
            self.models.signal_stop(identity)
            self.tools.signal_stop(identity)
            raise
