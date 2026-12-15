"""Compatibility constructor for existing SQLite callers and index maintenance."""

from collections.abc import Callable
from datetime import datetime

from devflow.application.memory import policy
from devflow.application.memory.models import MemoryAccess, MemoryScope
from devflow.application.memory.service import MemoryService as ApplicationMemoryService
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.application.memory.policy import (
    MemoryConflict as MemoryConflict,
    MemoryIntentRequired as MemoryIntentRequired,
    MemoryNotFound as MemoryNotFound,
    MemoryOperationError as MemoryOperationError,
    MemoryScopeError as MemoryScopeError,
    SensitiveMemoryError as SensitiveMemoryError,
)
from devflow.infrastructure.sqlite.repositories import memory as records


class MemoryService(ApplicationMemoryService):
    def __init__(
        self, database: SqliteDatabase, *, access: MemoryAccess, clock: Callable[[], datetime] = policy.utc_now,
        on_commit: Callable[[MemoryScope], None] | None = None,
    ) -> None:
        super().__init__(records.SqliteMemoryStore(database), access=access, clock=clock, on_commit=on_commit)


def verify_search_index(database: SqliteDatabase) -> None:
    with database.transaction() as tx:
        records.verify_search_index(tx)


def rebuild_search_index(database: SqliteDatabase) -> int:
    with database.transaction() as tx:
        count = records.rebuild_search_index(tx)
        tx.commit()
        return count
