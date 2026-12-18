"""Evidence reads in the current recovery transaction."""

import json
import sqlite3
from dataclasses import asdict
from typing import Any
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.application.runs.ports import GraphIdentity
from devflow.infrastructure.sqlite.repositories.events import append_run_event
from devflow.infrastructure.sqlite.repositories.runs import TerminalLedger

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


def failure_cause(tx: sqlite3.Connection | SqliteUnitOfWork, identity: GraphIdentity) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.*,c.graph_version,c.state_schema_version,c.deadline_at FROM runs r "
        "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (identity.run_id,)
    ).fetchone()
    return row


def failed_completion(tx: sqlite3.Connection | SqliteUnitOfWork, run_id: str, candidate_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT report_ref FROM agent_completion_candidates WHERE id=? AND run_id=?", (candidate_id, run_id)
    ).fetchone()
    return row


def latest_graph(reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1", (run_id,)
    ).fetchone()
    return row


def graph_segment(reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str, segment_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT id,status,position FROM graph_segments WHERE id=? AND run_id=?", (segment_id, run_id)
    ).fetchone()
    return row


def failure_receipt(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
        ("failure:" + run_id, run_id),
    ).fetchone()
    return row


def artifact_kind(tx: SqliteUnitOfWork, run_id: str, artifact_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT kind FROM artifacts WHERE id=? AND run_id=?", (artifact_id, run_id)
    ).fetchone()
    return row


def planned_tool_calls(connection: sqlite3.Connection, run_id: str) -> list[sqlite3.Row]:
    rows: list[sqlite3.Row] = connection.execute(
        "SELECT c.id FROM tool_calls c LEFT JOIN process_plans p ON p.call_id=c.id "
        "WHERE c.run_id=? AND c.reservation_id IS NULL AND (c.status='planned' OR "
        "(p.call_id IS NOT NULL AND c.status IN ('cancelled','denied'))) ORDER BY c.rowid", (run_id,)
    ).fetchall()
    return rows


def active_time_facts(tx: SqliteUnitOfWork, run_id: str) -> tuple[sqlite3.Row | None, sqlite3.Row | None]:
    state: sqlite3.Row | None = tx.execute("SELECT * FROM active_time_runs WHERE run_id=?", (run_id,)).fetchone()
    interval: sqlite3.Row | None = tx.execute(
        "SELECT * FROM active_time_intervals WHERE run_id=? ORDER BY ordinal DESC LIMIT 1", (run_id,)
    ).fetchone()
    return state, interval


def request_stop(tx: SqliteUnitOfWork, run_id: str, reason: str) -> None:
    tx.execute("UPDATE runs SET stop_reason=?,version=version+1 WHERE id=?", (reason, run_id))


def request_recovery(tx: SqliteUnitOfWork, run_id: str, reason: str) -> None:
    tx.execute("UPDATE runs SET status='recovering',recovery_reason=? WHERE id=?", (reason, run_id))


def record_failure_intent(tx: SqliteUnitOfWork, run_id: str, reason: str) -> None:
    tx.execute("UPDATE runs SET stop_reason=?,status='recovering',recovery_reason=?,version=version+1 WHERE id=?",
               (reason, reason, run_id))


def require_recovery(tx: SqliteUnitOfWork, run_id: str, reason: str) -> None:
    tx.execute("UPDATE runs SET status='recovery_required',recovery_reason=?,version=version+1 WHERE id=?",
               (reason, run_id))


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


def claimed(tx: SqliteUnitOfWork, run_id: str, workspace_id: str) -> bool:
    return TerminalLedger(tx, run_id).claim(workspace_id) is not None


def account(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    return TerminalLedger(tx, run_id).account()


def status_changed(tx: SqliteUnitOfWork, run_id: str, previous: str, current: str, now: str) -> None:
    append_run_event(tx, run_id, "run.status_changed", {"from": previous, "to": current}, now)
