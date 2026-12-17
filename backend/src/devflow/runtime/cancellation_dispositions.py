"""Terminal abandonment preserves facts; it never invents graph consumption."""

from __future__ import annotations

from typing import Any, Literal

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import cancellation_dispositions as disposition_repository
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.ports import GraphIdentity
from devflow.infrastructure.sqlite.repositories.events import append_run_event
from devflow.tools.validation import canonical_bytes


def snapshot_dispositions(tx: SqliteUnitOfWork, identity: GraphIdentity, *,
                          reason: Literal["RUN_CANCELLED", "RUN_FAILED"] = "RUN_CANCELLED") -> dict[str, Any]:
    run = disposition_repository.run_facts(tx, identity.run_id)
    if (run is None or run["execution_epoch"] != identity.execution_epoch
            or run["status"] in {"succeeded", "failed", "cancelled"}
            or (reason == "RUN_CANCELLED" and run["cancel_requested_at"] is None)
            or (reason == "RUN_FAILED" and (run["stop_reason"] is None or run["cancel_requested_at"] is not None))):
        raise AdmissionDenied("CANCELLATION_INTENT_REQUIRED" if reason == "RUN_CANCELLED" else "FAILURE_INTENT_REQUIRED")
    return disposition_repository.snapshot(tx, identity.run_id)


def apply_dispositions(tx: SqliteUnitOfWork, identity: GraphIdentity, expected: dict[str, Any],
                       evidence_ref: str, now: str, *,
                       reason: Literal["RUN_CANCELLED", "RUN_FAILED"] = "RUN_CANCELLED") -> None:
    """Caller must prove retirement and commit the terminal state in this UoW."""
    if snapshot_dispositions(tx, identity, reason=reason) != expected:
        raise AdmissionDenied("CANCELLATION_BASIS_CHANGED")
    if not disposition_repository.terminal_evidence_exists(tx, identity.run_id, evidence_ref):
        raise AdmissionDenied("CANCELLATION_EVIDENCE_REQUIRED")
    for row in expected["approvals"]:
        if row["status"] in {"preparing", "pending", "approved"}:
            disposition_repository.invalidate_approval(tx, row["id"], reason)
            append_run_event(tx, identity.run_id, "approval.invalidated", {"approval_id": row["id"],
                "approval_revision": row["revision"], "version": row["version"] + 1, "reason": reason}, now)
    for row in expected["questions"]:
        if row["status"] in {"preparing", "pending"}:
            disposition_repository.withdraw_question(tx, row["id"], reason)
            append_run_event(tx, identity.run_id, "question.withdrawn", {"question_id": row["id"],
                "question_revision": row["revision"], "version": row["version"] + 1,
                "status": "withdrawn", "reason": reason}, now)
    uncertain: list[tuple[int, int]] = []
    for row in expected["input_applications"]:
        disposition_reason = "APPLICATION_UNCONFIRMED" if row["dispatch_segment_id"] is not None else reason
        if disposition_reason == "APPLICATION_UNCONFIRMED":
            uncertain.append((row["from_seq"], row["to_seq"]))
        evidence = canonical_bytes({"disposition": "abandoned", "reason": disposition_reason,
                                    "terminal_evidence_ref": evidence_ref}).decode()
        disposition_repository.abandon_application(tx, row["id"], evidence)
    for row in expected["run_input_entries"]:
        disposition_reason = "APPLICATION_UNCONFIRMED" if any(start <= row["input_seq"] <= end for start, end in uncertain) else reason
        disposition_repository.mark_input_not_applied(tx, row["id"], disposition_reason)
        append_run_event(tx, identity.run_id, "input.not_applied", {"input_id": row["id"], "input_seq": row["input_seq"],
            "status": "not_applied", "reason": disposition_reason}, now)
    # The original resume intents and settled flags remain historical facts.
    disposition_repository.clear_blocking_waits(tx, identity.run_id)
