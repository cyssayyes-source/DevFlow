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
