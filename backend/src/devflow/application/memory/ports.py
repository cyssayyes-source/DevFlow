"""Memory capabilities bound to one snapshot or one write transaction."""

from contextlib import AbstractContextManager
from typing import Protocol

from devflow.application.common.ports import BusinessUnitOfWork
from devflow.application.memory.models import MemoryDetails, MemoryKind, MemoryRecord, MemoryScope, MemoryStatus


class MemoryReader(Protocol):
    def require_workspace(self, scope: MemoryScope) -> None: ...

    def recall_allowed(self, scope: MemoryScope) -> bool: ...

    def find_record(self, scope: MemoryScope, memory_id: str, revision: int | None) -> MemoryRecord: ...

    def list_records(self, scope: MemoryScope, include_inactive: bool, limit: int) -> tuple[MemoryRecord, ...]: ...

    def search(self, scope: MemoryScope, now: str, match: str, limit: int) -> tuple[MemoryRecord, ...]: ...


class MemoryWriter(MemoryReader, Protocol):
    def insert(
        self, scope: MemoryScope, memory_id: str, revision: int, kind: MemoryKind,
        details: MemoryDetails, *, now: str, source_digest: str, validity_version: int,
    ) -> MemoryRecord: ...

    def retire(
        self, current: MemoryRecord, status: MemoryStatus, now: str,
    ) -> None: ...

    def forget_record(self, scope: MemoryScope, memory_id: str, now: str) -> bool: ...

    def set_recall(self, scope: MemoryScope, enabled: bool, now: str) -> None: ...


class MemoryStore(Protocol):
    def snapshot(self) -> AbstractContextManager[MemoryReader]: ...

    def transaction(self) -> AbstractContextManager[tuple[BusinessUnitOfWork, MemoryWriter]]: ...
