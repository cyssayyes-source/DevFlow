"""Health facts and lifecycle capabilities exposed to request handlers."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

from devflow.application.runs.admission import AdmissionGate, HealthStatus


T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class HealthSnapshot:
    status: HealthStatus
    revision: int
    durable: bool
    reason_code: str | None
    maintenance_reasons: frozenset[str]

    @property
    def admission(self) -> AdmissionGate:
        return AdmissionGate(self.status, self.maintenance_reasons)


class LifecycleCapability(Protocol):
    def operation(self) -> AbstractContextManager[None]: ...

    def spawn(self, factory: Callable[[], Coroutine[Any, Any, T]]) -> asyncio.Task[T]: ...


class HealthCapability(Protocol):
    @property
    def lifecycle(self) -> LifecycleCapability: ...

    def snapshot(self) -> HealthSnapshot: ...

    def hold(self, owner: str) -> None: ...

    def storage_fault(self, reason_code: str) -> HealthSnapshot: ...
