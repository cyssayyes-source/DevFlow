"""Persistence operations shared by approval and question wait lifecycles."""

import sqlite3
from typing import Literal, cast

from devflow.infrastructure.sqlite import SqliteUnitOfWork

WaitKind = Literal["approval", "question"]
_WAIT_TABLES: dict[WaitKind, tuple[str, str]] = {
    "approval": ("approvals", "approval_id"),
    "question": ("questions", "question_id"),
}
_RUN_SLOTS: dict[WaitKind, str] = {
    "approval": "blocking_approval_id",
    "question": "blocking_question_id",
}


def _wait_table(kind: WaitKind) -> tuple[str, str]:
    return _WAIT_TABLES[kind]


def entry(tx: SqliteUnitOfWork, dispatch_id: str) -> sqlite3.Row | None:
    row = tx.execute("SELECT * FROM human_entry_retirements WHERE dispatch_id=?", (dispatch_id,)).fetchone()
    return None if row is None else cast(sqlite3.Row, row)


def entry_position(tx: SqliteUnitOfWork, dispatch_id: str) -> sqlite3.Row | None:
    row = tx.execute(
        "SELECT position FROM human_entry_retirements WHERE dispatch_id=?", (dispatch_id,)
    ).fetchone()
    return None if row is None else cast(sqlite3.Row, row)


def has_unentered_receipt(tx: SqliteUnitOfWork, dispatch_id: str) -> bool:
    return tx.execute(
        "SELECT 1 FROM human_entry_retirements r JOIN human_unentered_receipts u "
        "ON u.retirement_id=r.id WHERE r.dispatch_id=?", (dispatch_id,),
    ).fetchone() is not None


def has_retirement(tx: SqliteUnitOfWork, dispatch_id: str) -> bool:
    return tx.execute(
        "SELECT 1 FROM human_entry_retirements WHERE dispatch_id=?", (dispatch_id,)
    ).fetchone() is not None


def record_entry_retirement(
    tx: SqliteUnitOfWork, *, retirement_id: str, dispatch_id: str, kind: WaitKind,
    wait_id: str, segment_id: str, proof: str, position: str, created_at: str,
) -> None:
    approval_id, question_id = (wait_id, None) if kind == "approval" else (None, wait_id)
    tx.execute(
        "INSERT INTO human_entry_retirements "
        "(id,dispatch_id,approval_id,question_id,segment_id,proof,position,created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (retirement_id, dispatch_id, approval_id, question_id, segment_id, proof, position, created_at),
    )


def mark_unentered(tx: SqliteUnitOfWork, kind: WaitKind, wait_id: str) -> None:
    table, _ = _wait_table(kind)
    tx.execute(f"UPDATE {table} SET unentered_recorded=1 WHERE id=?", (wait_id,))


def record_unentered_receipt(tx: SqliteUnitOfWork, retirement_id: str, recorded_at: str) -> None:
    tx.execute(
        "INSERT INTO human_unentered_receipts VALUES (?,?)", (retirement_id, recorded_at)
    )


def set_entry(
    tx: SqliteUnitOfWork, kind: WaitKind, wait_id: str, dispatch_id: str, origin: str, outcome: str,
) -> None:
    table, _ = _wait_table(kind)
    tx.execute(
        f"UPDATE {table} SET entry_dispatch_id=?,entry_origin=?,entry_outcome=? WHERE id=?",
        (dispatch_id, origin, outcome, wait_id),
    )


def confirm_entry(tx: SqliteUnitOfWork, kind: WaitKind, wait_id: str, segment_id: str) -> None:
    table, _ = _wait_table(kind)
    tx.execute(f"UPDATE {table} SET confirmed_segment_id=? WHERE id=?", (segment_id, wait_id))


def set_wait_position(
    tx: SqliteUnitOfWork, kind: WaitKind, wait_id: str, position: str, segment_id: str,
) -> None:
    table, _ = _wait_table(kind)
    tx.execute(
        f"UPDATE {table} SET wait_position=?,confirmed_segment_id=? WHERE id=?",
        (position, segment_id, wait_id),
    )


def mark_settled(tx: SqliteUnitOfWork, kind: WaitKind, wait_id: str, segment_id: str) -> None:
    table, _ = _wait_table(kind)
    tx.execute(f"UPDATE {table} SET settled=1,confirmed_segment_id=? WHERE id=?", (segment_id, wait_id))


def release_slot(tx: SqliteUnitOfWork, kind: WaitKind, run_id: str, wait_id: str) -> bool:
    slot = _RUN_SLOTS[kind]
    changed = tx.execute(
        f"UPDATE runs SET {slot}=NULL,version=version+1 WHERE id=? AND {slot}=?", (run_id, wait_id)
    )
    return changed.rowcount == 1
