"""Read-only workbench projection port consumed by the API layer."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal, Protocol

from devflow.application.runs.ports import RunRow

Collection = Literal["workspaces", "sessions"]


class WorkbenchStore(Protocol):
    def page(self, collection: Collection, position: tuple[int, int] | None,
             count: int) -> tuple[int, Sequence[RunRow]]:
        """Read the membership ceiling and bounded rows from the same snapshot."""
        ...


class WorkbenchReadQueries(Protocol):
    def workspaces(self, *, cursor: str | None = None, limit: int = 50) -> dict[str, Any]: ...

    def sessions(self, *, cursor: str | None = None, limit: int = 50) -> dict[str, Any]: ...
