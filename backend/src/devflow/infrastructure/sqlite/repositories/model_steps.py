"""Transactional Model Step reads shared by context and compaction."""

import sqlite3

from devflow.infrastructure.sqlite import SqliteUnitOfWork


def for_assembly(tx: SqliteUnitOfWork, run_id: str, assembly_id: str) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT * FROM model_steps WHERE run_id=? AND json_extract(basis,'$.value.sources.assembly_id')=?",
        (run_id, assembly_id),
    ).fetchall()


def find(tx: SqliteUnitOfWork, run_id: str, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM model_steps WHERE id=? AND run_id=?", (step_id, run_id)
    ).fetchone()
    return row


def find_attempt(tx: SqliteUnitOfWork, attempt_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM model_attempts WHERE id=?", (attempt_id,)).fetchone()
    return row


def has_attempt(tx: SqliteUnitOfWork, step_id: str) -> bool:
    return tx.execute("SELECT 1 FROM model_attempts WHERE model_step_id=? LIMIT 1", (step_id,)).fetchone() is not None


def attempt_for_run(tx: SqliteUnitOfWork, run_id: str, attempt_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM model_attempts WHERE run_id=? AND id=?", (run_id, attempt_id)
    ).fetchone()
    return row


def retirement(tx: SqliteUnitOfWork, retirement_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM model_retirements WHERE id=?", (retirement_id,)).fetchone()
    return row
