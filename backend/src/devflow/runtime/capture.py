"""Internal whole-store freeze over the original local execution owners.

This is not an exporter or a recovery grant. The trusted capture callback must
await all of its I/O before returning; only the original task may use the proof.
"""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, ExitStack, asynccontextmanager
from dataclasses import dataclass
import math
from pathlib import Path
import sqlite3
import stat
import threading
from typing import Any, TypeVar
from uuid import uuid4

from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
from devflow.infrastructure.backups.business import backup_business
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.write_barrier import WriteFreeze
from devflow.runtime.activity import RunActivityService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.execution_owner import AgentExecutionOwner
from devflow.runtime.execution_shutdown import ExecutionShutdown
from devflow.runtime.graph_retirement import UNRETIRED_GRAPH_SEGMENTS
from devflow.runtime.lifecycle_gate import LifecycleHold
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.application.workspace_protection.checkpoint import CheckpointBackupPort, FrozenCheckpointStore
from devflow.application.workspace_protection.checkpoint import CheckpointStoreBinding
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import StorageError
from devflow.runtime.run_driver import RunDriver
from devflow.runtime.supervision import RunSupervisor, SupervisorUpdateHold
from devflow.runtime.tools import ReadOnlyToolGateway


T = TypeVar("T")
_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})


def _file_identity(path: Path, *, directory: bool = False) -> tuple[int, int]:
    try:
        for ancestor in reversed(path.parents):
            info = ancestor.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise StorageError("CAPTURE_STORAGE_PATH_CHANGED")
        info = path.lstat()
        if (info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
                or not directory and info.st_nlink != 1):
            raise StorageError("CAPTURE_STORAGE_PATH_CHANGED")
        return info.st_dev, info.st_ino
    except OSError as error:
        raise StorageError("CAPTURE_STORAGE_PATH_UNAVAILABLE") from error


async def _join(task: asyncio.Task[Any]) -> None:
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    task.result()
    if cancelled:
        raise asyncio.CancelledError


@dataclass(frozen=True, slots=True)
class _StorageBinding:
    directory: Path
    business: Path
    artifacts: Path
    checkpoints: Path
    identities: tuple[tuple[int, int], ...]
    store_instance_id: str


class FrozenRuntime:
    """Live, task-bound capability. It cannot be persisted as backup evidence."""

    def __init__(self, capture: RuntimeCapture, ingress: LifecycleHold,
                 watchers: tuple[SupervisorUpdateHold, ...], storage: tuple[WriteFreeze, WriteFreeze],
                 checkpoints: FrozenCheckpointStore, boundary: tuple[tuple[Any, ...], ...],
                 maintenance: str, revision: int) -> None:
        self._capture, self._ingress, self._watchers = capture, ingress, watchers
        self._storage, self._checkpoints, self._boundary = storage, checkpoints, boundary
        self._maintenance, self._revision = maintenance, revision
        self._task, self._active = asyncio.current_task(), True

    def require_held(self) -> None:
        if not self._active or asyncio.current_task() is not self._task:
            raise AdmissionDenied("CAPTURE_NOT_HELD")
        self._capture._bound()
        self._capture._healthy(self._maintenance, self._revision)
        self._ingress.require_held()
        for owner in self._ingress.execution_owners:
            owner.capture_idle()
        for watcher in self._watchers:
            watcher.require_held()
        for storage in self._storage:
            storage.require_held()
        self._checkpoints.require_held()
        boundary, _ = self._capture._inventory(self._ingress)
        if boundary != self._boundary:
            raise AdmissionDenied("CAPTURE_RUN_BOUNDARY_CHANGED")

    async def backup_checkpoints_to(self, target: Path, *, timeout_seconds: float = 30.0) -> None:
        self.require_held()
        await self._checkpoints.backup_to(target, timeout_seconds=timeout_seconds)
        self.require_held()

    async def backup_business_to(self, target: Path, *, timeout_seconds: float = 30.0) -> None:
        self.require_held()
        task = asyncio.create_task(asyncio.to_thread(backup_business, self._capture.database,
            self._storage[0], target, timeout_seconds=timeout_seconds))
        await _join(task)
        self.require_held()


