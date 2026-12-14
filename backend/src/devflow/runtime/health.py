"""Thread-safe local health gate; recovery never silently reopens admission."""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable
from threading import RLock
from weakref import WeakMethod

from devflow.application.runs.admission import AdmissionGate, HealthStatus
from devflow.runtime.lifecycle_gate import LifecycleGate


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


class HealthGate:
    """A revision fences late recovery acknowledgements after a new fault."""

    def __init__(self) -> None:
        self.lifecycle = LifecycleGate()
        self._lock = RLock()
        self._status: HealthStatus = "reconciling"
        self._revision = 0
        self._reason: str | None = "STARTUP_RECONCILE_REQUIRED"
        self._maintenance: set[str] = set()
        self._fault_handlers: list[WeakMethod[Callable[[], None]]] = []

    def register_fault_handler(self, handler: Callable[[], None]) -> None:
        """Track actual owners without extending their lifetime after cleanup."""
        reference = WeakMethod(handler)
        with self._lock:
            self._fault_handlers = [item for item in self._fault_handlers if item() is not None]
            self._fault_handlers.append(reference)
            faulted = self._status == "storage_fault"
        if faulted:
            handler()

    def snapshot(self) -> HealthSnapshot:
        with self._lock:
            return HealthSnapshot(
                self._status, self._revision, False, self._reason,
                frozenset(self._maintenance),
            )

    def storage_fault(self, reason_code: str) -> HealthSnapshot:
        if not reason_code or not reason_code.isascii() or len(reason_code) > 128:
            raise ValueError("A bounded reason code is required")
        with self._lock:
            self._status = "storage_fault"
            self._reason = reason_code
            self._revision += 1
            result = self.snapshot()
            handlers = [handler for reference in self._fault_handlers if (handler := reference()) is not None]
        failures = []
        for handler in handlers:
            try:
                handler()
            except Exception as error:
                failures.append(error)
        if failures:
            raise ExceptionGroup("Storage fault emergency stop failed", failures)
        return result

    def begin_reconcile(self) -> int:
        with self._lock:
            self._status = "reconciling"
            self._reason = "RECONCILE_REQUIRED"
            self._revision += 1
            return self._revision

    def finish_reconcile(self, expected_revision: int) -> bool:
        with self._lock:
            if self._status != "reconciling" or self._revision != expected_revision:
                return False
            self._status = "healthy"
            self._reason = None
            self._revision += 1
            return True

    def hold(self, owner: str) -> None:
        if not owner or len(owner) > 128:
            raise ValueError("A bounded maintenance owner is required")
        with self._lock:
            self._maintenance.add(owner)

    def release(self, owner: str) -> None:
        with self._lock:
            self._maintenance.discard(owner)
