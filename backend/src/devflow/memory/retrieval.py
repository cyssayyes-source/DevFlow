"""Scope-checked retrieval of confirmed, file-bound workspace experiences."""

from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Literal

from devflow.application.memory.policy import require_workspace_scope
from devflow.memory.context_source import MAX_WORKSPACE_REFERENCES, WorkspaceExperienceSource
from devflow.memory.layers import LongTermMemoryReference
from devflow.memory.models import MemoryAccess, MemoryScope
from devflow.memory.ports import LongTermMemoryRetriever
from devflow.application.memory.policy import utc_now as _utc_now
from devflow.infrastructure.sqlite.repositories.memory import rebuild_search_index


class SQLiteLongTermMemoryRetriever(LongTermMemoryRetriever):
    """Share the Planner's selection and revalidation policy without exposing its Run DTOs."""

    def __init__(self, source: WorkspaceExperienceSource, *, access: MemoryAccess,
                 enabled: bool = False, clock: Callable[[], datetime] = _utc_now) -> None:
        if type(enabled) is not bool:
            raise ValueError("Expected a boolean recall setting")
        self._source, self._access = source, access
        self._enabled, self._clock = enabled, clock

    def _search(self, scope: MemoryScope, query: str, limit: int, max_bytes: int,
                mode: Literal["exact", "keyword"]) -> tuple[LongTermMemoryReference, ...]:
        if not self._enabled:
            return ()
        require_workspace_scope(self._access, scope)
        if type(limit) is not int or not 1 <= limit <= 10:
            raise ValueError("Invalid retrieval limit")
        if not isinstance(query, str) or len(query) > 512:
            raise ValueError("Invalid retrieval query")
        items = self._source.search(scope.id, query, limit=min(limit, MAX_WORKSPACE_REFERENCES),
                                    now=self._clock(), max_bytes=max_bytes, mode=mode)
        return tuple(item.as_reference() for item in items)

    def exact_search(self, *, scope: MemoryScope, query: str, limit: int = 5,
                     max_bytes: int = 4096) -> tuple[LongTermMemoryReference, ...]:
        return self._search(scope, query, limit, max_bytes, "exact")

    def keyword_search(self, *, scope: MemoryScope, query: str, limit: int = 5,
                       max_bytes: int = 4096) -> tuple[LongTermMemoryReference, ...]:
        return self._search(scope, query, limit, max_bytes, "keyword")

    def vector_search(self, *, scope: MemoryScope, query: str, limit: int = 5,
                      max_bytes: int = 4096) -> tuple[LongTermMemoryReference, ...]:
        # SQLite has no vector backend. Never relabel a lexical hit as semantic.
        return ()

    def validate_selected(self, *, scope: MemoryScope, selected: Sequence[LongTermMemoryReference],
                          at: datetime) -> bool:
        if not selected:
            return True
        if not self._enabled or len(selected) > MAX_WORKSPACE_REFERENCES:
            return False
        require_workspace_scope(self._access, scope)
        expected = {item.memory_id: item for item in selected}
        if len(expected) != len(selected) or any(
            item.scope != scope or item.selection_reason not in ("exact", "fts_keyword") for item in selected
        ):
            return False
        ids = tuple("memory_reference_" + key.removeprefix("memory_") for key in expected)
        with self._source.database.snapshot() as reader:
            current = self._source.current(reader, scope.id, ids, now=at)
        return len(current) == len(expected) and all(
            item.memory_id in expected and replace(
                item.as_reference(), selection_reason=expected[item.memory_id].selection_reason
            ) == expected[item.memory_id] for item in current.values()
        )

    def rebuild_index(self) -> int:
        """Explicit database maintenance, independent of the automatic recall toggle."""
        with self._source.database.transaction() as tx:\r\n            count = rebuild_search_index(tx)\r\n            tx.commit()\r\n            return count
