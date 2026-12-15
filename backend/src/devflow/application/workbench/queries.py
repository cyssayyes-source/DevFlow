"""Read-only workbench projection port consumed by the API layer."""

from __future__ import annotations

from typing import Any, Protocol


class WorkbenchReadQueries(Protocol):
    def workspaces(self, *, cursor: str | None = None, limit: int = 50) -> dict[str, Any]: ...

    def sessions(self, *, cursor: str | None = None, limit: int = 50) -> dict[str, Any]: ...
