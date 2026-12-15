"""Run cancellation commands and outstanding tool work in caller-owned scopes."""

from dataclasses import dataclass
import sqlite3
from typing import Any, cast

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
