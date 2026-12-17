"""Owned periodic budget checks and failure wakeups for one actual Run identity."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
import math
import sqlite3
from typing import Any

from devflow.runtime.activity import RunActivityService
from devflow.runtime.failure import RunFailureService
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import StorageError
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits


class SupervisorUpdateHold:
    """Live local evidence that this exact watcher's writes are suspended."""

    def __init__(self, supervisor: RunSupervisor, token: object, maintenance_owner: str) -> None:
        self._supervisor, self._token, self._owner = supervisor, token, maintenance_owner

    def require_held(self) -> None:
        self._supervisor._require_update_hold(self._token, self._owner)


class RunSupervisor:
    """One retained task; cancellation of a passive waiter never removes it.

    This supervises actual owners but does not schedule graphs or grant recovery.
    Explicit teardown stops and drains the originals without declaring a terminal
    Run. A failed drain keeps their tasks and claim available for a later retry.
    """

    def __init__(self, activity: RunActivityService, failure: RunFailureService,
                 identity: GraphIdentity, *, flush_interval: float = 0.25,
                 drain_timeout: float = 5.0) -> None:
        if (failure.scheduler is not activity.scheduler or failure.coordinator is not activity.coordinator
                or failure.models is not activity.models or failure.tools is not activity.tools
                or activity.scheduler.activity is not activity):
            raise ValueError("Supervisor requires the exact original activity and execution owners")
        if (type(flush_interval) not in (int, float) or not math.isfinite(flush_interval)
                or not 0.01 <= flush_interval <= 1 or type(drain_timeout) not in (int, float)
                or not math.isfinite(drain_timeout) or not 0 < drain_timeout <= 60):
            raise ValueError("Supervisor timing must be bounded")
        self.activity, self.failure, self.identity = activity, failure, identity
        self._flush, self._drain_timeout = float(flush_interval), float(drain_timeout)
        self._task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake = asyncio.Event()
        self._notify_callback = self._notify
        self._stopping = False
        self._cleanup: asyncio.Task[bool] | None = None
        self._settlement: asyncio.Task[dict[str, Any]] | None = None
        self._update_hold: object | None = None
        self._update_ack: asyncio.Future[None] | None = None
        self._update_owner: str | None = None
        self._update_resumed: asyncio.Future[None] | None = None

    def _notify(self) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._wake.set)

    @property
    def started(self) -> bool:
        return self._task is not None

    def shutdown_tasks(self, *, include_cleanup: bool) -> tuple[asyncio.Task[Any], ...]:
        tasks = (self._task, self._cleanup, self._settlement) if include_cleanup else (self._task,)
        return tuple(task for task in tasks if task is not None)

    def start(self) -> None:
        with self.failure.scheduler.health.lifecycle.operation():
            self._start()

    def _start(self) -> None:
        loop = asyncio.get_running_loop()
        if self._task is not None or self._stopping:
            raise AdmissionDenied("ACTIVE_TIME_SUPERVISOR_CONFLICT")
        with self.failure.database.transaction() as tx:
            run = self.failure._run(tx, self.identity)
            if run["status"] in {"succeeded", "failed", "cancelled"}:
                raise AdmissionDenied("RUN_ALREADY_TERMINAL")
            if not self.activity.ledger.managed(tx, self.identity):
                raise AdmissionDenied("ACTIVE_TIME_NOT_CONFIGURED")
        self.activity.register_watch(self.identity, self._notify_callback)
        self._loop = loop
        self._task = loop.create_task(self._run())
        self.failure.scheduler.health.lifecycle.register_watcher(self, self._task)
        self._task.add_done_callback(lambda task: None if task.cancelled() else task.exception())

    async def wait(self) -> None:
        if self._task is None:
            raise AdmissionDenied("ACTIVE_TIME_SUPERVISOR_REQUIRED")
        if asyncio.get_running_loop() is not self._loop:
            raise AdmissionDenied("ACTIVE_TIME_SUPERVISOR_LOOP_CONFLICT")
        await asyncio.shield(self._task)

    def _maintenance(self, owner: str) -> None:
        health = self.failure.scheduler.health.snapshot()
        if health.status != "healthy" or owner not in health.maintenance_reasons:
            raise AdmissionDenied("SUPERVISOR_MAINTENANCE_REQUIRED")
        self.failure.scheduler.lease.require_held()

    def _require_update_hold(self, token: object, owner: str) -> None:
        if (asyncio.get_running_loop() is not self._loop or self._update_hold is not token
                or self._update_ack is None or not self._update_ack.done()
                or self._update_ack.cancelled() or self._update_ack.exception() is not None
                or self._task is None or self._task.done() or self._stopping
                or self._settlement is not None):
            raise AdmissionDenied("SUPERVISOR_UPDATE_HOLD_NOT_HELD")
        self._maintenance(owner)

    @asynccontextmanager
    async def hold_updates(self, maintenance_owner: str, *, timeout: float = 5.0) -> AsyncIterator[SupervisorUpdateHold]:
        """Suspend only after actual quiescence, with admission already closed.

        The original monotonic interval stays open. Release wakes the same
        watcher and accounts elapsed time; it never continues a user pause.
        """
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Supervisor hold timeout must be in (0, 60]")
        if (asyncio.get_running_loop() is not self._loop or self._task is None or self._task.done()
                or self._stopping or self._update_hold is not None or self._update_resumed is not None):
            raise AdmissionDenied("SUPERVISOR_UPDATE_HOLD_CONFLICT")
        self._maintenance(maintenance_owner)
        token = object()
        acknowledgement = asyncio.get_running_loop().create_future()
        acknowledgement.add_done_callback(lambda future: None if future.cancelled() else future.exception())
        self._update_hold, self._update_ack, self._update_owner = token, acknowledgement, maintenance_owner
        self._notify()
        try:
            async with asyncio.timeout(timeout):
                await asyncio.shield(acknowledgement)
            proof = SupervisorUpdateHold(self, token, maintenance_owner)
            proof.require_held()
            yield proof
            proof.require_held()
        finally:
            if self._update_hold is token:
                self._update_hold = self._update_ack = self._update_owner = None
                resumed = asyncio.get_running_loop().create_future()
                resumed.add_done_callback(lambda future: None if future.cancelled() else future.exception())
                self._update_resumed = resumed
                self._notify()
                cancelled = False
                try:
                    if self._task.done():
                        self._task.result()
                        raise AdmissionDenied("SUPERVISOR_UPDATE_HOLD_UNAVAILABLE")
                    while not resumed.done():
                        try:
                            await asyncio.shield(resumed)
                        except asyncio.CancelledError:
                            cancelled = True
                    resumed.result()
                    if cancelled:
                        raise asyncio.CancelledError
                finally:
                    self._update_resumed = None

    async def _acknowledge_update_hold(self) -> None:
        acknowledgement, owner = self._update_ack, self._update_owner
        assert acknowledgement is not None and owner is not None
        if acknowledgement.done():
            return
        try:
            self._maintenance(owner)
            if self._settlement is not None or self.identity in self.failure._settlements:
                raise AdmissionDenied("SUPERVISOR_SETTLEMENT_PENDING")
            async with self.failure.database.async_transaction() as tx:
                if self._update_ack is not acknowledgement or self._update_owner != owner:
                    return
                run = self.failure._run(tx, self.identity)
                if run["status"] in {"succeeded", "failed", "cancelled"} or run["cancel_requested_at"] or run["stop_reason"]:
                    raise AdmissionDenied("SUPERVISOR_RUN_STOPPING")
                self.failure.coordinator.quiescence_check(tx, self.identity)
                self.failure.models.quiescence_check(tx, self.identity)
                self.failure.tools.quiescence_check(tx, self.identity)
                facts = self.activity.checkpoint_in(tx, self.identity)
                limits = read_run_limits(tx, self.identity.run_id)
                if (facts["limit_ns"] is not None and facts["total_ns"] >= facts["limit_ns"]
                        or limits.deadline_exceeded(self.failure.scheduler.clock())):
                    raise AdmissionDenied("SUPERVISOR_FAILURE_DUE")
                self._maintenance(owner)
                tx.commit()
            acknowledgement.set_result(None)
        except AdmissionDenied as error:
            acknowledgement.set_exception(error)

    async def _checkpoint(self) -> tuple[dict[str, Any], datetime | None, str | None, bool] | None:
        async with self.failure.database.async_transaction() as tx:
            run = self.failure._run(tx, self.identity)
            if run["status"] in {"succeeded", "failed", "cancelled"}:
                return None
            facts = self.activity.checkpoint_in(tx, self.identity)
            deadline = read_run_limits(tx, self.identity.run_id).deadline
            stopping, cancelled = run["stop_reason"], run["cancel_requested_at"] is not None
            tx.commit()
        return facts, deadline, stopping, cancelled

    async def _run(self) -> None:
        try:
            with self.failure.database.read_session(), self.failure.database.write_session():
                while not self._stopping:
                    self._wake.clear()
                    if self._update_hold is not None:
                        await self._acknowledge_update_hold()
                        await self._wake.wait()
                        continue
                    observed = await self._checkpoint()
                    if observed is None:
                        self._resumed()
                        return
                    facts, deadline, reason, cancelled = observed
                    pending_failure = False
                    now = self.failure.scheduler.clock()
                    if not cancelled and reason in {None, "RUN_ACTIVE_TIME_EXCEEDED", "RUN_DEADLINE_EXCEEDED"}:
                        if reason == "RUN_ACTIVE_TIME_EXCEEDED" or (reason is None and facts["limit_ns"] is not None
                                                                   and facts["total_ns"] >= facts["limit_ns"]):
                            self.failure.request_active_failure(self.identity)
                            pending_failure = True
                        elif reason == "RUN_DEADLINE_EXCEEDED" or deadline is not None and now >= deadline:
                            self.failure.request_deadline_failure(self.identity)
                            pending_failure = True
                        if pending_failure:
                            if self._settlement is not None and self._settlement.done():
                                try:
                                    self._settlement.result()
                                    return
                                except AdmissionDenied as error:
                                    if error.code != "FAILURE_DRAIN_UNVERIFIED":
                                        raise
                                self._settlement = None
                            if self._settlement is None:
                                self._settlement = self.failure.scheduler.health.lifecycle.spawn(
                                    lambda: self.failure.settle_failure(self.identity, timeout=self._drain_timeout))
                                self._settlement.add_done_callback(lambda task: None if task.cancelled() else task.exception())
                    self._resumed()
                    delay = self._flush
                    if not cancelled and reason is None and not pending_failure:
                        if deadline is not None:
                            delay = min(delay, max(0.001, (deadline - now).total_seconds()))
                        interval = facts["interval"]
                        if facts["limit_ns"] is not None and interval is not None and interval["status"] == "open":
                            delay = min(delay, max(0.001, (facts["limit_ns"] - facts["total_ns"]) / 1_000_000_000))
                    try:
                        async with asyncio.timeout(delay):
                            await self._wake.wait()
                    except TimeoutError:
                        pass
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            self.failure.scheduler.health.storage_fault("RUN_SUPERVISION_STORAGE_UNAVAILABLE")
            self.failure.signal_stop(self.identity)
            raise
        except BaseException:
            self.failure.signal_stop(self.identity)
            raise
        finally:
            if self._update_ack is not None and not self._update_ack.done():
                self._update_ack.set_exception(AdmissionDenied("SUPERVISOR_UPDATE_HOLD_UNAVAILABLE"))
            if self._update_resumed is not None and not self._update_resumed.done():
                self._update_resumed.set_exception(AdmissionDenied("SUPERVISOR_UPDATE_RESUME_UNVERIFIED"))
            self.activity.release_watch(self.identity, self._notify_callback)
            task = asyncio.current_task()
            assert task is not None
            self.failure.scheduler.health.lifecycle.unregister_watcher(self, task)

    def _resumed(self) -> None:
        if self._update_resumed is not None and not self._update_resumed.done():
            self._update_resumed.set_result(None)

    async def stop_and_drain(self, *, timeout: float = 5.0) -> bool:
        with self.failure.scheduler.health.lifecycle.operation():
            return await self._request_stop_and_drain(timeout=timeout)

    async def _request_stop_and_drain(self, *, timeout: float) -> bool:
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Supervisor drain timeout must be in (0, 60]")
        if self._loop is not None and asyncio.get_running_loop() is not self._loop:
            raise AdmissionDenied("ACTIVE_TIME_SUPERVISOR_LOOP_CONFLICT")
        self._stopping = True
        self.failure.signal_stop(self.identity)
        self._notify()
        if self._cleanup is None or self._cleanup.done():
            self._cleanup = self.failure.scheduler.health.lifecycle.spawn(lambda: self._stop_and_drain(float(timeout)))
            self._cleanup.add_done_callback(lambda task: None if task.cancelled() else task.exception())
        return await asyncio.shield(self._cleanup)

    async def _stop_and_drain(self, timeout: float) -> bool:
        try:
            return await self._drain_originals(timeout)
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            if self.failure.scheduler.health.snapshot().status != "storage_fault":
                self.failure.scheduler.health.storage_fault("RUN_SUPERVISION_STORAGE_UNAVAILABLE")
            raise

    async def _drain_originals(self, timeout: float) -> bool:
        loop = asyncio.get_running_loop()
        expires = loop.time() + timeout
        waits = [asyncio.create_task(self.failure.models.drain_run(self.identity, timeout)),
                 asyncio.create_task(self.failure.tools.drain_run(self.identity, timeout)),
                 asyncio.create_task(self.failure.coordinator.drain_for_termination(self.identity, timeout))]
        try:
            done, _ = await asyncio.wait(waits, return_when=asyncio.FIRST_EXCEPTION)
            errors = [task.exception() for task in done if not task.cancelled() and task.exception() is not None]
            fault = next((error for error in errors if isinstance(error, (StorageError, sqlite3.DatabaseError, ArtifactError))), None)
            if fault is not None:
                # Broadcast before cancelling passive waits; actual cleanup stays owned.
                self.failure.scheduler.health.storage_fault("RUN_SUPERVISION_STORAGE_UNAVAILABLE")
                raise fault
            if errors:
                return False
            results = [task.result() for task in waits]
        finally:
            for task in waits:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*waits, return_exceptions=True)
        if self._task is not None and not self._task.done():
            try:
                async with asyncio.timeout(max(0.0, expires - loop.time())):
                    await asyncio.shield(self._task)
            except TimeoutError:
                return False
        if self._settlement is not None and not self._settlement.done():
            try:
                async with asyncio.timeout(max(0.0, expires - loop.time())):
                    await asyncio.shield(self._settlement)
            except (TimeoutError, AdmissionDenied):
                return False
        return all(result is True for result in results)
