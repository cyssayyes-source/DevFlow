"""Claim an eligible queued run in the scheduler's transaction."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from devflow.application.common.errors import AdmissionDenied


@dataclass(frozen=True, slots=True)
class SchedulingFacts:
    workspace_id: str
    graph_thread_id: str
    execution_epoch: int
    graph_version: str
    state_schema_version: int
    status: str
    pause_status: str
    cancel_requested_at: str | None
    stop_reason: str | None


class SchedulingLedger(Protocol):
    def facts(self, run_id: str) -> SchedulingFacts | None: ...

    def busy(self, workspace_id: str) -> bool: ...

    def claim(self, workspace_id: str, run_id: str, worker_id: str, started: str, expires: str) -> bool: ...


def schedule(
    ledger: SchedulingLedger, run_id: str, worker_id: str, now: datetime, *,
    authorize: Callable[[], None], require_time: Callable[[], None],
    stamp: Callable[[datetime], str],
) -> SchedulingFacts:
    facts = ledger.facts(run_id)
    if facts is None:
        raise AdmissionDenied("RUN_CONFIGURATION_UNAVAILABLE")
    authorize()
    if facts.status != "queued" or facts.pause_status != "active":
        raise AdmissionDenied("RUN_NOT_QUEUED")
    if facts.cancel_requested_at is not None or facts.stop_reason is not None:
        raise AdmissionDenied("RUN_STOPPING")
    require_time()
    if ledger.busy(facts.workspace_id):
        raise AdmissionDenied("WORKSPACE_BUSY")
    if not ledger.claim(facts.workspace_id, run_id, worker_id, stamp(now), stamp(now + timedelta(seconds=30))):
        raise AdmissionDenied("RUN_NOT_QUEUED")
    return facts
