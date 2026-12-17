"""Run cancellation commands and outstanding tool work in caller-owned scopes."""

from dataclasses import dataclass
import sqlite3
from typing import Any, cast

from devflow.infrastructure.sqlite.repositories.messages import MessageRepository
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories.events import append_run_event


@dataclass(frozen=True, slots=True)
class SqliteCancellationLedger:
    tx: SqliteUnitOfWork
    run_id: str

    def prior(self, key: str, request: dict[str, Any]) -> dict[str, Any] | None:
        receipt = self.tx.find_receipt("cancel:" + self.run_id, key, request)
        return None if receipt is None else cast(dict[str, Any], receipt.response_body)

    def mark_cancelling(self, previous: str, now: str) -> None:
        self.tx.execute(
            "UPDATE runs SET status='cancelling',cancel_requested_at=coalesce(cancel_requested_at,?),"
            "version=version+1 WHERE id=?",
            (now, self.run_id),
        )
        if previous != "cancelling":
            append_run_event(self.tx, self.run_id, "run.status_changed", {"from": previous, "to": "cancelling"}, now)

    def store(self, key: str, request: dict[str, Any], code: int, response: dict[str, Any], now: str) -> None:
        self.tx.store_receipt("cancel:" + self.run_id, key, request, code, response, now)


def require_recovery(tx: SqliteUnitOfWork, run_id: str, code: str) -> None:
    tx.execute(
        "UPDATE runs SET status='recovery_required',recovery_reason=?,version=version+1 WHERE id=?", (code, run_id)
    )


def planned_calls(connection: sqlite3.Connection, run_id: str) -> list[str]:
    rows = connection.execute(
        "SELECT c.id FROM tool_calls c LEFT JOIN process_plans p ON p.call_id=c.id "
        "WHERE c.run_id=? AND c.reservation_id IS NULL AND (c.status='planned' OR "
        "(p.call_id IS NOT NULL AND c.status IN ('cancelled','denied'))) ORDER BY c.rowid",
        (run_id,),
    ).fetchall()
    return [row["id"] for row in rows]


def has_execution_history(tx: SqliteUnitOfWork, run_id: str) -> bool:
    for table in (
        "workspace_claims",
        "run_backend_owners",
        "graph_segments",
        "model_steps",
        "model_attempts",
        "tool_calls",
        "approvals",
        "questions",
        "input_applications",
        "active_time_intervals",
    ):
        if tx.execute(f"SELECT 1 FROM {table} WHERE run_id=? LIMIT 1", (run_id,)).fetchone():
            return True
    return (
        tx.execute(
            "SELECT 1 FROM run_input_entries WHERE run_id=? AND status<>'received' LIMIT 1", (run_id,)
        ).fetchone()
        is not None
    )


def shutdown_receipt(tx: SqliteUnitOfWork, run_id: str, key: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT response_body,response_status FROM command_receipts WHERE scope=? AND idempotency_key=?",
        ("cancel:" + run_id, key),
    ).fetchone()
    return row


def active_runs(tx: SqliteUnitOfWork) -> list[sqlite3.Row]:
    rows: list[sqlite3.Row] = tx.execute(
        "SELECT * FROM runs WHERE status IN ('queued','running','cancelling','recovering','recovery_required') ORDER BY id"
    ).fetchall()
    return rows


