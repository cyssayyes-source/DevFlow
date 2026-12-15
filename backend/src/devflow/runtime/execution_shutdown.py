"""Desktop cancellation and cleanup through the original retained execution owner."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

import asyncio
from dataclasses import asdict
from hashlib import sha256
import math
import sqlite3
from typing import Any

from contracts.validation import loads
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.execution_owner import AgentExecutionOwner
from devflow.runtime.graph_retirement import UNRETIRED_GRAPH_SEGMENTS
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.queued_cancellation import cancel_never_started_in, never_started_in
from devflow.runtime.runs import RunCreationError
from devflow.infrastructure.sqlite.repositories.events import append_run_event
from devflow.application.common.time import utc_timestamp
from devflow.tools.validation import canonical_bytes


_ACTIVE = "status NOT IN ('succeeded','failed','cancelled')"


class ExecutionShutdown:
    """Retain shutdown work across passive timeout/cancellation; never reopen starts.

    Local retirement is necessary but does not settle an unknown effect or take
    over another backend. Stores and the data-directory lease remain caller-owned.
    """

    def __init__(self, owner: AgentExecutionOwner) -> None:
        owner._require_loop()
        self.owner = owner
        self.database, self.health, self.lease = owner.scheduler.database, owner.scheduler.health, owner.scheduler.lease
        self._loop = asyncio.get_running_loop()
        self._request_id: str | None = None
        self._task: asyncio.Task[bool] | None = None
        self.cancellation = RunCancellationService(owner.scheduler, owner.store, coordinator=owner.coordinator,
            models=owner.models, tools=owner.tools, projection_policy=owner._policy)
        self.health.lifecycle.register_execution_owner(self)

    def capture_idle(self) -> None:
        if (self._task is not None and not self._task.done()) or any(
                not task.done() for task in self.cancellation.settlement_tasks()):
            raise AdmissionDenied("CAPTURE_EXECUTION_SHUTDOWN_BUSY")

    async def stop(self, request_id: str, *, timeout: float = 5.0) -> bool:
        if asyncio.get_running_loop() is not self._loop:
            raise AdmissionDenied("EXECUTION_OWNER_LOOP_CONFLICT")
        if type(request_id) is not str or not 1 <= len(request_id) <= 128:
            raise ValueError("A bounded shutdown request identity is required")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Shutdown timeout must be in (0, 60]")
        with self.health.lifecycle.operation():
            if self._request_id is not None and self._request_id != request_id:
                raise AdmissionDenied("SHUTDOWN_REQUEST_IDENTITY_CHANGED")
            self._request_id = request_id
            self.health.hold("desktop_shutdown")
            if self._task is None or (self._task.done() and not self._succeeded()):
                self._task = self.health.lifecycle.spawn(lambda: self._stop(request_id, float(timeout)))
            try:
                async with asyncio.timeout(timeout):
                    return await asyncio.shield(self._task)
            except TimeoutError:
                return False

    def _succeeded(self) -> bool:
        assert self._task is not None and self._task.done()
        return not self._task.cancelled() and self._task.exception() is None and self._task.result()

    def _pending(self) -> set[asyncio.Task[Any]]:
        tasks: set[asyncio.Task[Any] | None] = {
            self._task, self.owner._cleanup, self.owner._process_close, *self.owner.models._tasks,
            *self.owner.tools._tasks, *self.owner.coordinator._cleanup,
            *self.cancellation.settlement_tasks(), *self.owner._control_tasks,
        }
        for handle in tuple(self.owner._handles.values()):
            driver = handle.driver
            if driver is not None:
                tasks.update((driver._task, driver._turn_task, driver._cleanup,
                    driver.supervisor._task, driver.supervisor._cleanup, driver.supervisor._settlement))
                tasks.update(driver.cancellation.settlement_tasks())
                tasks.update(driver.failure.settlement_tasks())
        return {task for task in tasks if task is not None and not task.done()}

    async def finish(self, request_id: str) -> bool:
        """Follow retained work after a passive timeout, without retrying unknown effects."""
        idle_retry = False
        while not await self.stop(request_id):
            pending = self._pending()
            if pending:
                idle_retry = False
                await asyncio.wait(pending, timeout=5, return_when=asyncio.FIRST_COMPLETED)
            elif idle_retry:
                return False
            else:
                # Cleanup may have completed just after the preceding drain timed out.
                idle_retry = True
        return True

    @staticmethod
    async def _join(tasks: set[asyncio.Task[Any]], timeout: float) -> bool:
        pending = {task for task in tasks if not task.done()}
        if pending:
            _, pending = await asyncio.wait(pending, timeout=timeout)
        for task in tasks:
            if task.done() and not task.cancelled():
                error = task.exception()
                if (isinstance(error, (StorageError, sqlite3.DatabaseError, ArtifactError))
                        and not isinstance(error, (RunCreationError, IdempotencyConflict))):
                    raise error
        return not pending

    def _command(self, tx: SqliteUnitOfWork, identity: GraphIdentity, request_id: str, version: int) -> str:
        key = "desktop_exit_" + sha256(canonical_bytes([request_id, asdict(identity)])).hexdigest()
        prior = tx.execute("SELECT response_body,response_status FROM command_receipts WHERE scope=? "
            "AND idempotency_key=?", ("cancel:" + identity.run_id, key)).fetchone()
        if prior is not None:
            try:
                response = loads(prior["response_body"])
                if (not isinstance(response, dict) or set(response) != {
                        "identity", "command_id", "run_id", "status", "run_version"}
                        or canonical_bytes(response["identity"]) != canonical_bytes(asdict(identity))
                        or response["command_id"] != key or response["run_id"] != identity.run_id
                        or response["status"] != "cancelling" or prior["response_status"] != 202
                        or type(response["run_version"]) is not int or response["run_version"] <= 1):
                    raise ValueError("Original shutdown cancellation differs")
                version = response["run_version"] - 1
            except (ValueError, TypeError, KeyError) as error:
                raise StorageError("SHUTDOWN_CANCELLATION_RECEIPT_CORRUPT") from error
        self.cancellation.request_cancel_in(tx, identity, expected_run_version=version, idempotency_key=key)
        return key

    def _intents(self, request_id: str) -> dict[GraphIdentity, str]:
        commands = {}
        with self.database.transaction() as tx:
            self.lease.require_held()
            assert self.owner.scheduler.owner is not None
            self.owner.scheduler.owner.require_current(tx)
            now = utc_timestamp(self.owner.scheduler.clock())
            for row in tx.execute(f"SELECT * FROM runs WHERE {_ACTIVE} ORDER BY id").fetchall():
                if never_started_in(tx, row):
                    cancel_never_started_in(tx, row, now=now, messages=self.cancellation.messages)
                    continue
                handle = self.owner._handles.get(row["id"])
                if handle is not None:
                    commands[handle.identity] = self._command(tx, handle.identity, request_id, row["version"])
                elif row["status"] != "cancelling" or row["cancel_requested_at"] is None:
                    # Persist the requested control, without inventing an owner or retirement.
                    tx.execute("UPDATE runs SET status='cancelling',cancel_requested_at=coalesce(cancel_requested_at,?),"
                        "version=version+1 WHERE id=?", (now, row["id"]))
                    if row["status"] != "cancelling":
                        append_run_event(tx, row["id"], "run.status_changed", {"from": row["status"], "to": "cancelling"}, now)
            tx.commit()
        return commands

    async def _stop(self, request_id: str, timeout: float) -> bool:
        expires = self._loop.time() + timeout
        def remaining() -> float:
            return max(0.001, expires - self._loop.time())
        try:
            self.owner.stop_all()
            try:
                commands = self._intents(request_id)
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                if self.health.snapshot().status != "storage_fault":
                    self.health.storage_fault("SHUTDOWN_EXECUTION_STORAGE_UNAVAILABLE")
                try:
                    await self.owner.stop_and_drain(timeout=remaining())
                except Exception:
                    pass
                raise
            await self.owner.stop_and_drain(timeout=remaining())
            if not await self._join(set(self.owner._control_tasks), remaining()):
                return False
            # An already admitted confirmation can commit after the first scan.
            commands.update(self._intents(request_id))
            # Planned waits need cancellation dispositions before full retirement.
            tasks: set[asyncio.Task[Any]] = {task for handle in tuple(self.owner._handles.values()) if handle.driver is not None
                for task in (handle.driver._task, handle.driver._turn_task, handle.driver.supervisor._task)
                if task is not None}
            if not await self._join(tasks, remaining()):
                return False
            # A cancelled outer turn can leave its shielded settlement alive.
            tasks = {task for handle in tuple(self.owner._handles.values()) if handle.driver is not None
                for service in (handle.driver.cancellation, handle.driver.failure)
                for task in service.settlement_tasks()}
            tasks.update(self.cancellation.settlement_tasks())
            if not await self._join(tasks, remaining()):
                return False
            for identity, command in commands.items():
                with self.database.snapshot() as connection:
                    row = connection.execute(f"SELECT 1 FROM runs WHERE id=? AND {_ACTIVE}", (identity.run_id,)).fetchone()
                if row is None:
                    continue
                await self.cancellation.settle_cancel(identity, command_id=command, timeout=remaining())
            if not await self.owner.stop_and_drain(timeout=remaining()):
                return False
            with self.database.snapshot() as connection:
                queries = (
                    f"SELECT 1 FROM runs WHERE {_ACTIVE}",
                    "SELECT 1 FROM workspace_claims",
                    UNRETIRED_GRAPH_SEGMENTS,
                    "SELECT 1 FROM model_attempts WHERE local_retirement_ref IS NULL",
                    "SELECT 1 FROM tool_calls WHERE status IN ('planned','started','unknown')",
                    "SELECT 1 FROM process_plans p JOIN tool_calls c ON c.id=p.call_id "
                    "LEFT JOIN process_results r USING(call_id) WHERE c.reservation_id IS NOT NULL "
                    "AND (r.call_id IS NULL OR r.disposed<>1 OR r.outcome='unknown')",
                    "SELECT 1 FROM file_changes WHERE status IN ('planned','started','unknown')",
                    "SELECT 1 FROM budget_accounts WHERE reserved_tokens<>0 OR reserved_seconds<>0",
                    "SELECT 1 FROM active_time_intervals WHERE status='open'",
                )
                return all(connection.execute(query + " LIMIT 1").fetchone() is None for query in queries)
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            if self.health.snapshot().status != "storage_fault":
                self.health.storage_fault("SHUTDOWN_EXECUTION_STORAGE_UNAVAILABLE")
            raise
        except AdmissionDenied:
            return False
