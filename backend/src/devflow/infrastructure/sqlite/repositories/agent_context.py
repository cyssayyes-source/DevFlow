"""Transactional reads for Agent context evidence."""

import sqlite3

from devflow.agent.decisions import PlanDocument
from devflow.infrastructure.sqlite import SqliteUnitOfWork


def role_candidates(tx: SqliteUnitOfWork, run_id: str) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT c.*,s.basis AS step_basis,s.accepted_attempt_id,s.status AS step_status,"
        "a.status AS attempt_status,a.local_retirement_ref FROM role_candidates c "
        "JOIN model_steps s ON s.id=c.model_step_id JOIN model_attempts a ON a.id=c.attempt_id "
        "WHERE c.run_id=? AND c.kind='step_candidate' ORDER BY c.model_step_id",
        (run_id,),
    ).fetchall()


def step_acceptances(tx: SqliteUnitOfWork, plan: PlanDocument, limit: int) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT a.id,a.step_id,a.basis FROM agent_step_acceptances a "
        "WHERE a.run_id=? AND a.plan_id=? AND a.plan_version=? "
        "AND NOT EXISTS (SELECT 1 FROM agent_acceptance_invalidations i WHERE i.acceptance_id=a.id) "
        "ORDER BY a.rowid LIMIT ?",
        (plan.basis.run_id, plan.pointer.plan_id, plan.pointer.version, limit),
    ).fetchall()


def has_snapshot(tx: SqliteUnitOfWork, run_id: str, source_ref: str) -> bool:
    return (
        tx.execute(
            "SELECT 1 FROM agent_context_snapshots WHERE source_ref=? AND run_id=?", (source_ref, run_id)
        ).fetchone()
        is not None
    )


def snapshot(tx: SqliteUnitOfWork, run_id: str, source_ref: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM agent_context_snapshots WHERE source_ref=? AND run_id=?", (source_ref, run_id)
    ).fetchone()
    return row


def existing_binding(tx: SqliteUnitOfWork, assembly_id: str) -> tuple[str, str] | None:
    row = tx.execute(
        "SELECT source_ref,basis FROM agent_context_bindings WHERE assembly_id=?", (assembly_id,)
    ).fetchone()
    return None if row is None else (row["source_ref"], row["basis"])


def insert_binding(tx: SqliteUnitOfWork, assembly_id: str, run_id: str, source_ref: str, basis: str, now: str) -> None:
    tx.execute("INSERT INTO agent_context_bindings VALUES (?,?,?,?,?)", (assembly_id, source_ref, run_id, basis, now))


def binding(tx: SqliteUnitOfWork, run_id: str, assembly_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT source_ref,basis FROM agent_context_bindings WHERE assembly_id=? AND run_id=?", (assembly_id, run_id)
    ).fetchone()
    return row


def latest_binding(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT basis FROM agent_context_bindings WHERE run_id=? ORDER BY rowid DESC LIMIT 1", (run_id,)
    ).fetchone()
    return row
