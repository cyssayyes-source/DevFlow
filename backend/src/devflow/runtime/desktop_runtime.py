"""Desktop lifecycle facts from actual stores and the process owner."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from datetime import datetime, timezone
import json
from threading import RLock
from typing import TYPE_CHECKING
from uuid import uuid4

from devflow.api.desktop import ActiveRun, DrainFacts, ShutdownEvidence, StartupEvidence
from devflow.infrastructure.sqlite.repositories.messages import MessageRepository
from devflow.infrastructure.sqlite.repositories import backend_lifecycle, graph_segments, model_steps, runs, tools
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.health import HealthGate
from devflow.application.common.errors import StorageError
from devflow.application.runs.queued_cancellation import try_cancel_queued
from devflow.infrastructure.sqlite.repositories.run_cancellation import SqliteQueuedCancellationLedger
from devflow.infrastructure.sqlite.repositories.events import append_run_event
from devflow.application.common.time import utc_timestamp

if TYPE_CHECKING:
    from devflow.runtime.execution_shutdown import ExecutionShutdown


class DesktopLifecycle:
    """Composition-owned lifecycle, with no authority derived from client facts.

    Started Runs can terminate only through their original execution owner.
    Without that binding only never-dispatched queued Runs can terminate here.
    """

    def __init__(self, database: SqliteDatabase, health: HealthGate, lease: DataDirectoryLease,
                 stop_local: Callable[[], Awaitable[DrainFacts]], *, instance_id: str,
                 execution: ExecutionShutdown | None = None) -> None:
        if execution is not None and (execution.database is not database or execution.health is not health
                                      or execution.lease is not lease):
            raise ValueError("Desktop shutdown requires the original execution and storage owners")
        self.database, self.health, self.lease = database, health, lease
        self._execution = execution
        self._stop_local = stop_local
        self._instance_id = instance_id
        self._loop = asyncio.get_running_loop()
        self._lock = RLock()
        self._initialized = False
        self._shutdown_id: str | None = None
        self._shutdown_task: asyncio.Task[None] | None = None
        self._close_task: asyncio.Task[None] | None = None
        self._closed_facts: DrainFacts | None = None
        self._drain = DrainFacts(False, False, False, False, False, False, False)
        self._evidence: tuple[str, ...] = ()

    def reconcile(self) -> None:
        with self.health.lifecycle.operation():
            self._reconcile()

    def bind_execution(self, execution: ExecutionShutdown) -> None:
        """Bind once after reconcile and before publishing the desktop listener."""
        if asyncio.get_running_loop() is not self._loop:
            raise ValueError("Desktop execution must use the original loop")
        with self._lock, self.health.lifecycle.operation():
            if (not self._initialized or self._execution is not None or self._shutdown_id is not None
                    or execution.database is not self.database or execution.health is not self.health
                    or execution.lease is not self.lease or execution.owner.has_handles
                    or execution.owner.has_control_tasks or execution.owner.closed):
                raise ValueError("Desktop execution must bind the original idle composition once")
            execution.owner.require_original()
            self._execution = execution

    @property
    def execution(self) -> ExecutionShutdown | None:
        """Return the bound execution owner for trusted API identity checks."""
        with self._lock:
            return self._execution

    def _reconcile(self) -> None:
        revision = self.health.begin_reconcile()
        now = utc_timestamp(datetime.now(timezone.utc))
        with self.database.transaction() as tx:
            self.lease.require_held()
            if not backend_lifecycle.database_integrity_ok(tx):
                raise StorageError("Business database integrity check failed")
            rows = runs.active_runs(tx)
            for row in rows:
                has_claim = runs.has_workspace_claim_for_run(tx, row["id"])
                if row["status"] == "queued" and not has_claim and row["execution_epoch"] == 0:
                    continue
                if row["status"] == "queued":
                    raise StorageError("Queued Run has inconsistent execution ownership")
                if row["status"] != "recovery_required":
                    if row["status"] != "recovering":
                        runs.mark_recovering(tx, row["id"])
                        append_run_event(tx, row["id"], "run.status_changed", {"from": row["status"], "to": "recovering"}, now)
                    runs.mark_recovery_required(tx, row["id"], "RESTART_REQUIRES_EXECUTION_RECONCILIATION")
                    append_run_event(tx, row["id"], "run.status_changed", {"from": "recovering", "to": "recovery_required"}, now)
            backend_lifecycle.insert_evidence(
                tx, "startup_" + uuid4().hex, self._instance_id, None, "startup",
                json.dumps({"health_revision": revision, "examined_runs": [row["id"] for row in rows]}), now,
            )
            tx.commit()
        with self._lock:
            if not self.health.finish_reconcile(revision):
                raise StorageError("Startup health changed during reconciliation")
            self._initialized = True

    def startup_evidence(self) -> StartupEvidence:
        self.lease.require_held()
        with self._lock:
            return StartupEvidence(self.health.snapshot().revision, True,
                                   self._initialized, self._initialized, self._initialized)

    def request_shutdown(self, request_id: str) -> None:
        with self.health.lifecycle.operation():
            self._request_shutdown(request_id)

    def _request_shutdown(self, request_id: str) -> None:
        with self._lock:
            if self._shutdown_id is not None:
                if self._shutdown_id != request_id:
                    raise StorageError("Shutdown request identity changed")
            self._shutdown_id = request_id
        self.health.hold("desktop_shutdown")
        self.health.lifecycle.schedule(self._loop, self._start_shutdown)

    def _start_shutdown(self) -> None:
        with self._lock:
            if self._evidence and all(asdict(self._drain).values()):
                return
        if self._shutdown_task is None or self._shutdown_task.done():
            self._shutdown_task = self.health.lifecycle.spawn(self._shutdown)

    def _cancel_intents(self) -> None:
        now = utc_timestamp(datetime.now(timezone.utc))
        messages = MessageRepository(self.database)
        with self.database.transaction() as tx:
            self.lease.require_held()
            queued = SqliteQueuedCancellationLedger(tx, messages)
            for row in runs.active_runs(tx):
                if try_cancel_queued(queued, row, now) is not None:
                    continue
                target = "cancelling"
                if row["status"] == target and row["cancel_requested_at"] is not None:
                    continue
                runs.request_cancellation(tx, row["id"], now)
                if row["status"] != target:
                    append_run_event(tx, row["id"], "run.status_changed", {"from": row["status"], "to": target}, now)
            tx.commit()

    async def _shutdown(self) -> None:
        if self._execution is not None:
            try:
                assert self._shutdown_id is not None
                if not await self._execution.finish(self._shutdown_id):
                    return
                await self._close_execution()
            except Exception:
                if self.health.snapshot().status != "storage_fault":
                    self.health.storage_fault("SHUTDOWN_EXECUTION_UNVERIFIED")
            return
        # Stop local activity even when persisting the cancellation intent fails.
        intents_saved = False
        try:
            await asyncio.to_thread(self._cancel_intents)
            intents_saved = True
        except Exception:
            self.health.storage_fault("SHUTDOWN_INTENT_NOT_DURABLE")
        try:
            facts = await self._stop_local()
            if not intents_saved:
                return
            await asyncio.to_thread(self._record_shutdown, facts)
        except Exception:
            self.health.storage_fault("SHUTDOWN_DRAIN_UNVERIFIED")

    async def _close_execution(self) -> None:
        async def close() -> None:
            if self._closed_facts is None:
                facts = await self._stop_local()
                if not all(value is True for value in asdict(facts).values()):
                    raise StorageError("SHUTDOWN_DRAIN_UNVERIFIED")
                self._closed_facts = facts
            await asyncio.to_thread(self._record_shutdown, self._closed_facts)

        if (self._close_task is None or (self._close_task.done()
                and (self._close_task.cancelled() or self._close_task.exception() is not None))):
            self._close_task = self.health.lifecycle.spawn(close)
        task = self._close_task
        cancelled = False
        while True:
            try:
                await asyncio.shield(task)
                break
            except asyncio.CancelledError:
                if task.cancelled():
                    raise
                cancelled = True
        if cancelled:
            raise asyncio.CancelledError

    def _record_shutdown(self, facts: DrainFacts) -> None:
        evidence_id = "shutdown_" + uuid4().hex
        with self.database.transaction() as tx:
            self.lease.require_held()
            unresolved = (
                graph_segments.has_unretired_segments(tx)
                or model_steps.has_unretired_attempts_anywhere(tx)
                or tools.has_unsettled_calls(tx)
            )
            active = runs.has_active_runs(tx)
            facts = DrainFacts(facts.graph_writers_stopped, facts.model_requests_stopped, facts.processes_stopped,
                               facts.reservations_settled and not unresolved and not active,
                               facts.business_flushed, facts.checkpoint_flushed, facts.artifacts_flushed)
            backend_lifecycle.insert_evidence(
                tx, evidence_id, self._instance_id, self._shutdown_id, "shutdown",
                json.dumps(asdict(facts)), utc_timestamp(datetime.now(timezone.utc)),
            )
            tx.commit()
        with self._lock:
            self._drain, self._evidence = facts, (evidence_id,)

    def shutdown_evidence(self, request_id: str) -> ShutdownEvidence:
        self.lease.require_held()
        with self.database.snapshot() as connection:
            rows = runs.active_run_summaries(connection)
        with self._lock:
            return ShutdownEvidence(request_id, tuple(ActiveRun(*row) for row in rows), self._drain, self._evidence)

    async def wait_shutdown(self) -> None:
        await asyncio.sleep(0)
        if self._shutdown_task is not None:
            await asyncio.shield(self._shutdown_task)
