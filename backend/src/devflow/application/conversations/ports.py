"""Session persistence capabilities for caller-owned transactions."""

from contextlib import AbstractContextManager
from typing import Any, Protocol

from devflow.application.common.ports import BusinessUnitOfWork


class SessionWriter(Protocol):
    def workspace_exists(self, workspace_id: str) -> bool: ...

    def create(self, session: dict[str, Any]) -> None: ...


class ConversationStore(Protocol):
    def transaction(self) -> AbstractContextManager[tuple[BusinessUnitOfWork, SessionWriter]]: ...
