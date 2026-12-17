"""Role publication and ordered tool mappings in the caller's transaction."""

import sqlite3

from devflow.agent.decisions import DecisionSource
from devflow.infrastructure.sqlite import SqliteUnitOfWork


def adoption(tx: SqliteUnitOfWork, run_id: str, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT s.*,a.request AS attempt_request,a.status AS attempt_status,"
        "a.response_ref AS attempt_response,a.result,a.execution_epoch AS attempt_epoch,"
        "a.attempt_no AS attempt_no,a.request_id AS attempt_request_id,"
        "a.worker_id AS attempt_worker,a.local_finished_at,r.id AS retirement_ref,"
        "r.execution_epoch AS retirement_epoch,r.worker_id AS retirement_worker,"
        "r.request_task_done,r.provider_closed FROM model_steps s "
        "JOIN model_attempts a ON a.id=s.accepted_attempt_id "
        "LEFT JOIN model_retirements r ON r.id=a.local_retirement_ref AND r.attempt_id=a.id "
        "WHERE s.id=? AND s.run_id=?",
        (step_id, run_id),
    ).fetchone()
    return row


def artifact(tx: SqliteUnitOfWork, artifact_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT id,run_id,content_hash,size,classification,kind FROM artifacts WHERE id=?", (artifact_id,)
    ).fetchone()
    return row


def step_candidates(tx: SqliteUnitOfWork, run_id: str) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT source,candidate_ref FROM role_candidates "
        "WHERE run_id=? AND kind='step_candidate' ORDER BY model_step_id", (run_id,)
    ).fetchall()


def find(tx: SqliteUnitOfWork, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM role_candidates WHERE model_step_id=?", (step_id,)).fetchone()
    return row


def for_group(tx: SqliteUnitOfWork, run_id: str, group_ref: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT c.* FROM role_candidates c JOIN role_tool_groups g ON g.model_step_id=c.model_step_id "
        "WHERE g.group_ref=? AND g.run_id=?",
        (group_ref, run_id),
    ).fetchone()
    return row


def group_for_step(tx: SqliteUnitOfWork, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM role_tool_groups WHERE model_step_id=?", (step_id,)).fetchone()
    return row


def group_document(tx: SqliteUnitOfWork, run_id: str, group_ref: str) -> str | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT document FROM role_tool_groups WHERE group_ref=? AND run_id=?", (group_ref, run_id)
    ).fetchone()
    return None if row is None else str(row["document"])


def mappings(tx: SqliteUnitOfWork, group_ref: str) -> list[sqlite3.Row]:
    rows: list[sqlite3.Row] = tx.execute(
        "SELECT * FROM role_tool_mappings WHERE group_ref=? ORDER BY ordinal", (group_ref,)
    ).fetchall()
    return rows


def call_group_mapping(tx: SqliteUnitOfWork, call_id: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT g.document,g.group_ref FROM role_tool_groups g "
        "JOIN role_tool_mappings m USING(group_ref) WHERE m.call_id=? AND m.run_id=?",
        (call_id, run_id),
    ).fetchone()
    return row


def group_decision(tx: SqliteUnitOfWork, run_id: str, group_ref: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT g.model_step_id,g.document,d.document AS decision FROM role_tool_groups g "
        "JOIN agent_decisions d ON d.model_step_id=g.model_step_id AND d.run_id=g.run_id "
        "WHERE g.group_ref=? AND g.run_id=?", (group_ref, run_id),
    ).fetchone()
    return row


def insert(
    tx: SqliteUnitOfWork,
    run_id: str,
    source: DecisionSource,
    *,
    role: str,
    kind: str,
    source_document: str,
    context: str,
    adoption_hash: str,
    candidate_ref: str,
    candidate_hash: str,
    content: str,
    decision: str,
    stamp: str,
) -> None:
    tx.execute(
        "INSERT INTO role_candidates VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            source.model_step_id,
            run_id,
            source.attempt_id,
            source.response_ref,
            role,
            kind,
            source_document,
            context,
            adoption_hash,
            candidate_ref,
            candidate_hash,
            content,
            decision,
            stamp,
        ),
    )


def insert_group(tx: SqliteUnitOfWork, run_id: str, source: DecisionSource, group_ref: str, document: str) -> None:
    tx.execute(
        "INSERT INTO role_tool_groups VALUES (?,?,?,?,?)",
        (group_ref, source.model_step_id, source.attempt_id, run_id, document),
    )


def insert_mapping(
    tx: SqliteUnitOfWork,
    run_id: str,
    source: DecisionSource,
    group_ref: str,
    *,
    call_id: str,
    ordinal: int,
    provider_call_id: str,
    provider_name: str,
    document: str,
) -> None:
    tx.execute(
        "INSERT INTO role_tool_mappings VALUES (?,?,?,?,?,?,?,?,?)",
        (
            call_id,
            group_ref,
            source.model_step_id,
            source.attempt_id,
            run_id,
            ordinal,
            provider_call_id,
            provider_name,
            document,
        ),
    )
