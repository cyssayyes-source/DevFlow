"""Run-scoped Agent decisions and loop history. Callers own transaction boundaries."""

import sqlite3

from devflow.agent.decisions import DecisionSource, PlanPointer
from devflow.application.common.artifacts import ArtifactRef
from devflow.infrastructure.sqlite import SqliteUnitOfWork


def run_identity(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.*,c.graph_version,c.state_schema_version,c.deadline_at FROM runs r "
        "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?",
        (run_id,),
    ).fetchone()
    return row


def plan_head(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT plan_id,plan_version FROM agent_plan_heads WHERE run_id=?", (run_id,)
    ).fetchone()
    return row


def configuration(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT requirements,loop_policy FROM agent_configurations WHERE run_id=?", (run_id,)
    ).fetchone()
    return row


def configure(tx: SqliteUnitOfWork, run_id: str, requirements: str, policy: str, state: str | None, now: str) -> None:
    tx.execute("INSERT INTO agent_configurations VALUES (?,?,?,?)", (run_id, requirements, policy, now))
    tx.execute("INSERT INTO agent_plan_heads(run_id) VALUES (?)", (run_id,))
    if state is not None:
        tx.execute("INSERT INTO agent_loop_states(run_id,document) VALUES (?,?)", (run_id, state))


def adoption(tx: SqliteUnitOfWork, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT s.*,a.status AS attempt_status,a.response_ref AS attempt_response,a.local_retirement_ref "
        "FROM model_steps s JOIN model_attempts a ON a.id=s.accepted_attempt_id WHERE s.id=?",
        (step_id,),
    ).fetchone()
    return row


def decision_receipt(tx: SqliteUnitOfWork, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT document,candidate_hash FROM agent_decisions WHERE model_step_id=?", (step_id,)
    ).fetchone()
    return row


def decision(tx: SqliteUnitOfWork, run_id: str, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM agent_decisions WHERE model_step_id=? AND run_id=?", (step_id, run_id)
    ).fetchone()
    return row


def insert_decision(
    tx: SqliteUnitOfWork,
    run_id: str,
    source: DecisionSource,
    role: str,
    document: str,
    artifact: ArtifactRef,
    candidate: str,
    now: str,
) -> None:
    tx.execute(
        "INSERT INTO agent_decisions VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            source.model_step_id,
            run_id,
            source.attempt_id,
            source.response_ref,
            role,
            document,
            artifact.artifact_id,
            artifact.sha256,
            candidate,
            now,
        ),
    )


def replan(tx: SqliteUnitOfWork, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT run_id,reason_ref FROM agent_replans WHERE model_step_id=?", (step_id,)
    ).fetchone()
    return row


def insert_replan(tx: SqliteUnitOfWork, run_id: str, step_id: str, reason: str, now: str) -> None:
    tx.execute("INSERT INTO agent_replans VALUES (?,?,?,?)", (step_id, run_id, reason, now))


def has_pending_tools(tx: SqliteUnitOfWork, run_id: str) -> bool:
    return (
        tx.execute(
            "SELECT 1 FROM tool_calls WHERE run_id=? AND status IN ('planned','started','unknown') LIMIT 1", (run_id,)
        ).fetchone()
        is not None
    )


def has_plan_history(tx: SqliteUnitOfWork, run_id: str) -> bool:
    return tx.execute("SELECT 1 FROM agent_plans WHERE run_id=? LIMIT 1", (run_id,)).fetchone() is not None


def has_open_waits(tx: SqliteUnitOfWork, run_id: str) -> bool:
    return (
        tx.execute(
            "SELECT 1 FROM approvals WHERE run_id=? AND settled=0 UNION ALL "
            "SELECT 1 FROM questions WHERE run_id=? AND settled=0 LIMIT 1",
            (run_id, run_id),
        ).fetchone()
        is not None
    )


def completion(tx: SqliteUnitOfWork, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT id,report_ref FROM agent_completion_candidates WHERE model_step_id=?", (step_id,)
    ).fetchone()
    return row


def completion_candidate(tx: SqliteUnitOfWork, candidate_id: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT c.*,d.document,d.candidate_hash FROM agent_completion_candidates c "
        "JOIN agent_decisions d ON d.model_step_id=c.model_step_id WHERE c.id=? AND c.run_id=?",
        (candidate_id, run_id),
    ).fetchone()
    return row


def insert_completion(
    tx: SqliteUnitOfWork,
    identifier: str,
    run_id: str,
    pointer: PlanPointer | None,
    step_id: str,
    report: str,
    basis: str,
    now: str,
) -> None:
    tx.execute(
        "INSERT INTO agent_completion_candidates VALUES (?,?,?,?,?,?,?,?)",
        (
            identifier,
            run_id,
            None if pointer is None else pointer.plan_id,
            None if pointer is None else pointer.version,
            step_id,
            report,
            basis,
            now,
        ),
    )


def loop_state(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT s.document,s.version,c.loop_policy FROM agent_loop_states s "
        "JOIN agent_configurations c USING(run_id) WHERE run_id=?",
        (run_id,),
    ).fetchone()
    return row


def group_evidence(reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str, group_ref: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT evidence_ref FROM tool_group_results WHERE group_ref=? AND run_id=?", (group_ref, run_id)
    ).fetchone()
    return row


def loop_receipt(reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str, event_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT event,previous_state,update_document FROM agent_loop_events WHERE run_id=? AND event_id=?",
        (run_id, event_id),
    ).fetchone()
    return row


def append_event(
    tx: SqliteUnitOfWork,
    run_id: str,
    event_id: str,
    version: int,
    event: str,
    previous: str,
    update: str,
    source: str,
    now: str,
    state: str,
) -> bool:
    """The caller must roll back the event if advancing the state loses the version check."""
    tx.execute(
        "INSERT INTO agent_loop_events VALUES (?,?,?,?,?,?,?,?)",
        (
            run_id,
            event_id,
            version + 1,
            event,
            previous,
            update,
            source,
            now,
        ),
    )
    changed = tx.execute(
        "UPDATE agent_loop_states SET document=?,version=version+1 WHERE run_id=? AND version=?",
        (state, run_id, version),
    )
    return changed.rowcount == 1
