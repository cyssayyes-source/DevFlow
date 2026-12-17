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
