"""Persistence capabilities for workspace registration use cases."""

from typing import Any, ContextManager, Protocol


class WorkspaceRecord(Protocol):
    def __getitem__(self, key: str) -> Any: ...


class WorkspaceRegistrationTransaction(Protocol):
    def registered_roots(self) -> tuple[WorkspaceRecord, ...]: ...

    def insert(self, record: dict[str, str]) -> None: ...

    def commit(self) -> None: ...


class WorkspaceRegistrationStore(Protocol):
    def transaction(self) -> ContextManager[WorkspaceRegistrationTransaction]: ...

    def get(self, workspace_id: str) -> WorkspaceRecord | None: ...
