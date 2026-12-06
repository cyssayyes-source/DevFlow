"""Internal live checkpoint freeze; not a persisted execution-retirement proof."""

from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Protocol


class FrozenCheckpointStore(Protocol):
    @property
    def store_instance_id(self) -> str: ...

    @property
    def store_path(self) -> str: ...

    def require_held(self) -> None: ...

    async def backup_to(self, target: Path) -> None: ...


class CheckpointBackupPort(Protocol):
    @property
    def store_instance_id(self) -> str: ...

    @property
    def store_path(self) -> str: ...

    def hold_frozen_store(self) -> AbstractAsyncContextManager[FrozenCheckpointStore]: ...
