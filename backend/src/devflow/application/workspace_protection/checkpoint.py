"""Application ports for checkpoint-store backup and recovery evidence."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable


class CheckpointBackupError(RuntimeError):
    """Destination, capacity, or deadline failure during a checkpoint backup."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class FrozenCheckpointStore(Protocol):
    """Checkpoint store capabilities valid while its freeze hold is active."""

    @property
    def store_instance_id(self) -> str: ...

    @property
    def store_path(self) -> str: ...

    def require_held(self) -> None: ...

    async def backup_to(
        self, target: Path, *, max_bytes: int = 256 * 1024 * 1024,
        timeout_seconds: float = 30.0,
    ) -> None: ...


class CheckpointBackupPort(Protocol):
    """Acquire a freeze and expose the resulting checkpoint store."""

    @property
    def store_instance_id(self) -> str: ...

    @property
    def store_path(self) -> str: ...

    def hold_frozen_store(self) -> AbstractAsyncContextManager[FrozenCheckpointStore]: ...


class CheckpointSaver(Protocol):
    """Application-facing capabilities of the retained graph checkpoint saver."""

    @property
    def store_instance_id(self) -> str: ...
    @property
    def store_path(self) -> str: ...
    def require_open(self) -> None: ...
    def acquire_driver(self, thread_id: str) -> None: ...
    def release_driver(self, thread_id: str) -> None: ...
    def driver_active(self, thread_id: str) -> bool: ...
    def pending(self, thread_id: str) -> int: ...
    def failures(self, thread_id: str) -> int: ...
    async def drain(self, thread_id: str) -> None: ...
    async def thread_is_unused(self, thread_id: str) -> bool: ...
    async def namespace_is_unused(self, thread_id: str, namespace: str) -> bool: ...
    async def aget_tuple(self, config: Any) -> Any: ...


@dataclass(frozen=True, slots=True)
class CheckpointAbsence:
    """Proof that a graph thread has no checkpoint or pending-write rows."""

    store_instance_id: str
    graph_thread_id: str
    inspection_id: str
    checkpoint_rows: Literal[0] = 0
    write_rows: Literal[0] = 0


class CheckpointAbsencePort(Protocol):
    """Inspect checkpoint absence while the originating hold remains active."""

    @property
    def store_instance_id(self) -> str: ...

    @property
    def store_path(self) -> str: ...

    def hold_absent_thread(
        self, thread_id: str,
    ) -> AbstractAsyncContextManager[CheckpointAbsence]: ...



@dataclass(frozen=True, slots=True)
class CheckpointStoreBinding:
    """Identity of the original live checkpoint store bound to a graph."""

    store_path: str
    store_instance_id: str


@runtime_checkable
class CheckpointBoundGraph(Protocol):
    def checkpoint_store_binding(self) -> CheckpointStoreBinding:
        """Identify the live saver without proving that it is idle."""
        ...


__all__ = [
    "CheckpointAbsence", "CheckpointAbsencePort", "CheckpointBackupError",
    "CheckpointSaver",
    "CheckpointBackupPort", "CheckpointBoundGraph", "CheckpointStoreBinding",
    "FrozenCheckpointStore",
]
