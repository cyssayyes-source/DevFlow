"""Eligibility and terminal result for cancellation before execution."""

from collections.abc import Callable
from typing import Any, Protocol
from uuid import uuid4

from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.finalize import result_message
from devflow.application.runs.ports import RunRow


class QueuedCancellationLedger(Protocol):
    def has_history(self, run_id: str) -> bool: ...
    def cancel_inputs_and_run(self, run_id: str, reason: str, now: str) -> None: ...
    def finish(self, result: dict[str, Any], now: str) -> None: ...


def never_started(row: RunRow, has_history: Callable[[str], bool]) -> bool:
    if (
        row["status"] != "queued"
        or row["execution_epoch"] != 0
        or row["worker_id"] is not None
        or row["started_at"] is not None
        or row["result_message_id"] is not None
        or row["applied_input_seq"] != 0
        or row["blocking_approval_id"] is not None
        or row["blocking_question_id"] is not None
    ):
        return False
    return not has_history(row["id"])


def cancel_queued(ledger: QueuedCancellationLedger, row: RunRow, now: str) -> dict[str, Any]:
    result = try_cancel_queued(ledger, row, now)
    if result is None:
        raise AdmissionDenied("CANCELLATION_EXECUTION_HISTORY_PRESENT")
    return result


def try_cancel_queued(ledger: QueuedCancellationLedger, row: RunRow, now: str) -> dict[str, Any] | None:
    """Leave ineligible Runs untouched so shutdown can use the active Run path."""
    if not never_started(row, ledger.has_history):
        return None
    run_id = row["id"]
    ledger.cancel_inputs_and_run(run_id, "RUN_CANCELLED_BEFORE_START", now)
    content, message_id = "Cancelled before execution started.", "message_" + uuid4().hex
    ledger.finish(
        result_message(
            message_id=message_id,
            session_id=row["session_id"],
            run_id=run_id,
            projection_id=None,
            summary=content,
            now=now,
            applied_input_seq=row["applied_input_seq"],
            context_revision=row["context_revision"],
        ),
        now,
    )
    return {"run_id": run_id, "status": "cancelled", "run_version": row["version"] + 1, "result_message_id": message_id}
