"""Graph segment evidence on the scheduler's existing SQLite transaction."""

from dataclasses import dataclass

from devflow.application.runs.segments import SegmentReservation
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits

# A terminal receipt releases capacity, not the original segment's replay gate.
UNRETIRED_GRAPH_SEGMENTS = """
SELECT g.id FROM graph_segments g WHERE g.status IN ('reserved','unknown')
AND NOT EXISTS (
    SELECT 1 FROM graph_terminal_retirements t JOIN runs r ON r.id=t.run_id
    WHERE t.segment_id=g.id AND t.run_id=g.run_id AND g.status='unknown'
      AND t.execution_epoch=g.execution_epoch AND t.worker_id=g.worker_id
      AND t.request_hash=g.request_hash AND r.execution_epoch=t.execution_epoch
      AND r.worker_id=t.worker_id AND r.result_message_id=t.result_message_id
      AND r.status IN ('failed','cancelled'))
"""


@dataclass(frozen=True, slots=True)
class SqliteSegmentLedger:
    tx: SqliteUnitOfWork

    def request_hash(self, segment_id: str) -> str | None:
        row = self.tx.execute("SELECT request_hash FROM graph_segments WHERE id=?", (segment_id,)).fetchone()
        return None if row is None else str(row["request_hash"])

    def unsettled(self, run_id: str) -> bool:
        return (
            self.tx.execute(
                "SELECT 1 FROM graph_segments WHERE run_id=? AND status IN ('reserved','unknown')",
                (run_id,),
            ).fetchone()
            is not None
        )

    def occupied(self) -> int:
        return int(self.tx.execute("SELECT count(*) FROM (" + UNRETIRED_GRAPH_SEGMENTS + ")").fetchone()[0])

    def latest_position(self, run_id: str) -> str | None:
        row = self.tx.execute(
            "SELECT position FROM graph_segments WHERE run_id=? AND status='settled' ORDER BY rowid DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        return None if row is None else str(row["position"])

    def step_count(self, run_id: str) -> int:
        return int(self.tx.execute("SELECT count(*) FROM graph_segments WHERE run_id=?", (run_id,)).fetchone()[0])

    def step_limit(self, run_id: str) -> int | None:
        budget = read_run_limits(self.tx, run_id).budget
        return None if budget is None else budget.max_graph_steps

    def insert(self, reservation: SegmentReservation, document: str, now: str) -> None:
        self.tx.execute(
            "INSERT INTO graph_segments (id,run_id,execution_epoch,worker_id,operation,request_hash,request,"
            "status,reserved_at) VALUES (?,?,?,?,?,?,?,'reserved',?)",
            (
                reservation.segment_id,
                reservation.identity.run_id,
                reservation.identity.execution_epoch,
                reservation.worker_id,
                reservation.operation,
                reservation.request_hash,
                document,
                now,
            ),
        )
