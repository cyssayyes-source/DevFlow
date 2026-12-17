"""Patch journal persistence queries and writes."""

import sqlite3
from devflow.infrastructure.sqlite import SqliteUnitOfWork


def change_call(reader: sqlite3.Connection | SqliteUnitOfWork, call_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT c.*,s.id AS change_set_id,s.status AS change_status FROM tool_calls c JOIN change_sets s ON s.call_id=c.id WHERE c.id=?",
        (call_id,),
    ).fetchone()
    return row


def manifest(tx: SqliteUnitOfWork, call_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT manifest_ref FROM change_sets WHERE call_id=?", (call_id,)).fetchone()
    return row


def files(reader: sqlite3.Connection | SqliteUnitOfWork, change_set_id: str) -> list[sqlite3.Row]:
    return reader.execute(
        "SELECT id,path,status,evidence_ref,error_code FROM file_changes WHERE change_set_id=? ORDER BY ordinal",
        (change_set_id,),
    ).fetchall()


def progress_change(
    tx: SqliteUnitOfWork, call_id: str, run_id: str,
) -> tuple[sqlite3.Row | None, list[sqlite3.Row]]:
    change: sqlite3.Row | None = tx.execute(
        "SELECT id,status FROM change_sets WHERE call_id=? AND run_id=?", (call_id, run_id)
    ).fetchone()
    if change is None:
        return None, []
    rows: list[sqlite3.Row] = tx.execute(
        "SELECT * FROM file_changes WHERE change_set_id=? ORDER BY ordinal", (change["id"],)
    ).fetchall()
    return change, rows


def progress_evidence_refs(reader: sqlite3.Connection | SqliteUnitOfWork, call_id: str) -> list[str]:
    rows = reader.execute(
        "SELECT f.evidence_ref FROM file_changes f JOIN change_sets c ON c.id=f.change_set_id "
        "WHERE c.call_id=? AND f.evidence_ref IS NOT NULL", (call_id,),
    ).fetchall()
    return [str(row[0]) for row in rows]


def file(tx: sqlite3.Connection | SqliteUnitOfWork, file_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM file_changes WHERE id=?", (file_id,)).fetchone()
    return row


def invalidation(tx: SqliteUnitOfWork, call_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT input_id FROM tool_call_input_invalidations WHERE call_id=?", (call_id,)
    ).fetchone()
    return row


def insert_change_set(
    tx: SqliteUnitOfWork, set_id: str, call_id: str, run_id: str, manifest_id: str, digest: str, now: str
) -> None:
    tx.execute(
        "INSERT INTO change_sets VALUES (?,?,?,?,?,'planned',?,NULL)",
        (set_id, call_id, run_id, manifest_id, digest, now),
    )


def insert_file(
    tx: SqliteUnitOfWork,
    file_id: str,
    set_id: str,
    ordinal: int,
    path: str,
    operation: str,
    plan: str,
    before_ref: str | None,
    after_ref: str | None,
) -> None:
    tx.execute(
        "INSERT INTO file_changes (id,change_set_id,ordinal,path,operation,plan,before_ref,after_ref,status) "
        "VALUES (?,?,?,?,?,?,?,?,'planned')",
        (file_id, set_id, ordinal, path, operation, plan, before_ref, after_ref),
    )


def execution_basis(tx: SqliteUnitOfWork, call_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT c.*,r.status AS run_status,r.worker_id AS current_worker,r.execution_epoch AS current_epoch,"
        "r.cancel_requested_at,r.stop_reason FROM tool_calls c JOIN runs r ON r.id=c.run_id WHERE c.id=?",
        (call_id,),
    ).fetchone()
    return row


def planned_files(tx: SqliteUnitOfWork, set_id: str) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT id FROM file_changes WHERE change_set_id=? AND status='planned' ORDER BY ordinal", (set_id,)
    ).fetchall()


def mark_unstarted(
    tx: SqliteUnitOfWork, file_id: str, evidence: str | None, code: str, input_id: str | None, now: str
) -> None:
    tx.execute(
        "UPDATE file_changes SET status='not_applied',evidence_ref=?,error_code=?,not_dispatched_input_id=?,finished_at=? WHERE id=?",
        (evidence, code, input_id, now, file_id),
    )


def fail_unstarted(tx: SqliteUnitOfWork, set_id: str, now: str) -> None:
    tx.execute("UPDATE change_sets SET status='failed',finished_at=? WHERE id=?", (now, set_id))


def start_file(tx: SqliteUnitOfWork, file_id: str, now: str) -> bool:
    return (
        tx.execute(
            "UPDATE file_changes SET status='started',started_at=? WHERE id=? AND status='planned'", (now, file_id)
        ).rowcount
        == 1
    )


def finish_file(
    tx: SqliteUnitOfWork, file_id: str, previous: str, status: str, evidence: str, code: str | None, now: str
) -> bool:
    return (
        tx.execute(
            "UPDATE file_changes SET status=?,evidence_ref=?,error_code=?,finished_at=? WHERE id=? AND status=?",
            (status, evidence, code, now, file_id, previous),
        ).rowcount
        == 1
    )


def apply_set(tx: SqliteUnitOfWork, call_id: str) -> bool:
    return (
        tx.execute("UPDATE change_sets SET status='applying' WHERE call_id=? AND status='planned'", (call_id,)).rowcount
        == 1
    )


def finish_set(tx: SqliteUnitOfWork, status: str, change_set_id: str, now: str) -> bool:
    changed = tx.execute(
        "UPDATE change_sets SET status=?,finished_at=? WHERE id=? AND status='applying'",
        (status, now, change_set_id),
    )
    return changed.rowcount == 1
