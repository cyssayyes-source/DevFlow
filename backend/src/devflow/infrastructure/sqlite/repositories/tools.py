"""Tool ledger queries. The caller owns snapshot and transaction lifetimes."""

from dataclasses import dataclass
import sqlite3
from typing import Any

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import runs, tool_catalog
from devflow.infrastructure.sqlite.repositories.events import append_run_event

from devflow.application.tool_execution.planning import PlannedCall
from devflow.application.tool_execution.settle import AdoptionBasis, CallReceipt


def receipt(connection: sqlite3.Connection, call_id: str) -> CallReceipt | None:
    row = connection.execute(
        """SELECT c.request, c.request_hash, c.status, c.result, c.adopted,
                  c.result_projection_id, o.id AS observation_id
             FROM tool_calls c LEFT JOIN tool_observations o ON o.call_id = c.id
            WHERE c.id = ?""",
        (call_id,),
    ).fetchone()
    if row is None:
        return None
    return CallReceipt(
        row["request"], row["request_hash"], row["status"], row["result"],
        bool(row["adopted"]), row["result_projection_id"], row["observation_id"],
    )


@dataclass(frozen=True, slots=True)
class ToolLedger:
    tx: SqliteUnitOfWork

    def existing(self, call_id: str) -> sqlite3.Row | None:
        return tool_call(self.tx, call_id)

    def plan(self, call: PlannedCall, payload: dict[str, Any]) -> None:
        self.tx.execute(
            "INSERT INTO tool_calls (id,run_id,execution_epoch,worker_id,request_hash,request,tool_id,tool_version,tool_ref,"
            "operation,based_input_seq,context_revision,arguments_artifact_id,source_artifact_id,status,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'planned',?)",
            (call.call_id, call.run_id, call.epoch, call.worker_id, call.request_hash, call.request,
             call.tool_id, call.version, call.tool_ref, call.operation, call.input_seq, call.revision,
             call.arguments_id, call.source_id, call.now),
        )
        advance_version(self.tx, call.run_id)
        append_run_event(self.tx, call.run_id, "tool.planned", payload, call.now)

    def started(self, run_id: str, call_id: str, epoch: int, now: str) -> None:
        advance_version(self.tx, run_id)
        append_run_event(self.tx, run_id, "tool.started", {"call_id": call_id, "execution_epoch": epoch}, now)

    def has_unsettled_call(self, run_id: str) -> bool:
        return self.tx.execute(
            "SELECT 1 FROM tool_calls WHERE run_id=? AND status IN ('started','unknown')",
            (run_id,),
        ).fetchone() is not None

    def start(self, call_id: str, reservation_id: str, invocation: str, started_at: str) -> bool:
        changed = self.tx.execute(
            "UPDATE tool_calls SET status='started',reservation_id=?,invocation=?,started_at=? "
            "WHERE id=? AND status='planned'",
            (reservation_id, invocation, started_at, call_id),
        )
        return changed.rowcount == 1

    def finish(self, call_id: str, status: str, result: str, projection_id: str,
               adopted: bool, finished_at: str) -> None:
        self.tx.execute(
            "UPDATE tool_calls SET status=?,result=?,result_projection_id=?,adopted=?,finished_at=? WHERE id=?",
            (status, result, projection_id, int(adopted), finished_at, call_id),
        )

    def record_observation(
        self, *, observation_id: str, call_id: str, run_id: str, epoch: int,
        input_seq: int, revision: int, data_id: str, evidence_id: str,
        truncated: bool, adopted: bool, created_at: str,
    ) -> None:
        self.tx.execute(
            "INSERT INTO tool_observations VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (observation_id, call_id, run_id, epoch, input_seq, revision,
             data_id, evidence_id, int(truncated), int(adopted), created_at),
        )

    def completed(self, run_id: str, payload: dict[str, Any], now: str) -> None:
        advance_version(self.tx, run_id)
        append_run_event(self.tx, run_id, "tool.completed", payload, now)


def tool_call(reader: sqlite3.Connection | SqliteUnitOfWork, call_id: str) -> sqlite3.Row | None:
    # An ID owned by a different Run must not appear absent to review-only callers.
    row: sqlite3.Row | None = reader.execute("SELECT * FROM tool_calls WHERE id=?", (call_id,)).fetchone()
    return row


def tool_call_for_run(
    reader: sqlite3.Connection | SqliteUnitOfWork, call_id: str, run_id: str,
) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT * FROM tool_calls WHERE id=? AND run_id=?", (call_id, run_id)
    ).fetchone()
    return row


def latest_adopted_observation(
    reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str, tool_ref: str,
) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT * FROM tool_calls WHERE run_id=? AND tool_ref=? AND operation='observe' "
        "AND status='succeeded' AND adopted=1 ORDER BY finished_at DESC,id DESC LIMIT 1",
        (run_id, tool_ref),
    ).fetchone()
    return row


def has_unsettled_calls(reader: sqlite3.Connection | SqliteUnitOfWork) -> bool:
    return reader.execute(
        "SELECT 1 FROM tool_calls WHERE status IN ('planned','started','unknown') LIMIT 1"
    ).fetchone() is not None


def source_artifact(
    reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str, artifact_id: str
) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT content_hash,size,classification,kind FROM artifacts WHERE id=? AND run_id=?",
        (artifact_id, run_id),
    ).fetchone()
    return row


def artifact_reference(reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str, artifact_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT content_hash,size,classification FROM artifacts WHERE id=? AND run_id=?",
        (artifact_id, run_id),
    ).fetchone()
    return row


