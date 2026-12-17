"""Transactional model, tool group, and source evidence for replay."""

import sqlite3

from devflow.infrastructure.sqlite import SqliteUnitOfWork


def accepted_attempt(tx: SqliteUnitOfWork, step_id: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT s.*,a.request AS attempt_request,a.result AS attempt_result,"
        "a.attempt_no AS attempt_no,a.request_id AS attempt_request_id,"
        "a.status AS attempt_status,a.response_ref AS attempt_response,a.execution_epoch AS attempt_epoch,"
        "a.worker_id AS attempt_worker,a.local_finished_at,r.id AS retirement_id,r.execution_epoch AS retirement_epoch,"
        "r.worker_id AS retirement_worker,r.request_task_done,r.provider_closed FROM model_steps s "
        "JOIN model_attempts a ON a.id=s.accepted_attempt_id "
        "LEFT JOIN model_retirements r ON r.id=a.local_retirement_ref AND r.attempt_id=a.id "
        "WHERE s.id=? AND s.run_id=?",
        (step_id, run_id),
    ).fetchone()
    return row


def tool_group(tx: SqliteUnitOfWork, step_id: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM role_tool_groups WHERE model_step_id=? AND run_id=?",
        (step_id, run_id),
    ).fetchone()
    return row


def mappings(tx: SqliteUnitOfWork, group_ref: str) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT * FROM role_tool_mappings WHERE group_ref=? ORDER BY ordinal",
        (group_ref,),
    ).fetchall()


def group_result(tx: SqliteUnitOfWork, group_ref: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM tool_group_results WHERE group_ref=? AND run_id=?",
        (group_ref, run_id),
    ).fetchone()
    return row


def closure(tx: SqliteUnitOfWork, call_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM tool_group_closures WHERE call_id=?",
        (call_id,),
    ).fetchone()
    return row


def physical_result(tx: SqliteUnitOfWork, call_id: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT status,result,adopted,request,reservation_id FROM tool_calls WHERE id=? AND run_id=?",
        (call_id, run_id),
    ).fetchone()
    return row


def validation_request(tx: SqliteUnitOfWork, call_id: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT v.document,v.request_ref,v.request_hash FROM validation_requests v JOIN artifacts a ON "
        "a.id=v.request_ref AND a.run_id=v.run_id AND a.kind='validation_request' WHERE v.call_id=? AND v.run_id=?",
        (call_id, run_id),
    ).fetchone()
    return row


def response_for_step(tx: SqliteUnitOfWork, run_id: str, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT response_ref FROM model_replay_sources WHERE run_id=? AND model_step_id=?",
        (run_id, step_id),
    ).fetchone()
    return row


def registered_step(tx: SqliteUnitOfWork, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT document,binding_hash FROM model_replay_sources WHERE model_step_id=?",
        (step_id,),
    ).fetchone()
    return row


def registered_response(tx: SqliteUnitOfWork, response_ref: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT document FROM model_replay_sources WHERE response_ref=?",
        (response_ref,),
    ).fetchone()
    return row


def insert(
    tx: SqliteUnitOfWork,
    response_ref: str,
    run_id: str,
    step_id: str,
    attempt_id: str,
    group_ref: str | None,
    result_ref: str | None,
    document: str,
    binding_hash: str,
    registered_at: str,
) -> None:
    tx.execute(
        "INSERT INTO model_replay_sources VALUES (?,?,?,?,?,?,?,?,?)",
        (response_ref, run_id, step_id, attempt_id, group_ref, result_ref, document, binding_hash, registered_at),
    )


def find(tx: SqliteUnitOfWork, run_id: str, source_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM model_replay_sources WHERE run_id=? AND (response_ref=? OR result_ref=?)",
        (run_id, source_id, source_id),
    ).fetchone()
    return row


def references_for_run(tx: SqliteUnitOfWork, run_id: str) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT response_ref,result_ref FROM model_replay_sources WHERE run_id=?",
        (run_id,),
    ).fetchall()
