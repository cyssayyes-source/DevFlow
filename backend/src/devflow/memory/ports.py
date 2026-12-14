"""Dependency-inversion ports for the three memory layers."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from devflow.memory.layers import (
    LongTermMemoryReference, ShortTermMemorySnapshot, WorkingMemoryProjection,
)
from devflow.memory.models import MemoryDetails, MemoryKind, MemoryRecord, MemoryScope


class WorkingMemoryProvider(Protocol):
    """Builds a Working Memory projection from authoritative Run facts."""

    def project(self, *, run_id: str, role: str, budget: int) -> WorkingMemoryProjection: ...


class ShortTermMemoryProvider(Protocol):
    """Reads Session continuity without mutating messages or checkpoints."""

    def snapshot(
        self, *, session_id: str, run_id: str, input_cursor: tuple[int, int] | None = None,
        message_cursor: str | None = None, limit: int = 50, event_limit: int = 32,
    ) -> ShortTermMemorySnapshot: ...


class LongTermMemoryStore(Protocol):
    """Lifecycle port for SQLite-backed authoritative long-term memory."""

    def save(self, *, scope: MemoryScope, kind: MemoryKind, details: MemoryDetails,
             idempotency_key: str, user_intent: bool = False) -> MemoryRecord: ...

    def list(self, *, scope: MemoryScope, include_inactive: bool = False,
             limit: int = 100) -> tuple[MemoryRecord, ...]: ...

    def get(self, *, scope: MemoryScope, memory_id: str, revision: int | None = None) -> MemoryRecord: ...

    def revise(self, *, scope: MemoryScope, memory_id: str, expected_revision: int,
               details: MemoryDetails, idempotency_key: str, user_intent: bool = False) -> MemoryRecord: ...

    def revoke(self, *, scope: MemoryScope, memory_id: str, expected_revision: int,
               user_intent: bool = False) -> None: ...

    def forget(self, *, scope: MemoryScope, memory_id: str, user_intent: bool = False) -> None: ...

    def set_recall_enabled(self, *, scope: MemoryScope, enabled: bool, idempotency_key: str,
                           user_intent: bool = False) -> None: ...


class LongTermMemoryRetriever(Protocol):
    """Search and validate port shared by exact, FTS and vector adapters."""

    def exact_search(
        self, *, scope: MemoryScope, query: str, limit: int = 5, max_bytes: int = 4096,
    ) -> tuple[LongTermMemoryReference, ...]: ...

    def keyword_search(
        self, *, scope: MemoryScope, query: str, limit: int = 5, max_bytes: int = 4096,
    ) -> tuple[LongTermMemoryReference, ...]: ...

    def vector_search(
        self, *, scope: MemoryScope, query: str, limit: int = 5, max_bytes: int = 4096,
    ) -> tuple[LongTermMemoryReference, ...]: ...

    def validate_selected(
        self, *, scope: MemoryScope, selected: Sequence[LongTermMemoryReference], at: datetime,
    ) -> bool: ...

    def rebuild_index(self) -> int: ...
