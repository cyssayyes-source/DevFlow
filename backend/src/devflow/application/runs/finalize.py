"""Failed and cancelled run transitions and their formal result messages."""

from collections.abc import Callable, Sequence
import hashlib
from typing import Any, Literal, Protocol

from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.ports import RunRow


def intermediate_status(origin: str, outcome: Literal["cancelled", "failed"]) -> str | None:
    if outcome == "cancelled" and origin != "cancelling":
        return "cancelling"
    if outcome == "failed" and origin == "recovery_required":
        return "recovering"
    return None


def result_message(
    *,
    message_id: str,
    session_id: str,
    run_id: str,
    projection_id: str | None,
    summary: str,
    now: str,
    applied_input_seq: int,
    context_revision: int,
) -> dict[str, Any]:
    return {
        "id": message_id,
        "session_id": session_id,
        "run_id": run_id,
        "role": "assistant",
        "status": "final",
        "version": 1,
        **({"content_ref": projection_id} if projection_id is not None else {"content": summary}),
        "content_hash": hashlib.sha256(summary.encode()).hexdigest(),
        "content_offset": len(summary),
        "created_at": now,
        "source_model_step_id": None,
        "source_attempt_id": None,
        "source_input_entry_id": None,
        "based_input_seq": applied_input_seq,
        "context_revision": context_revision,
        "usage_class": "run_result",
        "superseded_reason": None,
    }


def require_settled(
    prefix: str,
    processes: Sequence[RunRow],
    files: Sequence[RunRow],
    account: RunRow | None,
) -> None:
    """Reject terminal transitions while execution evidence is incomplete."""
    if any(
        row["reservation_id"] is not None and (row["disposed"] != 1 or row["outcome"] in {None, "unknown"})
        for row in processes
    ):
        raise AdmissionDenied(prefix + "_PROCESS_UNSETTLED")
    if any(row["status"] in {"planned", "started", "unknown"} for row in files):
        raise AdmissionDenied(prefix + "_FILE_UNSETTLED")
    if account is not None and (account["reserved_tokens"] != 0 or account["reserved_seconds"] != 0):
        raise AdmissionDenied(prefix + "_BUDGET_UNSETTLED")


class TerminalWrites(Protocol):
    def advance_version(self) -> None: ...
    def transition(self, status: str) -> None: ...
    def finish(self, outcome: str, now: str, validation_status: str) -> None: ...
    def bind_result(self, message_id: str) -> None: ...
    def event(self, kind: str, payload: dict[str, Any], now: str) -> None: ...
    def release_claim(self, workspace_id: str) -> bool: ...
    def receipt(self, identity: dict[str, Any], response: dict[str, Any], now: str) -> None: ...


def stage_terminal(
    ledger: TerminalWrites,
    *,
    identity: dict[str, Any],
    run: RunRow,
    outcome: Literal["failed", "cancelled"],
    validation_status: str,
    now: str,
    evidence_id: str,
    projection_id: str,
    summary: str,
    message_id: str,
    dispose: Callable[[], None],
    create_message: Callable[[dict[str, Any]], object],
    retire: Callable[[], None] | None,
) -> dict[str, Any]:
    """Stage the ordered audit trail in one caller-owned transaction."""
    ledger.advance_version()
    origin = run["status"]
    intermediate = intermediate_status(origin, outcome)
    if intermediate is not None:
        ledger.transition(intermediate)
        ledger.event("run.status_changed", {"from": origin, "to": intermediate}, now)
        origin = intermediate
    dispose()
    ledger.finish(outcome, now, validation_status)
    create_message(
        result_message(
            message_id=message_id,
            session_id=run["session_id"],
            run_id=identity["run_id"],
            projection_id=projection_id,
            summary=summary,
            now=now,
            applied_input_seq=run["applied_input_seq"],
            context_revision=run["context_revision"],
        )
    )
    ledger.bind_result(message_id)
    if retire is not None:
        retire()
    ledger.event("run.status_changed", {"from": origin, "to": outcome}, now)
    ledger.event(
        "run.finished",
        {
            "status": outcome,
            "validation_status": validation_status,
            "finished_at": now,
            "result_message_id": message_id,
        },
        now,
    )
    if not ledger.release_claim(run["workspace_id"]):
        raise AdmissionDenied("WORKSPACE_CLAIM_CONFLICT")
    response = {
        "run_id": identity["run_id"],
        "status": outcome,
        "result_message_id": message_id,
        "evidence_ref": evidence_id,
    }
    ledger.receipt(identity, response, now)
    return response
