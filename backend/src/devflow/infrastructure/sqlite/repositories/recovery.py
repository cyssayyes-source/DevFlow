"""Evidence reads in the current recovery transaction."""

import sqlite3
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.application.runs.ports import GraphIdentity

_HISTORY = (
    "graph_segments",
    "model_steps",
    "model_attempts",
    "tool_calls",
    "human_proposals",
    "approvals",
    "question_proposals",
    "questions",
    "input_applications",
    "context_assemblies",
    "generic_context_assemblies",
    "agent_context_snapshots",
    "agent_context_bindings",
    "agent_role_requests",
    "agent_decisions",
    "agent_plans",
    "agent_replans",
    "agent_completion_candidates",
    "agent_loop_events",
    "change_sets",
    "pause_confirmations",
    "active_time_intervals",
)


def candidate(tx: SqliteUnitOfWork, identity: GraphIdentity) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.*,c.graph_version,c.state_schema_version,c.deadline_at FROM runs r "
        "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?",
        (identity.run_id,),
    ).fetchone()
    return row


def previous_owner(tx: SqliteUnitOfWork, identity: GraphIdentity, worker_id: str) -> sqlite3.Row | None:
    original: sqlite3.Row | None = tx.execute(
        "SELECT b.* FROM run_backend_owners o JOIN backend_owners b USING(worker_id) "
        "WHERE o.run_id=? AND o.execution_epoch=? AND o.worker_id=?",
        (identity.run_id, identity.execution_epoch, worker_id),
    ).fetchone()
    return original


def has_history(tx: SqliteUnitOfWork, identity: GraphIdentity) -> bool:
    for table in _HISTORY:
        if tx.execute(f"SELECT 1 FROM {table} WHERE run_id=? LIMIT 1", (identity.run_id,)).fetchone():
            return True
    if (
        tx.execute(
            "SELECT 1 FROM run_input_entries WHERE run_id=? AND status<>'received' LIMIT 1", (identity.run_id,)
        ).fetchone()
        or tx.execute(
            "SELECT 1 FROM agent_plan_heads WHERE run_id=? AND plan_id IS NOT NULL", (identity.run_id,)
        ).fetchone()
        or tx.execute("SELECT 1 FROM agent_loop_states WHERE run_id=? AND version<>0", (identity.run_id,)).fetchone()
    ):
        return True
    return False
