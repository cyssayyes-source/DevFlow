"""Compatibility constructor for SQLite-backed memory candidate commands."""

from collections.abc import Callable
from datetime import datetime

from devflow.application.memory.candidates import MemoryCandidateService as ApplicationMemoryCandidateService
from devflow.application.memory.candidates import ReviewAction as ReviewAction
from devflow.application.memory.candidates import SAVING_ACTIONS as SAVING_ACTIONS
from devflow.application.memory import policy
from devflow.application.memory.models import MemoryAccess, MemoryScope
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.memory_candidates import SqliteMemoryCandidateStore


class MemoryCandidateService(ApplicationMemoryCandidateService):
    def __init__(
        self, database: SqliteDatabase, *, access: MemoryAccess, clock: Callable[[], datetime] = policy.utc_now,
        on_commit: Callable[[MemoryScope], None] | None = None,
    ) -> None:
        super().__init__(SqliteMemoryCandidateStore(database), access=access, clock=clock, on_commit=on_commit)
