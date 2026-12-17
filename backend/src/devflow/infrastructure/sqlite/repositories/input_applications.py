"""Ordered input receipt and application persistence in caller-owned scopes."""

import sqlite3
from devflow.infrastructure.sqlite import SqliteUnitOfWork


def backlog(tx: SqliteUnitOfWork, run_id: str) -> tuple[int, int]:
    row = tx.execute(
        "SELECT count(*),coalesce(sum(payload_bytes),0) FROM run_input_entries "
        "WHERE run_id=? AND status='received'", (run_id,)
    ).fetchone()
    return int(row[0]), int(row[1])


def insert_received(tx: SqliteUnitOfWork, *, input_id: str, run_id: str, seq: int, kind: str,
                    message_id: str, now: str, payload: str, payload_hash: str, payload_bytes: int,
                    text: str, text_hash: str, applied_seq: int, context_revision: int,
                    question_id: str | None, question_revision: int | None) -> None:
    tx.execute(
        "INSERT INTO run_input_entries (id,run_id,input_seq,kind,message_id,received_at,payload,"
        "payload_hash,payload_bytes,message_text,message_hash,based_input_seq,context_revision,"
        "question_id,question_revision) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (input_id, run_id, seq, kind, message_id, now, payload, payload_hash, payload_bytes,
         text, text_hash, applied_seq, context_revision, question_id, question_revision),
    )


def advance_received(tx: SqliteUnitOfWork, run_id: str, seq: int) -> None:
    tx.execute("UPDATE runs SET received_input_seq=?,version=version+1 WHERE id=?", (seq, run_id))


def invalidate_unstarted_calls(tx: SqliteUnitOfWork, run_id: str, input_id: str, now: str, seq: int) -> list[sqlite3.Row]:
    tx.execute(
        "INSERT INTO tool_call_input_invalidations (call_id,input_id,reason,recorded_at) "
        "SELECT c.id,?,'superseded_by_input',? FROM tool_calls c WHERE c.run_id=? "
        "AND c.status='planned' AND c.reservation_id IS NULL AND c.based_input_seq<? "
        "AND NOT EXISTS (SELECT 1 FROM tool_call_input_invalidations i WHERE i.call_id=c.id)",
        (input_id, now, run_id, seq),
    )
    return tx.execute(
        "SELECT i.call_id,c.operation FROM tool_call_input_invalidations i "
        "JOIN tool_calls c ON c.id=i.call_id WHERE i.input_id=?", (input_id,)
    ).fetchall()


def cancel_unstarted_call(tx: SqliteUnitOfWork, call_id: str, result: str, now: str) -> bool:
    return tx.execute(
        "UPDATE tool_calls SET status='cancelled',result=?,finished_at=? WHERE id=? "
        "AND status='planned' AND reservation_id IS NULL", (result, now, call_id)
    ).rowcount == 1


def input_by_id(tx: SqliteUnitOfWork, input_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM run_input_entries WHERE id=?", (input_id,)).fetchone()
    return row


def page(tx: SqliteUnitOfWork, run_id: str, after_seq: int, limit: int) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT * FROM run_input_entries WHERE run_id=? AND input_seq>? ORDER BY input_seq LIMIT ?",
        (run_id, after_seq, limit),
    ).fetchall()


def has_unsettled_graph(tx: SqliteUnitOfWork, run_id: str) -> bool:
    return tx.execute(
        "SELECT 1 FROM graph_segments WHERE run_id=? AND status IN ('reserved','unknown')", (run_id,)
    ).fetchone() is not None


def prepared(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM input_applications WHERE run_id=? AND status='prepared'", (run_id,)
    ).fetchone()
    return row


def received_after(tx: SqliteUnitOfWork, run_id: str, after_seq: int) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT * FROM run_input_entries WHERE run_id=? AND input_seq>? AND status='received' ORDER BY input_seq",
        (run_id, after_seq),
    ).fetchall()


def insert_application(tx: SqliteUnitOfWork, *, batch_id: str, run_id: str, epoch: int,
                       expected_seq: int, from_seq: int, to_seq: int, previous_revision: int,
                       revision: int, input_ids: str, input_ids_hash: str, inputs_ref: str,
                       origin: str, batch: str, now: str) -> None:
    tx.execute(
        "INSERT INTO input_applications (id,run_id,execution_epoch,expected_applied_input_seq,"
        "from_seq,to_seq,previous_context_revision,context_revision,input_ids,input_ids_hash,inputs_ref,"
        "origin,batch,status,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'prepared',?)",
        (batch_id, run_id, epoch, expected_seq, from_seq, to_seq, previous_revision, revision,
         input_ids, input_ids_hash, inputs_ref, origin, batch, now),
    )


def application_by_id(tx: SqliteUnitOfWork, run_id: str, batch_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM input_applications WHERE id=? AND run_id=?", (batch_id, run_id)
    ).fetchone()
    return row


def set_dispatch_segment(tx: SqliteUnitOfWork, batch_id: str, segment_id: str) -> None:
    tx.execute("UPDATE input_applications SET dispatch_segment_id=? WHERE id=?", (segment_id, batch_id))


def application_inputs(tx: SqliteUnitOfWork, run_id: str, from_seq: int, to_seq: int) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT * FROM run_input_entries WHERE run_id=? AND input_seq BETWEEN ? AND ? ORDER BY input_seq",
        (run_id, from_seq, to_seq),
    ).fetchall()


def confirm_application(tx: SqliteUnitOfWork, batch_id: str, evidence: str, now: str) -> None:
    tx.execute(
        "UPDATE input_applications SET status='confirmed',evidence=?,confirmed_at=? WHERE id=?",
        (evidence, now, batch_id),
    )


def mark_applied(tx: SqliteUnitOfWork, run_id: str, from_seq: int, to_seq: int) -> None:
    tx.execute(
        "UPDATE run_input_entries SET status='applied' WHERE run_id=? AND input_seq BETWEEN ? AND ?",
        (run_id, from_seq, to_seq),
    )


def advance_applied(tx: SqliteUnitOfWork, run_id: str, to_seq: int, context_revision: int) -> None:
    tx.execute(
        "UPDATE runs SET applied_input_seq=?,context_revision=?,version=version+1 WHERE id=?",
        (to_seq, context_revision, run_id),
    )


def has_prepared(tx: SqliteUnitOfWork, run_id: str) -> bool:
    return tx.execute(
        "SELECT 1 FROM input_applications WHERE run_id=? AND status='prepared'", (run_id,)
    ).fetchone() is not None


def confirmed_batch(tx: SqliteUnitOfWork, run_id: str, batch_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT batch FROM input_applications WHERE id=? AND run_id=? AND status='confirmed'",
        (batch_id, run_id),
    ).fetchone()
    return row
