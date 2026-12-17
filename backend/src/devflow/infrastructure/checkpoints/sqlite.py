"""SQLite saver whose real write tasks survive caller cancellation until drained."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
import os
from pathlib import Path
import sys
from typing import Any, TypeVar
from uuid import uuid4

import aiosqlite
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import ChannelVersions, Checkpoint, CheckpointMetadata
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from devflow.infrastructure.checkpoints.backup import BackupBudget, copy_backup, verify_source
from devflow.infrastructure.checkpoints.layout import ReadOnlyPreflight, initialize_layout
from devflow.application.workspace_protection.checkpoint import FrozenCheckpointStore
from devflow.application.workspace_protection.checkpoint import CheckpointAbsence


T = TypeVar("T")


class CheckpointStoreInUse(RuntimeError):
    pass


class _StoreLease:
    """Hold one OS file lock for the lifetime of the app-owned database store."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.file = open(path, "a+b")
        self.file.seek(0)
        try:
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            raise CheckpointStoreInUse("Checkpoint database already has an active store") from None
        try:
            if path.stat().st_size == 0:
                self.file.write(b"\0")
                self.file.flush()
            stat = os.fstat(self.file.fileno())
            self._identity = (stat.st_dev, stat.st_ino)
        except BaseException:
            self.file.close()
            raise

    def require_held(self) -> None:
        try:
            descriptor = os.fstat(self.file.fileno())
            current = self.path.stat()
        except (OSError, ValueError):
            raise CheckpointStoreInUse("Checkpoint store lease is not held") from None
        if ((descriptor.st_dev, descriptor.st_ino) != self._identity
                or (current.st_dev, current.st_ino) != self._identity):
            raise CheckpointStoreInUse("Checkpoint store lease identity changed")

    def close(self) -> None:
        # Closing the descriptor also releases its OS lock. Keep the file in
        # place so another process cannot lock a different inode at this path.
        self.file.close()


