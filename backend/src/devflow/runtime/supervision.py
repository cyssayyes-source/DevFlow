"""Owned periodic budget checks and failure wakeups for one actual Run identity."""

from __future__ import annotations

import asyncio
from datetime import datetime
import math
import sqlite3
from typing import Any

from devflow.runtime.activity import RunActivityService
from devflow.runtime.failure import RunFailureService
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.artifacts import ArtifactError
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.storage import StorageError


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

    def _notify(self) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._wake.set)

    def start(self) -> None:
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
        self._task.add_done_callback(lambda task: None if task.cancelled() else task.exception())

    async def wait(self) -> None:
        if self._task is None:
            raise AdmissionDenied("ACTIVE_TIME_SUPERVISOR_REQUIRED")
        if asyncio.get_running_loop() is not self._loop:
            raise AdmissionDenied("ACTIVE_TIME_SUPERVISOR_LOOP_CONFLICT")
        await asyncio.shield(self._task)

    def _checkpoint(self) -> tuple[dict[str, Any], datetime, str | None, bool] | None:
        with self.failure.database.transaction() as tx:
            run = self.failure._run(tx, self.identity)
            if run["status"] in {"succeeded", "failed", "cancelled"}:
                return None
            facts = self.activity.checkpoint_in(tx, self.identity)
            deadline = datetime.fromisoformat(run["deadline_at"].replace("Z", "+00:00"))
            stopping, cancelled = run["stop_reason"], run["cancel_requested_at"] is not None
            tx.commit()
        return facts, deadline, stopping, cancelled

    async def _run(self) -> None:
        try:
            while not self._stopping:
                self._wake.clear()
                observed = self._checkpoint()
                if observed is None:
                    return
                facts, deadline, reason, cancelled = observed
                pending_failure = False
                now = self.failure.scheduler.clock()
                if not cancelled and reason in {None, "RUN_ACTIVE_TIME_EXCEEDED", "RUN_DEADLINE_EXCEEDED"}:
                    if reason == "RUN_ACTIVE_TIME_EXCEEDED" or reason is None and facts["total_ns"] >= facts["limit_ns"]:
                        self.failure.request_active_failure(self.identity)
                        pending_failure = True
                    elif reason == "RUN_DEADLINE_EXCEEDED" or now >= deadline:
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
                            self._settlement = asyncio.create_task(self.failure.settle_failure(
                                self.identity, timeout=self._drain_timeout))
                            self._settlement.add_done_callback(lambda task: None if task.cancelled() else task.exception())
                delay = self._flush
                if not cancelled and reason is None and not pending_failure:
                    delay = min(delay, max(0.001, (deadline - now).total_seconds()))
                    interval = facts["interval"]
                    if interval is not None and interval["status"] == "open":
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
            self.activity.release_watch(self.identity, self._notify_callback)

    async def stop_and_drain(self, *, timeout: float = 5.0) -> bool:
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Supervisor drain timeout must be in (0, 60]")
        if self._loop is not None and asyncio.get_running_loop() is not self._loop:
            raise AdmissionDenied("ACTIVE_TIME_SUPERVISOR_LOOP_CONFLICT")
        self._stopping = True
        self.failure.signal_stop(self.identity)
        self._notify()
        if self._cleanup is None or self._cleanup.done():
            self._cleanup = asyncio.create_task(self._stop_and_drain(float(timeout)))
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
