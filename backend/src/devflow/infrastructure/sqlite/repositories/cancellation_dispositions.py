"""Persistent wait and input dispositions for terminal Run transitions."""

import sqlite3
from typing import Any

from devflow.infrastructure.sqlite import SqliteUnitOfWork


def snapshot(tx: SqliteUnitOfWork, run_id: str) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    for table, predicate in (
        ("approvals", "settled=0"), ("questions", "settled=0"),
        ("run_input_entries", "status='received'"), ("input_applications", "status='prepared'"),
    ):
        facts[table] = [dict(row) for row in tx.execute(
            f"SELECT * FROM {table} WHERE run_id=? AND {predicate} ORDER BY rowid", (run_id,)
        ).fetchall()]
    for table, parent, column in (
        ("human_resume_intents", "approvals", "approval_id"),
        ("question_resume_intents", "questions", "question_id"),
    ):
        facts[table] = [dict(row) for row in tx.execute(
            f"SELECT i.* FROM {table} i JOIN {parent} w ON w.id=i.{column} "
            "WHERE w.run_id=? AND i.status<>'settled' ORDER BY i.rowid", (run_id,)
        ).fetchall()]
    return facts


def run_facts(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT execution_epoch,cancel_requested_at,stop_reason,status FROM runs WHERE id=?", (run_id,)
    ).fetchone()
    return row


def terminal_evidence_exists(tx: SqliteUnitOfWork, run_id: str, evidence_ref: str) -> bool:
    return tx.execute(
        "SELECT 1 FROM artifacts WHERE id=? AND run_id=? AND kind='run_terminal_evidence' "
        "AND classification='restricted_raw'", (evidence_ref, run_id)
    ).fetchone() is not None


def invalidate_approval(tx: SqliteUnitOfWork, approval_id: str, reason: str) -> None:
    tx.execute(
        "UPDATE approvals SET status='invalidated',version=version+1,invalidation_reason=? WHERE id=?",
        (reason, approval_id),
    )


def withdraw_question(tx: SqliteUnitOfWork, question_id: str, reason: str) -> None:
    tx.execute(
        "UPDATE questions SET status='withdrawn',version=version+1,invalidation_reason=? WHERE id=?",
        (reason, question_id),
    )


def abandon_application(tx: SqliteUnitOfWork, application_id: str, evidence: str) -> None:
    tx.execute("UPDATE input_applications SET status='abandoned',evidence=? WHERE id=?", (evidence, application_id))


def mark_input_not_applied(tx: SqliteUnitOfWork, input_id: str, reason: str) -> None:
    tx.execute(
        "UPDATE run_input_entries SET status='not_applied',not_applied_reason=? WHERE id=?",
        (reason, input_id),
    )


def clear_blocking_waits(tx: SqliteUnitOfWork, run_id: str) -> None:
    tx.execute("UPDATE runs SET blocking_approval_id=NULL,blocking_question_id=NULL WHERE id=?", (run_id,))
