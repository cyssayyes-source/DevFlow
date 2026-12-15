"""Terminal abandonment preserves facts; it never invents graph consumption."""

from __future__ import annotations

from typing import Any, Literal

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.ports import GraphIdentity
from devflow.infrastructure.sqlite.repositories.events import append_run_event
from devflow.tools.validation import canonical_bytes


def snapshot_dispositions(tx: SqliteUnitOfWork, identity: GraphIdentity, *,
                          reason: Literal["RUN_CANCELLED", "RUN_FAILED"] = "RUN_CANCELLED") -> dict[str, Any]:
    run = tx.execute("SELECT execution_epoch,cancel_requested_at,stop_reason,status FROM runs WHERE id=?",
                     (identity.run_id,)).fetchone()
    if (run is None or run["execution_epoch"] != identity.execution_epoch
            or run["status"] in {"succeeded", "failed", "cancelled"}
            or (reason == "RUN_CANCELLED" and run["cancel_requested_at"] is None)
            or (reason == "RUN_FAILED" and (run["stop_reason"] is None or run["cancel_requested_at"] is not None))):
        raise AdmissionDenied("CANCELLATION_INTENT_REQUIRED" if reason == "RUN_CANCELLED" else "FAILURE_INTENT_REQUIRED")
    facts: dict[str, Any] = {}
    for table, predicate in (
        ("approvals", "settled=0"), ("questions", "settled=0"),
        ("run_input_entries", "status='received'"), ("input_applications", "status='prepared'"),
    ):
        facts[table] = [dict(row) for row in tx.execute(
            f"SELECT * FROM {table} WHERE run_id=? AND {predicate} ORDER BY rowid", (identity.run_id,)).fetchall()]
    for table, parent, column in (("human_resume_intents", "approvals", "approval_id"),
                                   ("question_resume_intents", "questions", "question_id")):
        facts[table] = [dict(row) for row in tx.execute(
            f"SELECT i.* FROM {table} i JOIN {parent} w ON w.id=i.{column} "
            "WHERE w.run_id=? AND i.status<>'settled' ORDER BY i.rowid", (identity.run_id,)).fetchall()]
    return facts


def apply_dispositions(tx: SqliteUnitOfWork, identity: GraphIdentity, expected: dict[str, Any],
                       evidence_ref: str, now: str, *,
                       reason: Literal["RUN_CANCELLED", "RUN_FAILED"] = "RUN_CANCELLED") -> None:
    """Caller must prove retirement and commit the terminal state in this UoW."""
    if snapshot_dispositions(tx, identity, reason=reason) != expected:
        raise AdmissionDenied("CANCELLATION_BASIS_CHANGED")
    if tx.execute("SELECT 1 FROM artifacts WHERE id=? AND run_id=? AND kind='run_terminal_evidence' "
                  "AND classification='restricted_raw'", (evidence_ref, identity.run_id)).fetchone() is None:
        raise AdmissionDenied("CANCELLATION_EVIDENCE_REQUIRED")
    for row in expected["approvals"]:
        if row["status"] in {"preparing", "pending", "approved"}:
            tx.execute("UPDATE approvals SET status='invalidated',version=version+1,invalidation_reason=? WHERE id=?",
                       (reason, row["id"]))
            append_run_event(tx, identity.run_id, "approval.invalidated", {"approval_id": row["id"],
                "approval_revision": row["revision"], "version": row["version"] + 1, "reason": reason}, now)
    for row in expected["questions"]:
        if row["status"] in {"preparing", "pending"}:
            tx.execute("UPDATE questions SET status='withdrawn',version=version+1,invalidation_reason=? WHERE id=?",
                       (reason, row["id"]))
            append_run_event(tx, identity.run_id, "question.withdrawn", {"question_id": row["id"],
                "question_revision": row["revision"], "version": row["version"] + 1,
                "status": "withdrawn", "reason": reason}, now)
    uncertain: list[tuple[int, int]] = []
    for row in expected["input_applications"]:
        disposition_reason = "APPLICATION_UNCONFIRMED" if row["dispatch_segment_id"] is not None else reason
        if disposition_reason == "APPLICATION_UNCONFIRMED":
            uncertain.append((row["from_seq"], row["to_seq"]))
        tx.execute("UPDATE input_applications SET status='abandoned',evidence=? WHERE id=?", (
            canonical_bytes({"disposition": "abandoned", "reason": disposition_reason, "terminal_evidence_ref": evidence_ref}).decode(),
            row["id"]))
    for row in expected["run_input_entries"]:
        disposition_reason = "APPLICATION_UNCONFIRMED" if any(start <= row["input_seq"] <= end for start, end in uncertain) else reason
        tx.execute("UPDATE run_input_entries SET status='not_applied',not_applied_reason=? WHERE id=?", (disposition_reason, row["id"]))
        append_run_event(tx, identity.run_id, "input.not_applied", {"input_id": row["id"], "input_seq": row["input_seq"],
            "status": "not_applied", "reason": disposition_reason}, now)
    # The original resume intents and settled flags remain historical facts.
    tx.execute("UPDATE runs SET blocking_approval_id=NULL,blocking_question_id=NULL WHERE id=?", (identity.run_id,))