def artifact_record(
    reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str, artifact_id: str,
) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT id,content_hash,size,classification FROM artifacts WHERE id=? AND run_id=?",
        (artifact_id, run_id),
    ).fetchone()
    return row


def run(reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    return row


def policy(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT config_hash,execution_policy_digest FROM run_configurations WHERE run_id=?", (run_id,)
    ).fetchone()
    return row


def group_is_closed(tx: SqliteUnitOfWork, call_id: str, run_id: str) -> bool:
    return tx.execute(
        "SELECT 1 FROM tool_group_closures WHERE call_id=? AND run_id=?", (call_id, run_id)
    ).fetchone() is not None


def group_closure(tx: SqliteUnitOfWork, call_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT reason,evidence_ref FROM tool_group_closures WHERE call_id=?", (call_id,)
    ).fetchone()
    return row


def group_result(tx: SqliteUnitOfWork, group_ref: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT evidence_ref,document FROM tool_group_results WHERE group_ref=?", (group_ref,)
    ).fetchone()
    return row


def insert_group_result(
    tx: SqliteUnitOfWork, *, group_ref: str, run_id: str, evidence_ref: str, document: str, created_at: str,
) -> None:
    tx.execute(
        "INSERT INTO tool_group_results VALUES (?,?,?,?,?)",
        (group_ref, run_id, evidence_ref, document, created_at),
    )


def registered_group_result(
    tx: SqliteUnitOfWork, group_ref: str, run_id: str, evidence_ref: str,
) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.document,a.kind,a.content_hash,a.size,a.classification "
        "FROM tool_group_results r JOIN artifacts a ON a.id=r.evidence_ref AND a.run_id=r.run_id "
        "WHERE r.group_ref=? AND r.run_id=? AND r.evidence_ref=?",
        (group_ref, run_id, evidence_ref),
    ).fetchone()
    return row


def insert_group_closure(
    tx: SqliteUnitOfWork, *, call_id: str, group_ref: str, run_id: str,
    reason: str, evidence_ref: str, created_at: str,
) -> None:
    tx.execute(
        "INSERT INTO tool_group_closures VALUES (?,?,?,?,?,?)",
        (call_id, group_ref, run_id, reason, evidence_ref, created_at),
    )


def complete_unstarted_call(
    tx: SqliteUnitOfWork, *, call_id: str, status: str, result: str,
    projection_id: str, finished_at: str,
) -> bool:
    changed = tx.execute(
        "UPDATE tool_calls SET status=?,result=?,result_projection_id=?,finished_at=? "
        "WHERE id=? AND status='planned'",
        (status, result, projection_id, finished_at, call_id),
    )
    return changed.rowcount == 1


def retirement_calls(reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> list[sqlite3.Row]:
    rows: list[sqlite3.Row] = reader.execute(
        "SELECT id,execution_epoch,worker_id,request_hash,reservation_id,status,result,result_projection_id,"
        "adopted,finished_at FROM tool_calls WHERE run_id=? ORDER BY id", (run_id,)
    ).fetchall()
    return rows


def cancellation_basis(connection: sqlite3.Connection, call_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = connection.execute(
        "SELECT c.*,k.config_snapshot,r.worker_id AS current_worker,"
        "r.execution_epoch AS current_epoch FROM tool_calls c JOIN runs r ON r.id=c.run_id "
        "JOIN run_configurations k ON k.run_id=c.run_id WHERE c.id=?", (call_id,)
    ).fetchone()
    return row


def advance_version(tx: SqliteUnitOfWork, run_id: str) -> None:
    tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (run_id,))


def audit_hook(tx: SqliteUnitOfWork, call_id: str, name: str, phase: str, outcome: str, reason: str | None,
               evidence: str | None, now: str) -> None:
    tx.execute(
        "INSERT INTO tool_hook_audit (call_id,hook_id,phase,outcome,reason_code,evidence_ref,occurred_at) VALUES (?,?,?,?,?,?,?)",
        (call_id, name, phase, outcome, reason, evidence, now),
    )


def set_projection(tx: SqliteUnitOfWork, call_id: str, projection_id: str) -> None:
    tx.execute("UPDATE tool_calls SET arguments_projection_id=? WHERE id=?", (projection_id, call_id))


def availability(tx: SqliteUnitOfWork, tool_id: str, version: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT status,revision FROM tool_availability WHERE tool_id=? AND version=?", (tool_id, version)
    ).fetchone()
    return row


def adoption_basis(tx: SqliteUnitOfWork, run_id: str) -> AdoptionBasis | None:
    row = tx.execute(
        "SELECT status,execution_epoch,worker_id,cancel_requested_at,stop_reason,received_input_seq,"
        "applied_input_seq,context_revision,blocking_approval_id,blocking_question_id FROM runs WHERE id=?",
        (run_id,),
    ).fetchone()
    return None if row is None else AdoptionBasis(**row)


@dataclass(frozen=True, slots=True)
class SqliteAdmissionLedger:
    tx: SqliteUnitOfWork

    def run(self, run_id: str) -> sqlite3.Row | None:
        return run(self.tx, run_id)

    def claimed(self, workspace_id: str, run_id: str) -> bool:
        return runs.has_claim(self.tx, workspace_id, run_id)

    def policy(self, run_id: str) -> sqlite3.Row | None:
        return policy(self.tx, run_id)

    def source(self, run_id: str, artifact_id: str) -> sqlite3.Row | None:
        return source_artifact(self.tx, run_id, artifact_id)

    def definition(self, tool_id: str, version: int, owner_id: str) -> sqlite3.Row | None:
        return tool_catalog.tool_definition(self.tx, tool_id, version, owner_id)
