"""Startup and shutdown of Runs without an active execution owner."""

from typing import Protocol

from devflow.application.common.errors import StorageError
from devflow.application.runs.ports import RunRow
from devflow.application.runs.queued_cancellation import QueuedCancellationLedger, try_cancel_queued


class RunTransitions(Protocol):
    def recovering(self, run_id: str, previous: str) -> None: ...
    def require_recovery(self, run_id: str, reason: str) -> None: ...
    def request_cancellation(self, run_id: str, previous: str) -> None: ...


def reconcile_run(transitions: RunTransitions, row: RunRow, *, has_claim: bool) -> None:
    """Never resume or release an execution claim solely on process restart."""
    status = row["status"]
    if status == "queued":
        if has_claim or row["execution_epoch"] != 0:
            raise StorageError("Queued Run has inconsistent execution ownership")
        return
    if status == "recovery_required":
        return
    if status != "recovering":
        transitions.recovering(row["id"], status)
    transitions.require_recovery(row["id"], "RESTART_REQUIRES_EXECUTION_RECONCILIATION")


def stage_shutdown(
    transitions: RunTransitions, queued: QueuedCancellationLedger, row: RunRow, now: str,
) -> None:
    """Only a verified never-started Run may finish without its original owner."""
    if try_cancel_queued(queued, row, now) is not None:
        return
    if row["status"] == "cancelling" and row["cancel_requested_at"] is not None:
        return
    transitions.request_cancellation(row["id"], row["status"])