class RuntimeCapture:
    """Busy-refuse capture for one actual backend and one shared health gate.

    Nonterminal owned Runs require exact managed supervisors and original
    quiescence. Old/unknown execution is refused, not repaired during capture.
    Callback completion is awaited even if its passive caller is cancelled.
    """

    def __init__(self, activity: RunActivityService, artifacts: LocalArtifactStore,
                 checkpoints: CheckpointBackupPort) -> None:
        self.activity, self.artifacts, self.checkpoints = activity, artifacts, checkpoints
        self.scheduler = activity.scheduler
        self.database, self.health = self.scheduler.database, self.scheduler.health
        if activity.tools._store is not artifacts:
            raise ValueError("Capture requires the original artifact store")
        if (not isinstance(artifacts._registry, SqliteArtifactRegistry)
                or artifacts._registry._database is not self.database
                or not isinstance(artifacts._catalog_registry, SqliteCatalogArtifactRegistry)
                or artifacts._catalog_registry._database is not self.database):
            raise AdmissionDenied("CAPTURE_ARTIFACT_DATABASE_REQUIRED")
        directory = self.scheduler.lease.directory.resolve()
        business, root, checkpoint = self.database.path, artifacts._root, Path(checkpoints.store_path)
        if (any(path != path.resolve() or path.parent != directory for path in (business, root, checkpoint))
                or len({business, root, checkpoint}) != 3
                or self.database.write_barrier.path != business or artifacts.write_barrier.path != root):
            raise AdmissionDenied("CAPTURE_STORAGE_BINDING_REQUIRED")
        self._binding = _StorageBinding(directory, business, root, checkpoint,
            (_file_identity(directory, directory=True), _file_identity(business),
             _file_identity(root, directory=True), _file_identity(checkpoint)), checkpoints.store_instance_id)
        self._task: asyncio.Task[Any] | None = None
        self._loop = asyncio.get_running_loop()
        self._bound()

    def _bound(self) -> None:
        binding = self._binding
        self.scheduler.lease.require_held()
        if (Path(self.checkpoints.store_path) != binding.checkpoints
                or self.checkpoints.store_instance_id != binding.store_instance_id
                or self.database.path != binding.business or self.artifacts._root != binding.artifacts
                or self.scheduler.lease.directory.resolve() != binding.directory
                or binding.identities != (
                    _file_identity(binding.directory, directory=True), _file_identity(binding.business),
                    _file_identity(binding.artifacts, directory=True), _file_identity(binding.checkpoints))):
            raise StorageError("CAPTURE_STORAGE_BINDING_CHANGED")
        self.artifacts._check_root()
        if self.activity.coordinator.capture_checkpoint_binding() != CheckpointStoreBinding(
                str(binding.checkpoints), binding.store_instance_id):
            raise AdmissionDenied("CAPTURE_GRAPH_STORE_MISMATCH")

    def _storage_fault(self, reason: str) -> None:
        if self.health.snapshot().status != "storage_fault":
            self.health.storage_fault(reason)

    def _healthy(self, maintenance: str, revision: int) -> None:
        health = self.health.snapshot()
        if (health.status != "healthy" or health.revision != revision
                or health.maintenance_reasons != frozenset({maintenance})):
            raise AdmissionDenied("CAPTURE_MAINTENANCE_CHANGED")

    def _owners(self, ingress: LifecycleHold) -> None:
        expected = {self.activity.coordinator, self.activity.models, self.activity.tools}
        if not expected.issubset(set(ingress.execution_owners)):
            raise AdmissionDenied("CAPTURE_OWNER_BINDING_REQUIRED")
        for owner in ingress.execution_owners:
            if isinstance(owner, ModelGateway):
                scheduler = owner.scheduler
            elif isinstance(owner, (GraphCoordinator, ReadOnlyToolGateway)):
                scheduler = owner._scheduler
            elif isinstance(owner, (RunDriver, AgentExecutionOwner)):
                scheduler = owner.scheduler
                if (owner.activity is not self.activity or owner.coordinator is not self.activity.coordinator
                        or isinstance(owner, AgentExecutionOwner) and owner.saver is not self.checkpoints):
                    raise AdmissionDenied("CAPTURE_OWNER_BINDING_REQUIRED")
            elif isinstance(owner, ExecutionShutdown):
                scheduler = owner.owner.scheduler
                if (owner.owner not in ingress.execution_owners or owner.owner.activity is not self.activity
                        or owner.owner.saver is not self.checkpoints):
                    raise AdmissionDenied("CAPTURE_OWNER_BINDING_REQUIRED")
            else:
                raise AdmissionDenied("CAPTURE_OWNER_UNSUPPORTED")
            if scheduler.database is not self.database or scheduler.lease is not self.scheduler.lease:
                raise AdmissionDenied("CAPTURE_OWNER_BINDING_REQUIRED")
            owner.capture_idle()
            if isinstance(owner, GraphCoordinator):
                binding = owner.capture_checkpoint_binding()
                if binding is not None and binding != CheckpointStoreBinding(
                        str(self._binding.checkpoints), self._binding.store_instance_id):
                    raise AdmissionDenied("CAPTURE_GRAPH_STORE_MISMATCH")

    def _inventory(self, ingress: LifecycleHold) -> tuple[tuple[tuple[Any, ...], ...], tuple[RunSupervisor, ...]]:
        watchers: dict[str, RunSupervisor] = {}
        for owner in ingress.watchers:
            if not isinstance(owner, RunSupervisor) or owner.activity is not self.activity or owner.identity.run_id in watchers:
                raise AdmissionDenied("CAPTURE_WATCHER_BINDING_REQUIRED")
            watchers[owner.identity.run_id] = owner
        with self.database.snapshot() as connection:
            if (connection.execute("SELECT 1 FROM tool_calls WHERE status IN ('started','unknown') "
                    "OR reservation_id IS NOT NULL AND status='planned' LIMIT 1").fetchone()
                    or connection.execute("SELECT 1 FROM model_attempts a LEFT JOIN model_retirements r "
                        "ON r.id=a.local_retirement_ref WHERE a.status IN ('reserved','requesting') "
                        "OR r.attempt_id IS NULL OR r.attempt_id!=a.id OR r.execution_epoch!=a.execution_epoch "
                        "OR r.worker_id!=a.worker_id OR r.request_task_done!=1 OR r.provider_closed!=1 LIMIT 1").fetchone()
                    or connection.execute("SELECT 1 FROM (" + UNRETIRED_GRAPH_SEGMENTS + ") LIMIT 1").fetchone()):
                raise AdmissionDenied("CAPTURE_UNSETTLED_HISTORY")
            rows = connection.execute("SELECT r.*,c.graph_version,c.state_schema_version FROM runs r "
                "LEFT JOIN run_configurations c ON c.run_id=r.id ORDER BY r.id LIMIT 1025").fetchall()
            if len(rows) > 1024:
                raise AdmissionDenied("CAPTURE_RUN_LIMIT")
            claimed = {row[0] for row in connection.execute("SELECT run_id FROM workspace_claims")}
            required = set()
            for row in rows:
                if row["status"] in _TERMINAL:
                    if row["id"] in claimed:
                        raise AdmissionDenied("CAPTURE_TERMINAL_CLAIM")
                    continue
                if row["execution_epoch"] == 0 and row["status"] == "queued" and row["id"] not in claimed:
                    if any(connection.execute(f"SELECT 1 FROM {table} WHERE run_id=? LIMIT 1", (row["id"],)).fetchone()
                           for table in ("graph_segments", "model_attempts", "tool_calls", "active_time_intervals")):
                        raise AdmissionDenied("CAPTURE_UNOWNED_HISTORY")
                    continue
                owner = watchers.get(row["id"])
                if (owner is None or row["worker_id"] != self.scheduler.worker_id or row["id"] not in claimed
                        or row["status"] not in {"running", "waiting_input", "waiting_approval"}
                        or row["cancel_requested_at"] is not None or row["stop_reason"] is not None):
                    raise AdmissionDenied("CAPTURE_RUN_OWNER_REQUIRED")
                identity = GraphIdentity(row["id"], row["graph_thread_id"], row["execution_epoch"],
                                         row["graph_version"], row["state_schema_version"])
                if owner.identity != identity:
                    raise AdmissionDenied("CAPTURE_EXECUTION_IDENTITY_CHANGED")
                required.add(row["id"])
            if set(watchers) != required or claimed - {row["id"] for row in rows}:
                raise AdmissionDenied("CAPTURE_WATCHER_INVENTORY_CHANGED")
            return tuple(tuple(row) for row in rows), tuple(watchers[key] for key in sorted(watchers))

    @asynccontextmanager
    async def _store_holds(self, timeout: float) -> AsyncIterator[tuple[WriteFreeze, WriteFreeze]]:
        loop = asyncio.get_running_loop()
        ready: asyncio.Future[tuple[WriteFreeze, WriteFreeze]] = loop.create_future()
        ready.add_done_callback(lambda future: None if future.cancelled() else future.exception())
        release = threading.Event()

        def worker() -> None:
            try:
                with ExitStack() as stack:
                    business = stack.enter_context(self.database.write_barrier.hold(timeout=timeout))
                    artifacts = stack.enter_context(self.artifacts.write_barrier.hold(timeout=timeout))
                    loop.call_soon_threadsafe(ready.set_result, (business, artifacts))
                    release.wait()
            except BaseException as error:
                if not ready.done():
                    loop.call_soon_threadsafe(ready.set_exception, error)
                raise

        task = asyncio.create_task(asyncio.to_thread(worker))
        try:
            async with asyncio.timeout(timeout):
                proofs = await asyncio.shield(ready)
            yield proofs
        finally:
            release.set()
            try:
                await _join(task)
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                self._storage_fault("CAPTURE_STORAGE_UNAVAILABLE")
                raise

    @asynccontextmanager
    async def _checkpoint_hold(self) -> AsyncIterator[FrozenCheckpointStore]:
        try:
            async with self.checkpoints.hold_frozen_store() as frozen:
                yield frozen
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            self._storage_fault("CAPTURE_STORAGE_UNAVAILABLE")
            raise

    @asynccontextmanager
    async def _watcher_hold(self, watcher: RunSupervisor, maintenance: str,
                            timeout: float) -> AsyncIterator[SupervisorUpdateHold]:
        context = watcher.hold_updates(maintenance, timeout=timeout)
        try:
            proof = await context.__aenter__()
        except BaseException:
            # Acquisition itself may unwind an acknowledged/expired hold. Its
            # original watcher must survive that recovery before ingress opens.
            task = watcher._task
            if task is not None and task.done() and (task.cancelled() or task.exception() is not None):
                self._storage_fault("CAPTURE_RESUME_UNVERIFIED")
            raise
        body_error: BaseException | None = None
        try:
            yield proof
        except BaseException as error:
            body_error = error
            raise
        finally:
            try:
                await context.__aexit__(type(body_error) if body_error is not None else None,
                                        body_error, body_error.__traceback__ if body_error is not None else None)
            except BaseException as error:
                self._storage_fault("CAPTURE_RESUME_UNVERIFIED")
                if body_error is not None and error is not body_error:
                    raise body_error from error
                raise

    async def run(self, operation: Callable[[FrozenRuntime], Awaitable[T]], *, timeout: float = 5.0) -> T:
        if asyncio.get_running_loop() is not self._loop:
            raise AdmissionDenied("CAPTURE_LOOP_CONFLICT")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Capture acquisition timeout must be in (0, 60]")
        if self._task is not None and not self._task.done():
            raise AdmissionDenied("CAPTURE_BUSY")
        task = asyncio.create_task(self._run(operation, float(timeout)))
        self._task = task
        task.add_done_callback(lambda completed: None if completed.cancelled() else completed.exception())
        return await asyncio.shield(task)

    async def wait(self) -> None:
        """Join the original capture after its passive caller stopped waiting."""
        if asyncio.get_running_loop() is not self._loop:
            raise AdmissionDenied("CAPTURE_LOOP_CONFLICT")
        if self._task is not None:
            await asyncio.shield(self._task)

    async def _run(self, operation: Callable[[FrozenRuntime], Awaitable[T]], timeout: float) -> T:
        try:
            return await self._capture(operation, timeout)
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            self._storage_fault("CAPTURE_STORAGE_UNAVAILABLE")
            raise

    async def _capture(self, operation: Callable[[FrozenRuntime], Awaitable[T]], timeout: float) -> T:
        maintenance = "capture_" + uuid4().hex
        with self.health.lifecycle.hold_ingress() as ingress:
            self._bound()
            health = self.health.snapshot()
            if health.status != "healthy" or health.maintenance_reasons:
                raise AdmissionDenied("CAPTURE_HEALTH_REQUIRED")
            self._owners(ingress)
            _, watchers = self._inventory(ingress)
            self.health.hold(maintenance)
            try:
                async with AsyncExitStack() as stack:
                    try:
                        return await self._capture_held(stack, ingress, watchers, maintenance,
                                                        health.revision, operation, timeout)
                    except (StorageError, sqlite3.DatabaseError, ArtifactError):
                        # Stop every original owner before any frozen store or
                        # watcher is released after a known source fault.
                        self._storage_fault("CAPTURE_STORAGE_UNAVAILABLE")
                        raise
            finally:
                self.health.release(maintenance)

    async def _capture_held(self, stack: AsyncExitStack, ingress: LifecycleHold,
                            watchers: tuple[RunSupervisor, ...], maintenance: str,
                            revision: int, operation: Callable[[FrozenRuntime], Awaitable[T]],
                            timeout: float) -> T:
        held = []
        for watcher in watchers:
            for owner in (self.activity.coordinator, self.activity.models, self.activity.tools):
                if not await owner.wait_quiescent(watcher.identity, timeout=0):
                    raise AdmissionDenied("CAPTURE_RUN_NOT_QUIESCENT")
            held.append(await stack.enter_async_context(self._watcher_hold(watcher, maintenance, timeout)))
        self._healthy(maintenance, revision)
        ingress.require_held()
        self._owners(ingress)
        boundary, _ = self._inventory(ingress)
        storage = await stack.enter_async_context(self._store_holds(timeout))
        checkpoint = await stack.enter_async_context(self._checkpoint_hold())
        with self.database.snapshot() as connection:
            for watcher in watchers:
                for owner in (self.activity.coordinator, self.activity.models, self.activity.tools):
                    owner.quiescence_check(connection, watcher.identity)
        proof = FrozenRuntime(self, ingress, tuple(held), storage, checkpoint, boundary, maintenance, revision)
        try:
            proof.require_held()
            result = await operation(proof)
            proof.require_held()
            return result
        finally:
            proof._active = False
