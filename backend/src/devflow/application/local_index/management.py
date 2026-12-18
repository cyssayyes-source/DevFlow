"""Local model management commands for the trusted settings boundary."""

import asyncio
from collections.abc import Callable, Mapping
from time import monotonic
from typing import Any

from devflow.application.common.errors import StorageError
from devflow.application.common.health import HealthCapability
from devflow.application.local_index.ports import LocalIndexManagementPort
from devflow.tools.executor import ExecutionControl


async def _worker[T](work: Callable[[], T]) -> T:
    """Keep the caller's lifecycle operation open until the original thread exits."""
    task = asyncio.create_task(asyncio.to_thread(work))
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break
    result = task.result()
    if cancelled:
        raise asyncio.CancelledError
    return result


class LocalIndexCommands:
    """Run settings operations after desktop authentication and admission."""

    def __init__(self, management: LocalIndexManagementPort, health: HealthCapability) -> None:
        self._management = management
        self._health = health

    def _stopping(self) -> bool:
        try:
            self._management.require_held()
        except StorageError:
            return True
        return self._health.snapshot().status != "healthy"

    async def execute(self, operation: str, request: Mapping[str, Any]) -> dict[str, Any]:
        revision = request.get("expected_settings_revision")
        if operation == "download":
            return await self._management.download(
                confirmed=request["confirmed"],
                control=ExecutionControl(monotonic() + 1800, self._stopping),
                expected_revision=revision,
            )
        if operation == "select-model":
            control = ExecutionControl(monotonic() + 120, self._stopping)
            return await _worker(
                lambda: self._management.select_model(
                    request["native_selected_path"], control=control, expected_revision=revision
                )
            )
        if operation == "set-enabled":
            return await _worker(lambda: self._management.set_enabled(request["enabled"], expected_revision=revision))
        if operation == "cancel-download":
            return await _worker(self._management.cancel_download)
        if operation == "status":
            return await _worker(self._management.status)
        raise ValueError("Unknown local-index management operation")
