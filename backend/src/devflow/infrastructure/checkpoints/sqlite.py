"""SQLite saver whose real write tasks survive caller cancellation until drained."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
import sys
from typing import Any, TypeVar

import aiosqlite
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import ChannelVersions, Checkpoint, CheckpointMetadata
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver


T = TypeVar("T")


class CheckpointStoreInUse(RuntimeError):
    pass


class _StoreLease:
    """Hold one OS file lock for the lifetime of the app-owned database store."""

    def __init__(self, path: Path) -> None:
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
        except BaseException:
            self.file.close()
            raise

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

    def acquire_driver(self, thread_id: str) -> None:
        if self._close_task is not None or self._closed or thread_id in self._owners:
            raise RuntimeError("Checkpoint store is closed or thread already has a driver")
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
        if self._close_task is not None or self._closed:
            raise RuntimeError("Checkpoint store is closed")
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
        operation = super().aput
        return await self._write(str(config["configurable"]["thread_id"]), lambda: operation(config, checkpoint, metadata, new_versions))

    async def aput_writes(self, config: RunnableConfig, writes: Sequence[tuple[str, Any]], task_id: str, task_path: str = "") -> None:
        operation = super().aput_writes
        await self._write(str(config["configurable"]["thread_id"]), lambda: operation(config, writes, task_id, task_path))

    async def close(self) -> None:
        if self._close_task is None:
            if self._owners or self._writes:
                raise RuntimeError("Stop all graph drivers and drain writes before closing")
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


@asynccontextmanager
async def open_checkpoint_store(path: str | Path) -> AsyncIterator[TrackedSqliteSaver]:
    """Use a dedicated checkpoint database, never the business SQLite path."""
    resolved = Path(path).resolve()
    lease = _StoreLease(resolved.with_name(resolved.name + ".driver.lock"))
    try:
        conn = await aiosqlite.connect(str(resolved))
    except BaseException:
        lease.close()
        raise
    saver = TrackedSqliteSaver(conn, lease)
    try:
        await saver.setup()
        yield saver
    finally:
        await saver.close()
