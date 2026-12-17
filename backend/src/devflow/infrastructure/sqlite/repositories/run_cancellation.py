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
