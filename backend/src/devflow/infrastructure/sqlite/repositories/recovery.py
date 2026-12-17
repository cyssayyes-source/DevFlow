"""Evidence reads in the current recovery transaction."""

import json
import sqlite3
from dataclasses import asdict
from typing import Any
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


def read_receipt(tx: SqliteUnitOfWork, recovery_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT request_hash,identity FROM unstarted_recoveries WHERE recovery_id=?", (recovery_id,)
    ).fetchone()
    return row


def mark_recovering(tx: SqliteUnitOfWork, run_id: str) -> None:
    tx.execute("UPDATE runs SET status='recovering',version=version+1 WHERE id=?", (run_id,))


def transfer(
    tx: SqliteUnitOfWork,
    identity: GraphIdentity,
    target: GraphIdentity,
    *,
    previous_worker: str,
    worker_id: str,
    version: int,
    lease_expires: str,
) -> bool:
    return (
        tx.execute(
            "UPDATE runs SET status='running',worker_id=?,execution_epoch=?,"
            "version=version+1,lease_expires_at=?,recovery_reason=NULL WHERE id=? AND version=? "
            "AND execution_epoch=? AND worker_id=?",
            (
                worker_id,
                target.execution_epoch,
                lease_expires,
                identity.run_id,
                version,
                identity.execution_epoch,
                previous_worker,
            ),
        ).rowcount
        == 1
    )


def store_receipt(
    tx: SqliteUnitOfWork,
    identity: GraphIdentity,
    target: GraphIdentity,
    *,
    recovery_id: str,
    digest: str,
    previous_worker: str,
    worker_id: str,
    version: int,
    evidence: dict[str, Any],
    now: str,
) -> None:
    def encode(value: dict[str, Any]) -> str:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)

    tx.execute(
        "INSERT INTO unstarted_recoveries VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            recovery_id,
            digest,
            identity.run_id,
            identity.execution_epoch,
            previous_worker,
            target.execution_epoch,
            worker_id,
            version,
            encode(evidence),
            encode(asdict(target)),
            now,
        ),
    )
