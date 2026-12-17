"""Transactional persistence for Agent plans and step acceptances."""

import sqlite3
from typing import cast

from devflow.agent.decisions import PlanPointer
from devflow.infrastructure.sqlite import SqliteUnitOfWork


def invalidation_reason(tx: SqliteUnitOfWork, run_id: str, pointer: PlanPointer) -> str | None:
    row = tx.execute(
        "SELECT reason FROM agent_plan_invalidations WHERE run_id=? AND plan_id=? AND plan_version=?",
        (run_id, pointer.plan_id, pointer.version),
    ).fetchone()
    return None if row is None else str(row["reason"])


def plan(tx: SqliteUnitOfWork, run_id: str, plan_id: str, version: int) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        tx.execute(
            "SELECT document FROM agent_plans WHERE run_id=? AND plan_id=? AND version=?",
            (run_id, plan_id, version),
        ).fetchone(),
    )


def acceptances(tx: SqliteUnitOfWork, run_id: str, pointer: PlanPointer) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT a.* FROM agent_step_acceptances a WHERE run_id=? AND plan_id=? AND plan_version=? "
        "AND NOT EXISTS (SELECT 1 FROM agent_acceptance_invalidations i WHERE i.acceptance_id=a.id) ORDER BY rowid",
        (run_id, pointer.plan_id, pointer.version),
    ).fetchall()


def invalidate_plan(tx: SqliteUnitOfWork, run_id: str, pointer: PlanPointer, reason: str, now: str) -> None:
    tx.execute(
        "INSERT OR IGNORE INTO agent_plan_invalidations VALUES (?,?,?,?,?)",
        (run_id, pointer.plan_id, pointer.version, reason, now),
    )
    tx.execute(
        "INSERT OR IGNORE INTO agent_acceptance_invalidations "
        "SELECT id,?,? FROM agent_step_acceptances WHERE run_id=? AND plan_id=? AND plan_version=?",
        (reason, now, run_id, pointer.plan_id, pointer.version),
    )
    tx.execute(
        "UPDATE agent_plan_heads SET plan_id=NULL,plan_version=NULL,generation=generation+1 "
        "WHERE run_id=? AND plan_id=? AND plan_version=?",
        (run_id, pointer.plan_id, pointer.version),
    )


def invalidate_acceptance(tx: SqliteUnitOfWork, acceptance_id: str, reason: str, now: str) -> None:
    tx.execute(
        "INSERT INTO agent_acceptance_invalidations VALUES (?,?,?)",
        (acceptance_id, reason, now),
    )


def plan_proposal(tx: SqliteUnitOfWork, model_step_id: str, run_id: str) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        tx.execute(
            "SELECT proposal_ref,document FROM agent_plans WHERE model_step_id=? AND run_id=?",
            (model_step_id, run_id),
        ).fetchone(),
    )


def plan_for_decision(tx: SqliteUnitOfWork, model_step_id: str) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        tx.execute(
            "SELECT proposal_ref,document FROM agent_plans WHERE model_step_id=?",
            (model_step_id,),
        ).fetchone(),
    )


def plan_head_generation(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None, tx.execute("SELECT generation FROM agent_plan_heads WHERE run_id=?", (run_id,)).fetchone()
    )


def insert_plan(
    tx: SqliteUnitOfWork,
    run_id: str,
    plan_id: str,
    version: int,
    model_step_id: str,
    proposal_ref: str,
    document: str,
    created_at: str,
) -> None:
    tx.execute(
        "INSERT INTO agent_plans VALUES (?,?,?,?,?,?,?)",
        (run_id, plan_id, version, model_step_id, proposal_ref, document, created_at),
    )


def advance_plan_head(tx: SqliteUnitOfWork, run_id: str, plan_id: str, version: int, expected_generation: int) -> bool:
    changed = tx.execute(
        "UPDATE agent_plan_heads SET plan_id=?,plan_version=?,generation=generation+1 WHERE run_id=? AND generation=?",
        (plan_id, version, run_id, expected_generation),
    )
    return changed.rowcount == 1


def acceptance_for_decision(tx: SqliteUnitOfWork, model_step_id: str) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        tx.execute("SELECT id FROM agent_step_acceptances WHERE model_step_id=?", (model_step_id,)).fetchone(),
    )


def insert_acceptance(
    tx: SqliteUnitOfWork,
    acceptance_id: str,
    run_id: str,
    pointer: PlanPointer,
    step_id: str,
    model_step_id: str,
    basis: str,
    evidence: str,
    created_at: str,
) -> None:
    tx.execute(
        "INSERT INTO agent_step_acceptances VALUES (?,?,?,?,?,?,?,?,?)",
        (acceptance_id, run_id, pointer.plan_id, pointer.version, step_id, model_step_id, basis, evidence, created_at),
    )
