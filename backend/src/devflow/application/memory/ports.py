"""Memory capabilities bound to one snapshot or one write transaction."""

from collections.abc import Sequence
from contextlib import AbstractContextManager
from typing import Literal, Protocol

from devflow.application.common.ports import BusinessUnitOfWork
from devflow.application.memory.models import (
    MemoryCandidate, MemoryDetails, MemoryKind, MemoryRecord, MemoryScope, MemoryStatus, TerminalMemorySource,
    WorkspaceBinding, WorkspaceVersion,
)


class WorkspaceVersionReader(Protocol):
    """Re-observe file bindings without exposing their storage implementation."""

    def capture(self, workspace_id: str, source_paths: Sequence[str]) -> WorkspaceVersion: ...

    def observe(self, binding: WorkspaceBinding, source_paths: Sequence[str]) -> WorkspaceVersion: ...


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


class MemoryCandidateReader(Protocol):
    def terminal(self, scope: MemoryScope, run_id: str) -> TerminalMemorySource: ...

    def proposal(self, scope: MemoryScope, run_id: str, version: int) -> tuple[str, MemoryCandidate] | None: ...

    def list_pending(self, scope: MemoryScope, limit: int) -> tuple[MemoryCandidate, ...]: ...

    def pending_paths(self, scope: MemoryScope, candidate_id: str) -> tuple[str, ...] | None: ...

    def origin(self, scope: MemoryScope, memory_id: str, revision: int) -> TerminalMemorySource | None: ...

    def get(self, scope: MemoryScope, candidate_id: str) -> MemoryCandidate: ...

    def related(self, scope: MemoryScope, details: MemoryDetails) -> tuple[str, tuple[str, int] | None]: ...

    def require_current(self, scope: MemoryScope, version: WorkspaceVersion, sha256: str) -> None: ...


class MemoryCandidateWriter(MemoryCandidateReader, Protocol):
    def insert(
        self, *, candidate_id: str, scope: MemoryScope, source: TerminalMemorySource, workspace_sha256: str,
        version: int, proposal_sha256: str, details: MemoryDetails, related: tuple[str, int] | None,
        review: str, now: str, source_paths: tuple[str, ...],
    ) -> MemoryCandidate: ...

    def finish(
        self, candidate: MemoryCandidate, status: Literal["accepted", "revoked"], result: MemoryRecord | None,
    ) -> None: ...


class MemoryCandidateStore(Protocol):
    def snapshot(self) -> AbstractContextManager[tuple[MemoryReader, MemoryCandidateReader]]: ...

    def transaction(self) -> AbstractContextManager[tuple[BusinessUnitOfWork, MemoryWriter, MemoryCandidateWriter]]: ...
