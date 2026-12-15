"""Tool ledger queries. The caller owns snapshot and transaction lifetimes."""

from dataclasses import dataclass
import sqlite3

from devflow.infrastructure.sqlite import SqliteUnitOfWork

from devflow.application.tool_execution.settle import CallReceipt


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
