"""Internal live checkpoint freeze; not a persisted execution-retirement proof."""

from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Protocol


class CheckpointBackupError(RuntimeError):
    """Destination, capacity or deadline failure; not proof of source failure."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class FrozenCheckpointStore(Protocol):
    @property
    def store_instance_id(self) -> str: ...

    @property
    def store_path(self) -> str: ...

    def require_held(self) -> None: ...

    async def backup_to(self, target: Path, *, max_bytes: int = 256 * 1024 * 1024,
                        timeout_seconds: float = 30.0) -> None: ...


class CheckpointBackupPort(Protocol):
    @property
    def store_instance_id(self) -> str: ...

    @property
    def store_path(self) -> str: ...

    def hold_frozen_store(self) -> AbstractAsyncContextManager[FrozenCheckpointStore]: ...
