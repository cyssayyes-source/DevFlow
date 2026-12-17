"""Graph segment evidence on the scheduler's existing SQLite transaction."""

from dataclasses import dataclass
import sqlite3

from devflow.application.runs.segments import SegmentReservation
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.infrastructure.sqlite.repositories.events import append_run_event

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

    def segment(self, segment_id: str) -> sqlite3.Row | None:
        return read_segment(self.tx, segment_id)

    def owner(self, run_id: str) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self.tx.execute(
            "SELECT status,execution_epoch,worker_id FROM runs WHERE id=?",
            (run_id,),
        ).fetchone()
        return row

    def settle(self, segment_id: str, position: str, drain: str, now: str) -> None:
        self.tx.execute(
            "UPDATE graph_segments SET status='settled',position=?,drain=?,finished_at=? WHERE id=?",
            (position, drain, now, segment_id),
        )

    def mark_unknown(self, reservation: SegmentReservation, error_code: str, now: str) -> bool:
        changed = self.tx.execute(
            "UPDATE graph_segments SET status='unknown',error_code=?,finished_at=? "
            "WHERE id=? AND run_id=? AND execution_epoch=? AND worker_id=? AND request_hash=? "
            "AND status='reserved'",
            (
                error_code,
                now,
                reservation.segment_id,
                reservation.identity.run_id,
                reservation.identity.execution_epoch,
                reservation.worker_id,
                reservation.request_hash,
            ),
        )
        return changed.rowcount == 1

    def recover(self, run_id: str, previous: str, now: str) -> None:
        self.tx.execute("UPDATE runs SET status='recovering',version=version+1 WHERE id=?", (run_id,))
        append_run_event(self.tx, run_id, "run.status_changed", {"from": previous, "to": "recovering"}, now)


def read_segment(reader: sqlite3.Connection | SqliteUnitOfWork, segment_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT run_id,execution_epoch,worker_id,request_hash,operation,status,position,drain "
        "FROM graph_segments WHERE id=?",
        (segment_id,),
    ).fetchone()
    return row


def unsettled_segments(tx: SqliteUnitOfWork, run_id: str) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT * FROM graph_segments WHERE run_id=? AND status IN ('reserved','unknown')", (run_id,)
    ).fetchall()


def read_segment_evidence(tx: sqlite3.Connection | SqliteUnitOfWork, segment_id: str) -> sqlite3.Row | None:
    """Read the persisted request and result required to verify historical evidence."""
    row: sqlite3.Row | None = tx.execute("SELECT * FROM graph_segments WHERE id=?", (segment_id,)).fetchone()
    return row


def latest_segment_evidence(tx: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1", (run_id,)
    ).fetchone()
    return row


def latest_settled_segment(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM graph_segments WHERE run_id=? AND status='settled' ORDER BY rowid DESC LIMIT 1",
        (run_id,),
    ).fetchone()
    return row


def latest_segment_id(tx: SqliteUnitOfWork, run_id: str) -> str | None:
    row = tx.execute("SELECT id FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1", (run_id,)).fetchone()
    return None if row is None else str(row["id"])


def has_unretired_segments(tx: SqliteUnitOfWork) -> bool:
    return tx.execute(UNRETIRED_GRAPH_SEGMENTS + " LIMIT 1").fetchone() is not None


def execution_identity(reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT r.execution_epoch,r.worker_id,r.graph_thread_id,c.graph_version,c.state_schema_version "
        "FROM runs r JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?",
        (run_id,),
    ).fetchone()
    return row


def history(reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> list[sqlite3.Row]:
    rows: list[sqlite3.Row] = reader.execute(
        "SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid", (run_id,)
    ).fetchall()
    return rows


def latest(reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1", (run_id,)
    ).fetchone()
    return row


def record_retirement(
    tx: SqliteUnitOfWork,
    segment_id: str,
    run_id: str,
    execution_epoch: int,
    worker_id: str,
    request_hash: str,
    evidence_ref: str,
    result_message_id: str,
    proof: str,
    now: str,
) -> None:
    tx.execute(
        "INSERT INTO graph_terminal_retirements "
        "(segment_id,run_id,execution_epoch,worker_id,request_hash,evidence_ref,result_message_id,proof,recorded_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (segment_id, run_id, execution_epoch, worker_id, request_hash, evidence_ref, result_message_id, proof, now),
    )
