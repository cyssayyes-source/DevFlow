"""Run snapshots, execution claims and terminal state in caller-held scopes."""

from dataclasses import dataclass
from datetime import datetime
import sqlite3
from typing import Any

from devflow.infrastructure.sqlite.repositories.events import append_run_event

from devflow.application.runs.schedule import SchedulingFacts

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits


def creation_intent(tx: SqliteUnitOfWork, session_id: str, key: str) -> tuple[str, str] | None:
    row = tx.execute(
        "SELECT id, status FROM run_creation_intents WHERE session_id=? AND idempotency_key=?",
        (session_id, key),
    ).fetchone()
    return None if row is None else (row["id"], row["status"])


def configuration(connection: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = connection.execute(
        "SELECT config_snapshot, config_hash FROM run_configurations WHERE run_id=?", (run_id,)
    ).fetchone()
    return row


def configured_run(connection: sqlite3.Connection, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = connection.execute(
        """SELECT r.*, c.config_snapshot, c.config_hash FROM runs AS r
           JOIN run_configurations AS c ON c.run_id=r.id WHERE r.id=?""", (run_id,)
    ).fetchone()
    return row


def input_snapshot(connection: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = connection.execute(
        "SELECT input_snapshot, input_hash FROM run_inputs WHERE run_id=?", (run_id,)
    ).fetchone()
    return row


@dataclass(frozen=True, slots=True)
class SqliteSchedulingLedger:
    tx: SqliteUnitOfWork

    def state(self, run_id: str) -> sqlite3.Row | None:
        return run_state(self.tx, run_id)

    def deadline(self, run_id: str) -> datetime | None:
        return read_run_limits(self.tx, run_id).deadline

    def claimed(self, workspace_id: str, run_id: str) -> bool:
        return has_claim(self.tx, workspace_id, run_id)

    def tracks_activity(self, run_id: str) -> bool:
        return self.tx.execute("SELECT 1 FROM active_time_runs WHERE run_id=?", (run_id,)).fetchone() is not None

    def facts(self, run_id: str) -> SchedulingFacts | None:
        row = self.tx.execute(
            """SELECT r.workspace_id, r.graph_thread_id, r.execution_epoch,
                      c.graph_version, c.state_schema_version, r.status, r.pause_status,
                      r.cancel_requested_at, r.stop_reason
               FROM runs r JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?""",
            (run_id,),
        ).fetchone()
        return None if row is None else SchedulingFacts(**dict(row))

    def busy(self, workspace_id: str) -> bool:
        return self.tx.execute(
            "SELECT 1 FROM workspace_claims WHERE workspace_id=? UNION ALL "
            "SELECT 1 FROM protection_maintenance WHERE workspace_id=?",
            (workspace_id, workspace_id),
        ).fetchone() is not None

    def claim(self, workspace_id: str, run_id: str, worker_id: str, started: str, expires: str) -> bool:
        self.tx.execute("INSERT INTO workspace_claims VALUES (?, ?, ?)", (workspace_id, run_id, started))
        changed = self.tx.execute(
            "UPDATE runs SET status='running', version=version+1, execution_epoch=execution_epoch+1, "
            "worker_id=?, lease_expires_at=?, started_at=? WHERE id=? AND status='queued'",
            (worker_id, expires, started, run_id),
        )
        return changed.rowcount == 1


def run_state(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.*,c.graph_version,c.state_schema_version FROM runs r "
        "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?",
        (run_id,),
    ).fetchone()
    return row


def active_runs(tx: SqliteUnitOfWork) -> list[sqlite3.Row]:
    return tx.execute("SELECT * FROM runs WHERE status NOT IN ('succeeded','failed','cancelled')").fetchall()


def bump_version(tx: SqliteUnitOfWork, run_id: str) -> None:
    tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (run_id,))


def transition_with_version(tx: SqliteUnitOfWork, run_id: str, status: str) -> None:
    tx.execute("UPDATE runs SET status=?,version=version+1 WHERE id=?", (status, run_id))


def execution_policy(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT config_snapshot,execution_policy_digest FROM run_configurations WHERE run_id=?", (run_id,)
    ).fetchone()
    return row


def active_run_summaries(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT id,status,pause_status FROM runs "
        "WHERE status NOT IN ('succeeded','failed','cancelled') ORDER BY id"
    ).fetchall()


def has_active_runs(tx: SqliteUnitOfWork) -> bool:
    return tx.execute(
        "SELECT 1 FROM runs WHERE status NOT IN ('succeeded','failed','cancelled') LIMIT 1"
    ).fetchone() is not None


def has_workspace_claim_for_run(tx: SqliteUnitOfWork, run_id: str) -> bool:
    return tx.execute("SELECT 1 FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone() is not None


def mark_recovering(tx: SqliteUnitOfWork, run_id: str) -> None:
    tx.execute("UPDATE runs SET status='recovering',version=version+1 WHERE id=?", (run_id,))


def mark_recovery_required(tx: SqliteUnitOfWork, run_id: str, reason: str) -> None:
    tx.execute(
        "UPDATE runs SET status='recovery_required',version=version+1,recovery_reason=? WHERE id=?",
        (reason, run_id),
    )


def request_cancellation(tx: SqliteUnitOfWork, run_id: str, now: str) -> None:
    tx.execute(
        "UPDATE runs SET status='cancelling',cancel_requested_at=coalesce(cancel_requested_at,?),"
        "finished_at=NULL,version=version+1 WHERE id=?",
        (now, run_id),
    )


def finish_success(tx: SqliteUnitOfWork, run_id: str, now: str, validation_status: str) -> None:
    tx.execute(
        "UPDATE runs SET status='succeeded',finished_at=?,validation_status=?,version=version+1 WHERE id=?",
        (now, validation_status, run_id),
    )


def release_workspace_claim(tx: SqliteUnitOfWork, run_id: str, workspace_id: str) -> bool:
    return tx.execute(
        "DELETE FROM workspace_claims WHERE run_id=? AND workspace_id=?", (run_id, workspace_id)
    ).rowcount == 1


def has_execution_history(tx: SqliteUnitOfWork, run_id: str) -> bool:
    tables = (
        "graph_segments", "model_steps", "model_attempts", "tool_calls", "human_proposals",
        "approvals", "question_proposals", "questions", "input_applications", "context_assemblies",
        "generic_context_assemblies", "agent_context_snapshots", "agent_context_bindings",
        "agent_role_requests", "agent_decisions", "agent_plans", "agent_replans",
        "agent_completion_candidates", "agent_loop_events", "change_sets", "pause_confirmations",
    )
    return any(tx.execute(f"SELECT 1 FROM {table} WHERE run_id=? LIMIT 1", (run_id,)).fetchone() for table in tables)


def cancellation_intent(tx: SqliteUnitOfWork, run_id: str, command_id: str) -> str | None:
    row = tx.execute(
        "SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
        ("cancel:" + run_id, command_id),
    ).fetchone()
    return None if row is None else str(row[0])


def cancel_receipts(tx: SqliteUnitOfWork, run_id: str) -> list[sqlite3.Row]:
    rows: list[sqlite3.Row] = tx.execute(
        "SELECT idempotency_key,response_body FROM command_receipts WHERE scope=? ORDER BY rowid",
        ("cancel:" + run_id,),
    ).fetchall()
    return rows


@dataclass(frozen=True, slots=True)
class TerminalLedger:
    tx: SqliteUnitOfWork
    run_id: str

    def claim(self, workspace_id: str) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self.tx.execute(
            "SELECT * FROM workspace_claims WHERE run_id=? AND workspace_id=?", (self.run_id, workspace_id)
        ).fetchone()
        return row

    def processes(self) -> list[sqlite3.Row]:
        return self.tx.execute(
            "SELECT p.call_id,c.reservation_id,c.status,r.* FROM process_plans p "
            "JOIN tool_calls c ON c.id=p.call_id LEFT JOIN process_results r ON r.call_id=p.call_id "
            "WHERE p.run_id=? ORDER BY p.call_id",
            (self.run_id,),
        ).fetchall()

    def files(self) -> list[sqlite3.Row]:
        return self.tx.execute(
            "SELECT f.* FROM file_changes f JOIN change_sets c ON c.id=f.change_set_id WHERE c.run_id=? ORDER BY f.id",
            (self.run_id,),
        ).fetchall()

    def account(self) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self.tx.execute("SELECT * FROM budget_accounts WHERE run_id=?", (self.run_id,)).fetchone()
        return row

    def advance_version(self) -> None:
        self.tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (self.run_id,))

    def transition(self, status: str) -> None:
        self.tx.execute("UPDATE runs SET status=? WHERE id=?", (status, self.run_id))

    def finish(self, outcome: str, now: str, validation_status: str) -> None:
        self.tx.execute(
            "UPDATE runs SET status=?,finished_at=?,validation_status=?,recovery_reason=NULL WHERE id=?",
            (outcome, now, validation_status, self.run_id),
        )

    def bind_result(self, message_id: str) -> None:
        self.tx.execute("UPDATE runs SET result_message_id=? WHERE id=?", (message_id, self.run_id))

    def release_claim(self, workspace_id: str) -> bool:
        return self.tx.execute(
            "DELETE FROM workspace_claims WHERE run_id=? AND workspace_id=?", (self.run_id, workspace_id),
        ).rowcount == 1

    def event(self, kind: str, payload: dict[str, Any], now: str) -> None:
        append_run_event(self.tx, self.run_id, kind, payload, now)

    def receipt(self, identity: dict[str, Any], response: dict[str, Any], now: str) -> None:
        self.tx.store_receipt(response["status"] + ":" + self.run_id, self.run_id,
                              {"identity": identity}, 200, response, now)


    def result_identity(self) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self.tx.execute(
            "SELECT status,result_message_id,execution_epoch,graph_thread_id FROM runs WHERE id=?",
            (self.run_id,),
        ).fetchone()
        return row


def has_claim(tx: SqliteUnitOfWork, workspace_id: str, run_id: str) -> bool:
    return tx.execute(
        "SELECT 1 FROM workspace_claims WHERE workspace_id=? AND run_id=?", (workspace_id, run_id)
    ).fetchone() is not None