class TrackedSqliteSaver(AsyncSqliteSaver):
    def __init__(self, conn: aiosqlite.Connection, lease: _StoreLease) -> None:
        super().__init__(conn)
        self._lease = lease
        self._writes: dict[asyncio.Task[Any], str] = {}
        self._failures: dict[str, int] = {}
        self._owners: set[str] = set()
        self._close_task: asyncio.Task[None] | None = None
        self._closed = False
        self._store_instance_id = uuid4().hex
        self._store_path: str | None = None
        self._inspections: dict[str, str] = {}
        self._freeze: object | None = None
        self._freeze_releasing = False
        self._backups: set[asyncio.Task[None]] = set()

    async def setup(self) -> None:
        async with self.lock:
            if self.is_setup:
                return
            self._require_open()
            await initialize_layout(self.conn)
            self.is_setup = True

    @property
    def store_instance_id(self) -> str:
        return self._store_instance_id

    @property
    def store_path(self) -> str:
        if self._store_path is None:
            raise RuntimeError("Checkpoint store connection path has not been bound")
        return self._store_path

    def require_open(self) -> None:
        self._require_open()

    def _require_open(self) -> None:
        if self._close_task is not None or self._closed:
            raise RuntimeError("Checkpoint store is closed")
        if asyncio.get_running_loop() is not self.loop:
            raise RuntimeError("Checkpoint operations require the owning event loop")
        self._lease.require_held()

    @staticmethod
    def _validate_thread(thread_id: str) -> None:
        if type(thread_id) is not str or not thread_id.strip() or len(thread_id) > 256 or "\0" in thread_id:
            raise ValueError("Invalid graph thread identity")

    def acquire_driver(self, thread_id: str) -> None:
        self._require_open()
        self._require_unfrozen()
        if thread_id in self._owners or thread_id in self._inspections:
            raise RuntimeError("Checkpoint thread already has a driver or inspection")
        self._owners.add(thread_id)

    def release_driver(self, thread_id: str) -> None:
        self._owners.remove(thread_id)

    def driver_active(self, thread_id: str) -> bool:
        return thread_id in self._owners

    def pending(self, thread_id: str) -> int:
        return sum(owner == thread_id for owner in self._writes.values())

    def failures(self, thread_id: str) -> int:
        return self._failures.get(thread_id, 0)

    async def drain(self, thread_id: str) -> None:
        while pending := tuple(task for task, owner in self._writes.items() if owner == thread_id):
            await asyncio.gather(*(asyncio.shield(task) for task in pending), return_exceptions=True)

    async def _write(self, thread_id: str, operation: Callable[[], Awaitable[T]]) -> T:
        self._require_open()
        self._require_unfrozen()
        if thread_id in self._inspections:
            raise RuntimeError("Checkpoint thread has an active absence inspection")
        async def perform() -> T:
            return await operation()

        task: asyncio.Task[T] = asyncio.create_task(perform())
        self._writes[task] = thread_id

        def finished(done: asyncio.Task[Any]) -> None:
            self._writes.pop(done, None)
            if done.cancelled() or done.exception() is not None:
                self._failures[thread_id] = self.failures(thread_id) + 1

        task.add_done_callback(finished)
        return await asyncio.shield(task)

    async def aput(self, config: RunnableConfig, checkpoint: Checkpoint, metadata: CheckpointMetadata, new_versions: ChannelVersions) -> RunnableConfig:
        config = self._write_config(config)
        operation = super().aput
        return await self._write(str(config["configurable"]["thread_id"]), lambda: operation(config, checkpoint, metadata, new_versions))

    async def aput_writes(self, config: RunnableConfig, writes: Sequence[tuple[str, Any]], task_id: str, task_path: str = "") -> None:
        config = self._write_config(config)
        operation = super().aput_writes
        await self._write(str(config["configurable"]["thread_id"]), lambda: operation(config, writes, task_id, task_path))

    @staticmethod
    def _write_config(config: RunnableConfig) -> RunnableConfig:
        # A queued write must use the exact location registered by _write.
        configurable = dict(config["configurable"])
        for key in ("thread_id", "checkpoint_ns", "checkpoint_id"):
            if key in configurable and configurable[key] is not None:
                configurable[key] = str(configurable[key])
        return {**config, "configurable": configurable}

    async def adelete_thread(self, thread_id: str) -> None:
        operation = super().adelete_thread
        await self._write(str(thread_id), lambda: operation(thread_id))

    async def namespace_is_unused(self, thread_id: str, namespace: str) -> bool:
        """Inspect a not-yet-started child under the original driver's ownership."""
        self._validate_thread(thread_id)
        if type(namespace) is not str or not namespace or len(namespace) > 4096 or "\0" in namespace:
            raise ValueError("Invalid child checkpoint namespace")

        def require_reader() -> None:
            self._require_open()
            if not self.driver_active(thread_id) or self.pending(thread_id) or self.failures(thread_id):
                raise RuntimeError("Namespace inspection requires the drained original driver")

        require_reader()
        async with self.lock:
            require_reader()
            if not self.is_setup or self.conn.in_transaction:
                raise RuntimeError("Checkpoint store is not at a committed inspection boundary")
            descendant = namespace + "|"

            async def read() -> bool:
                async with self.conn.execute(
                    "SELECT EXISTS(SELECT 1 FROM checkpoints WHERE thread_id=? AND "
                    "(checkpoint_ns=? OR substr(checkpoint_ns,1,?)=?)), "
                    "EXISTS(SELECT 1 FROM writes WHERE thread_id=? AND "
                    "(checkpoint_ns=? OR substr(checkpoint_ns,1,?)=?))",
                    (thread_id, namespace, len(descendant), descendant,
                     thread_id, namespace, len(descendant), descendant),
                ) as cursor:
                    row = await cursor.fetchone()
                return row is not None and tuple(row) == (0, 0)

            empty = await self._join(asyncio.create_task(read()))
            require_reader()
            return empty

    async def thread_is_unused(self, thread_id: str) -> bool:
        """Check every namespace before the owning driver starts a new thread."""
        self._validate_thread(thread_id)

        def require_reader() -> None:
            self._require_open()
            if not self.driver_active(thread_id) or self.pending(thread_id) or self.failures(thread_id):
                raise RuntimeError("Thread inspection requires the drained original driver")

        require_reader()
        empty = await self._thread_is_unused(thread_id)
        require_reader()
        return empty

    async def _thread_is_unused(self, thread_id: str) -> bool:
        async with self.lock:
            self._require_open()
            if not self.is_setup or self.conn.in_transaction:
                raise RuntimeError("Checkpoint store is not at a committed inspection boundary")

            async def read() -> bool:
                async with self.conn.execute(
                    "SELECT EXISTS(SELECT 1 FROM checkpoints WHERE thread_id=?), "
                    "EXISTS(SELECT 1 FROM writes WHERE thread_id=?)", (thread_id, thread_id),
                ) as cursor:
                    row = await cursor.fetchone()
                return row is not None and tuple(row) == (0, 0)

            # Keep the cursor and saver lock owned until SQLite has completed,
            # even if the caller is cancelled after its query was queued.
            empty = await self._join(asyncio.create_task(read()))
            self._require_open()
            return empty

    @asynccontextmanager
    async def hold_absent_thread(self, thread_id: str) -> AsyncIterator[CheckpointAbsence]:
        """Fence this thread while runtime commits an independently authorized CAS.

        This proves no stored graph facts, not that an old process has stopped.
        The fact expires on context exit and cannot be replayed after reopening.
        """
        self._validate_thread(thread_id)
        self._require_open()
        self.store_path
        self._require_unfrozen()
        if (thread_id in self._owners or thread_id in self._inspections
                or self.pending(thread_id) or self.failures(thread_id)):
            raise RuntimeError("Checkpoint thread has active or uncertain operations")
        inspection_id = uuid4().hex
        self._inspections[thread_id] = inspection_id
        try:
            if not await self._thread_is_unused(thread_id):
                raise RuntimeError("Checkpoint thread contains checkpoints or writes")
            yield CheckpointAbsence(self.store_instance_id, thread_id, inspection_id)
            self._require_open()
        finally:
            del self._inspections[thread_id]

    def _require_unfrozen(self) -> None:
        if self._freeze is not None:
            raise RuntimeError("Checkpoint store is frozen for backup")

    def _require_freeze(self, token: object) -> None:
        self._require_open()
        if self._freeze is not token or self._freeze_releasing:
            raise RuntimeError("Checkpoint freeze is not held")
        if self._owners or self._writes or self._inspections or any(self._failures.values()):
            raise RuntimeError("Checkpoint store has active or uncertain operations")

    @staticmethod
    async def _join(task: asyncio.Task[T]) -> T:
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
        result = task.result()
        if cancelled:
            raise asyncio.CancelledError
        return result

    async def _verify_backup_source(self) -> None:
        async with self.lock:
            self._require_open()
            if not self.is_setup:
                raise RuntimeError("Checkpoint store is not initialized")
            await verify_source(self.conn, self.store_path)

    @asynccontextmanager
    async def hold_frozen_store(self) -> AsyncIterator[FrozenCheckpointStore]:
        self._require_open()
        self._require_unfrozen()
        if self._owners or self._writes or self._inspections or any(self._failures.values()):
            raise RuntimeError("Checkpoint store has active or uncertain operations")
        token = object()
        self._freeze = token
        try:
            await self._join(asyncio.create_task(self._verify_backup_source()))
            self._require_freeze(token)
            yield _FrozenStore(self, token)
        finally:
            self._freeze_releasing = True
            try:
                async def join_all() -> None:
                    if self._backups:
                        await asyncio.gather(*tuple(self._backups), return_exceptions=True)
                await self._join(asyncio.create_task(join_all()))
                self._require_open()
            finally:
                self._freeze = None
                self._freeze_releasing = False

    async def _backup_to(self, token: object, target: Path, *, max_bytes: int,
                         timeout_seconds: float) -> None:
        self._require_freeze(token)
        budget = BackupBudget(max_bytes, timeout_seconds)
        if self._backups:
            raise RuntimeError("Checkpoint backup already in progress")
        task = asyncio.create_task(self._copy_backup(target, budget))
        self._backups.add(task)
        try:
            await self._join(task)
            self._require_freeze(token)
        finally:
            self._backups.discard(task)

    async def _copy_backup(self, target: Path, budget: BackupBudget) -> None:
        async with self.lock:
            await copy_backup(self.conn, self.store_path, target, budget, self._lease.require_held)

    async def close(self) -> None:
        if self._close_task is None:
            self._require_unfrozen()
            if self._owners or self._writes or self._inspections:
                raise RuntimeError("Stop all graph drivers, drain writes and release inspections before closing")
            self._close_task = asyncio.create_task(self._close_once())
        task = self._close_task
        cancelled = False
        # Callers share the same close; cancellation cannot detach it or unlock
        # the store while the connection is still using the database.
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
        task.result()
        if cancelled:
            raise asyncio.CancelledError

    async def _close_once(self) -> None:
        await self.conn.close()
        self._lease.close()
        self._closed = True


