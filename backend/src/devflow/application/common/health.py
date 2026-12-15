"""Health capability consumed by adapters without importing runtime owners."""

from __future__ import annotations

from typing import Any, Protocol


class HealthCapability(Protocol):
    lifecycle: Any

    def snapshot(self) -> Any: ...

    def hold(self, owner: str) -> Any: ...

    def storage_fault(self, reason_code: str) -> Any: ...