def active_run(reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> bool:
    return reader.execute(
        "SELECT 1 FROM runs WHERE id=? AND status IN ('queued','running','cancelling','recovering','recovery_required')",
        (run_id,),
    ).fetchone() is not None


def shutdown_clear(connection: sqlite3.Connection) -> bool:
    checks = (
        "SELECT 1 FROM runs WHERE status NOT IN ('succeeded','failed','cancelled')",
        "SELECT 1 FROM workspace_claims",
        "SELECT 1 FROM graph_segments WHERE status IN ('reserved','unknown')",
        "SELECT 1 FROM model_attempts WHERE local_retirement_ref IS NULL",
        "SELECT 1 FROM tool_calls WHERE status IN ('planned','started','unknown')",
        "SELECT 1 FROM process_plans p JOIN tool_calls c ON c.id=p.call_id "
        "LEFT JOIN process_results r USING(call_id) WHERE c.reservation_id IS NOT NULL "
        "AND (r.call_id IS NULL OR r.disposed<>1 OR r.outcome='unknown')",
        "SELECT 1 FROM file_changes WHERE status IN ('planned','started','unknown')",
        "SELECT 1 FROM budget_accounts WHERE reserved_tokens<>0 OR reserved_seconds<>0",
        "SELECT 1 FROM active_time_intervals WHERE status='open'",
    )
    return all(connection.execute(query + " LIMIT 1").fetchone() is None for query in checks)


def completion_blocker(tx: SqliteUnitOfWork, run_id: str) -> str | None:
    checks = (
        ("graph_segments", "status<>'settled'"),
        ("model_attempts", "local_retirement_ref IS NULL"),
        ("tool_calls", "status IN ('planned','started','unknown')"),
        ("input_applications", "status NOT IN ('confirmed','abandoned')"),
        ("approvals", "settled=0"),
        ("questions", "settled=0"),
    )
    for table, predicate in checks:
        if tx.execute(f"SELECT 1 FROM {table} WHERE run_id=? AND {predicate} LIMIT 1", (run_id,)).fetchone():
            return table
    if tx.execute(
        "SELECT 1 FROM process_plans p JOIN tool_calls c ON c.id=p.call_id "
        "LEFT JOIN process_results r USING(call_id) WHERE p.run_id=? AND c.reservation_id IS NOT NULL "
        "AND (r.call_id IS NULL OR r.disposed<>1 OR r.outcome='unknown') LIMIT 1", (run_id,)
    ).fetchone():
        return "process_results"
    if tx.execute(
        "SELECT 1 FROM file_changes f JOIN change_sets s ON s.id=f.change_set_id "
        "WHERE s.run_id=? AND f.status IN ('planned','started','unknown') LIMIT 1", (run_id,)
    ).fetchone():
        return "file_changes"
    return None


def terminal_result(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT status,result_message_id FROM runs WHERE id=?", (run_id,)
    ).fetchone()
    return row


def record_validation_assessment(
    tx: SqliteUnitOfWork, run_id: str, evidence_ref: str, status: str, policy_hash: str | None, now: str
) -> None:
    tx.execute(
        "INSERT INTO run_validation_assessments VALUES (?,?,?,?,?)",
        (run_id, evidence_ref, status, policy_hash, now),
    )


def set_terminal_message(tx: SqliteUnitOfWork, message_id: str, run_id: str) -> None:
    tx.execute("UPDATE runs SET result_message_id=? WHERE id=?", (message_id, run_id))


@dataclass(frozen=True, slots=True)
class SqliteQueuedCancellationLedger:
    tx: SqliteUnitOfWork
    messages: MessageRepository

    def has_history(self, run_id: str) -> bool:
        return has_execution_history(self.tx, run_id)

    def cancel_inputs_and_run(self, run_id: str, reason: str, now: str) -> None:
        tx = self.tx
        tx.execute(
            "UPDATE runs SET status='cancelled',cancel_requested_at=coalesce(cancel_requested_at,?),"
            "finished_at=?,version=version+1 WHERE id=?",
            (now, now, run_id),
        )
        append_run_event(tx, run_id, "run.status_changed", {"from": "queued", "to": "cancelled"}, now)
        inputs = tx.execute(
            "SELECT id,input_seq FROM run_input_entries WHERE run_id=? AND status='received' ORDER BY input_seq",
            (run_id,),
        ).fetchall()
        for entry in inputs:
            tx.execute(
                "UPDATE run_input_entries SET status='not_applied',not_applied_reason=? WHERE id=?",
                (reason, entry["id"]),
            )
            append_run_event(
                tx,
                run_id,
                "input.not_applied",
                {"input_id": entry["id"], "input_seq": entry["input_seq"], "status": "not_applied", "reason": reason},
                now,
            )

    def finish(self, result: dict[str, Any], now: str) -> None:
        tx = self.tx
        run_id, message_id = result["run_id"], result["id"]
        self.messages.create(tx, result)
        tx.execute("UPDATE runs SET result_message_id=? WHERE id=?", (message_id, run_id))
        append_run_event(
            tx,
            run_id,
            "run.finished",
            {
                "status": "cancelled",
                "validation_status": "not_run",
                "finished_at": now,
                "result_message_id": message_id,
            },
            now,
        )