class _FrozenStore:
    def __init__(self, saver: TrackedSqliteSaver, token: object) -> None:
        self._saver, self._token = saver, token

    @property
    def store_instance_id(self) -> str:
        return self._saver.store_instance_id

    @property
    def store_path(self) -> str:
        return self._saver.store_path

    def require_held(self) -> None:
        self._saver._require_freeze(self._token)

    async def backup_to(self, target: Path, *, max_bytes: int = 256 * 1024 * 1024,
                        timeout_seconds: float = 30.0) -> None:
        await self._saver._backup_to(self._token, target, max_bytes=max_bytes,
                                   timeout_seconds=timeout_seconds)


# A failed close is not proof of retirement. Keep its actual resource and lease
# reachable; reopening must fail until process teardown releases those handles.
_FAILED_INITIALIZATIONS: list[tuple[_StoreLease, ReadOnlyPreflight | TrackedSqliteSaver]] = []


@asynccontextmanager
async def open_checkpoint_store(path: str | Path) -> AsyncIterator[TrackedSqliteSaver]:
    """Use a dedicated checkpoint database, never the business SQLite path."""
    resolved = Path(path).resolve()
    lease = _StoreLease(resolved.with_name(resolved.name + ".driver.lock"))

    async def initialize() -> TrackedSqliteSaver:
        inspection = ReadOnlyPreflight(resolved)
        try:
            try:
                await asyncio.to_thread(inspection.inspect)
            finally:
                await asyncio.to_thread(inspection.close)
            lease.require_held()
            conn = await aiosqlite.connect(str(resolved))
        except BaseException:
            if inspection.connection is not None or inspection.directory is not None:
                _FAILED_INITIALIZATIONS.append((lease, inspection))
            else:
                lease.close()
            raise
        saver = TrackedSqliteSaver(conn, lease)
        try:
            async with conn.execute("PRAGMA database_list") as cursor:
                databases = await cursor.fetchall()
            main = [row[2] for row in databases if row[1] == "main"]
            if len(main) != 1 or not main[0] or Path(main[0]).resolve() != resolved:
                raise RuntimeError("Checkpoint connection does not match its leased store path")
            saver._store_path = str(Path(main[0]).resolve())
            await saver.setup()
            saver._require_open()
            return saver
        except BaseException:
            try:
                await saver.close()
            except BaseException:
                _FAILED_INITIALIZATIONS.append((lease, saver))
                raise
            raise

    # Even cancellation during connect/setup must join the actual SQLite work
    # and connection close before releasing the original OS lease.
    task = asyncio.create_task(initialize())
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    saver = task.result()
    try:
        if cancelled:
            raise asyncio.CancelledError
        yield saver
    finally:
        await saver.close()
