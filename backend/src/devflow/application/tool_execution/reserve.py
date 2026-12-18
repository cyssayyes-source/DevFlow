"""Reserve a single native invocation inside the caller's audited transaction."""

from collections.abc import Callable
from typing import Protocol

from devflow.application.common.errors import AdmissionDenied


class ReservationLedger(Protocol):
    def has_unsettled_call(self, run_id: str) -> bool: ...

    def started(self, run_id: str, call_id: str, epoch: int, now: str) -> None: ...

    def start(self, call_id: str, reservation_id: str, invocation: str, started_at: str) -> bool: ...


def reserve(
    ledger: ReservationLedger,
    *,
    run_id: str,
    epoch: int,
    call_id: str,
    reservation_id: str,
    invocation: str,
    stopped: Callable[[], bool],
    before_start: Callable[[], None],
    timestamp: Callable[[], str],
) -> None:
    if stopped():
        raise AdmissionDenied("TOOL_CANCELLED")
    if ledger.has_unsettled_call(run_id):
        raise AdmissionDenied("TOOL_CALL_UNSETTLED")
    before_start()
    if not ledger.start(call_id, reservation_id, invocation, timestamp()):
        raise AdmissionDenied("TOOL_CALL_UNSETTLED")
    ledger.started(run_id, call_id, epoch, timestamp())
