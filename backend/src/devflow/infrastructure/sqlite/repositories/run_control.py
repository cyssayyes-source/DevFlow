"""Persist pause transitions, events and receipts on one caller-owned transaction."""

from dataclasses import asdict, dataclass
import sqlite3
from typing import Any

from devflow.application.runs.admission import PauseStatus
from devflow.application.runs.control import ControlReceipt, PauseCommand, PauseFacts
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories.events import append_run_event


def configured_run(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.*,c.config_snapshot,c.graph_version,c.state_schema_version FROM runs r "
        "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (run_id,)
    ).fetchone()
    return row


def internal_receipt(tx: SqliteUnitOfWork, scope: str, key: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT request_hash,response_status,response_body FROM command_receipts "
        "WHERE scope=? AND idempotency_key=?", (scope, key)
    ).fetchone()
    return row


def has_internal_receipt(tx: SqliteUnitOfWork, scope: str, key: str) -> bool:
    return tx.execute(
        "SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=?", (scope, key)
    ).fetchone() is not None


def wait_revision(tx: SqliteUnitOfWork, kind: str, resource_id: str) -> sqlite3.Row | None:
    table = {"question": "questions", "approval": "approvals"}.get(kind)
    if table is None:
        raise ValueError("Unsupported wait resource kind")
    row: sqlite3.Row | None = tx.execute(
        f"SELECT run_id,revision FROM {table} WHERE id=?", (resource_id,)
    ).fetchone()
    return row


def execution_run(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.*,c.graph_version,c.state_schema_version FROM runs r "
        "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (run_id,)
    ).fetchone()
    return row


def pause_confirmation(tx: SqliteUnitOfWork, run_id: str, generation: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM pause_confirmations WHERE run_id=? AND pause_generation=?", (run_id, generation)
    ).fetchone()
    return row


def has_workspace_claim(tx: SqliteUnitOfWork, workspace_id: str, run_id: str) -> bool:
    return tx.execute(
        "SELECT 1 FROM workspace_claims WHERE workspace_id=? AND run_id=?", (workspace_id, run_id)
    ).fetchone() is not None


def has_unsettled_files(tx: SqliteUnitOfWork, run_id: str) -> bool:
    return tx.execute(
        "SELECT 1 FROM file_changes f JOIN change_sets s ON s.id=f.change_set_id "
        "WHERE s.run_id=? AND f.status IN ('started','unknown')", (run_id,)
    ).fetchone() is not None


def has_unsettled_processes(tx: SqliteUnitOfWork, run_id: str) -> bool:
    return tx.execute(
        "SELECT 1 FROM process_plans p JOIN tool_calls c ON c.id=p.call_id "
        "LEFT JOIN process_results r ON r.call_id=p.call_id WHERE p.run_id=? AND c.reservation_id IS NOT NULL "
        "AND (r.disposed IS NOT 1 OR r.outcome IS NULL OR r.outcome='unknown')", (run_id,)
    ).fetchone() is not None


def has_unsettled_budget(tx: SqliteUnitOfWork, run_id: str) -> bool:
    return tx.execute(
        "SELECT 1 FROM budget_accounts WHERE run_id=? AND (reserved_tokens<>0 OR reserved_seconds<>0)",
        (run_id,),
    ).fetchone() is not None


def confirm_pause(tx: SqliteUnitOfWork, run_id: str, generation: int, execution_epoch: int,
                  worker_id: str, run_version: int, evidence: str, now: str) -> None:
    tx.execute("UPDATE runs SET pause_status='paused',paused_at=?,version=version+1 WHERE id=?", (now, run_id))
    tx.execute(
        "INSERT INTO pause_confirmations VALUES (?,?,?,?,?,?,?)",
        (run_id, generation, execution_epoch, worker_id, run_version, evidence, now),
    )
    append_run_event(
        tx, run_id, "run.paused", {"pause_generation": generation, "pause_status": "paused", "paused_at": now}, now
    )


@dataclass(frozen=True, slots=True)
class SqlitePauseLedger:
    tx: SqliteUnitOfWork

    def original(self, command: PauseCommand) -> ControlReceipt | None:
        previous = self.tx.find_receipt(f"pause:{command.run_id}", command.idempotency_key, asdict(command))
        return None if previous is None else ControlReceipt(**previous.response_body)

    def facts(self, run_id: str) -> PauseFacts | None:
        row = self.tx.execute(
            "SELECT status,version,pause_status,pause_generation,cancel_requested_at,stop_reason FROM runs WHERE id=?",
            (run_id,),
        ).fetchone()
        return None if row is None else PauseFacts(**dict(row))

    def has_claim(self, run_id: str) -> bool:
        return self.tx.execute("SELECT 1 FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone() is not None

    def transition(self, run_id: str, status: PauseStatus, generation: int, now: str) -> None:
        self.tx.execute(
            "UPDATE runs SET pause_status=?,pause_generation=?,version=version+1,"
            "pause_requested_at=?,paused_at=? WHERE id=?",
            (status, generation, now if status != "active" else None, now if status == "paused" else None, run_id),
        )
        kind = {"active": "run.continued", "requested": "run.pause_requested", "paused": "run.paused"}[status]
        payload: dict[str, Any] = {"pause_generation": generation, "pause_status": status}
        if status == "paused":
            payload["paused_at"] = now
        append_run_event(self.tx, run_id, kind, payload, now)

    def store(self, command: PauseCommand, receipt: ControlReceipt, now: str) -> None:
        self.tx.store_receipt(
            f"pause:{command.run_id}",
            command.idempotency_key,
            asdict(command),
            200,
            asdict(receipt),
            now,
        )
