"""Trusted local-index management capability consumed by API adapters."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from devflow.tools.executor import ExecutionControl


class LocalIndexManagementPort(Protocol):
    @property
    def database(self) -> object: ...

    @property
    def ownership_guard(self) -> Callable[[], None]: ...

    def require_held(self) -> None: ...

    def status(self) -> dict[str, Any]: ...

    def set_enabled(self, enabled: bool, *, expected_revision: int | None = None) -> dict[str, Any]: ...

    def select_model(
        self, selected_path: str, *, control: ExecutionControl, expected_revision: int | None = None
    ) -> dict[str, Any]: ...

    async def download(
        self, *, confirmed: bool, control: ExecutionControl, expected_revision: int | None = None
    ) -> dict[str, Any]: ...

    def cancel_download(self) -> dict[str, Any]: ...
