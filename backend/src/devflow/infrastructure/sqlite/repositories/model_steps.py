"""Transactional Model Step reads shared by context and compaction."""

import sqlite3

from devflow.infrastructure.sqlite import SqliteUnitOfWork


def for_assembly(tx: SqliteUnitOfWork, run_id: str, assembly_id: str) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT * FROM model_steps WHERE run_id=? AND json_extract(basis,'$.value.sources.assembly_id')=?",
        (run_id, assembly_id),
    ).fetchall()


def find(tx: SqliteUnitOfWork, run_id: str, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM model_steps WHERE id=? AND run_id=?", (step_id, run_id)
    ).fetchone()
    return row


def execution_identity(reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT r.graph_thread_id,r.execution_epoch,r.worker_id,c.graph_version,c.state_schema_version "
        "FROM runs r JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (run_id,)
    ).fetchone()
    return row


def retirement_facts(tx: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> list[sqlite3.Row]:
    rows: list[sqlite3.Row] = tx.execute(
        "SELECT a.id,a.execution_epoch,a.worker_id,a.status,a.local_retirement_ref,a.charged_tokens,"
        "a.local_finished_at,r.attempt_id,r.execution_epoch AS retired_epoch,r.worker_id AS retired_worker,"
        "r.request_task_done,r.provider_closed FROM model_attempts a LEFT JOIN model_retirements r "
        "ON r.id=a.local_retirement_ref WHERE a.run_id=? ORDER BY a.id", (run_id,)
    ).fetchall()
    return rows


def current_run(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.*,c.config_snapshot,c.budget_limits,c.deadline_at FROM runs r "
        "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (run_id,)
    ).fetchone()
    return row


def has_workspace_claim(tx: SqliteUnitOfWork, run_id: str, workspace_id: str) -> bool:
    return tx.execute(
        "SELECT 1 FROM workspace_claims WHERE run_id=? AND workspace_id=?", (run_id, workspace_id)
    ).fetchone() is not None


def successor_registered(tx: SqliteUnitOfWork, run_id: str, request_id: str) -> bool:
    return tx.execute(
        "SELECT 1 FROM compaction_successors WHERE run_id=? AND id=?", (run_id, request_id)
    ).fetchone() is not None


def role_input_basis(tx: SqliteUnitOfWork, request_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT based_input_seq,context_revision FROM agent_role_requests WHERE id=?", (request_id,)
    ).fetchone()
    return row


def request_step(tx: SqliteUnitOfWork, run_id: str, request_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM model_steps WHERE run_id=? AND request_id=?", (run_id, request_id)
    ).fetchone()
    return row


def insert_step(
    tx: SqliteUnitOfWork, *, step_id: str, run_id: str, request_id: str, role: str, schema: str,
    request: str, request_hash: str, basis: str, input_ref: str, input_hash: str, input_bound: int,
    counter_version: int, now: str,
) -> None:
    tx.execute(
        "INSERT INTO model_steps(id,run_id,request_id,role,expected_output_schema,request,request_hash,"
        "basis,input_artifact_id,input_hash,input_bound,counter_version,status,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'prepared',?)",
        (step_id,run_id,request_id,role,schema,request,request_hash,basis,input_ref,input_hash,input_bound,counter_version,now),
    )


def find_attempt(tx: SqliteUnitOfWork, attempt_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM model_attempts WHERE id=?", (attempt_id,)).fetchone()
    return row


def has_attempt(tx: SqliteUnitOfWork, step_id: str) -> bool:
    return tx.execute("SELECT 1 FROM model_attempts WHERE model_step_id=? LIMIT 1", (step_id,)).fetchone() is not None


def attempt_for_run(tx: SqliteUnitOfWork, run_id: str, attempt_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM model_attempts WHERE run_id=? AND id=?", (run_id, attempt_id)
    ).fetchone()
    return row


def retirement(tx: SqliteUnitOfWork, retirement_id: str | None) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM model_retirements WHERE id=?", (retirement_id,)).fetchone()
    return row


def attempt_for_step(
    tx: SqliteUnitOfWork,
    run_id: str,
    step_id: str,
    attempt_id: str | None,
) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM model_attempts WHERE id=? AND run_id=? AND model_step_id=?", (attempt_id, run_id, step_id)
    ).fetchone()
    return row


def latest_attempt(tx: SqliteUnitOfWork, step_id: str) -> str | None:
    row = tx.execute(
        "SELECT id FROM model_attempts WHERE model_step_id=? ORDER BY attempt_no DESC LIMIT 1", (step_id,)
    ).fetchone()
    return None if row is None else str(row["id"])


def has_unretired_attempts(tx: SqliteUnitOfWork, run_id: str) -> bool:
    return (
        tx.execute("SELECT 1 FROM model_attempts WHERE run_id=? AND local_retirement_ref IS NULL", (run_id,)).fetchone()
        is not None
    )


def initial_usage(tx: SqliteUnitOfWork, attempt_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM model_usage_evidence WHERE attempt_id=? AND evidence_id='initial'", (attempt_id,)
    ).fetchone()
    return row


def retry_receipt(tx: SqliteUnitOfWork, attempt_id: str, key: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
        ("model_retry:" + attempt_id, key),
    ).fetchone()
    return row


def retry_receipts(tx: SqliteUnitOfWork, attempt_id: str) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT idempotency_key,response_body FROM command_receipts WHERE scope=?", ("model_retry:" + attempt_id,)
    ).fetchall()


def has_request(tx: SqliteUnitOfWork, run_id: str, request_id: str) -> bool:
    return (
        tx.execute("SELECT 1 FROM model_steps WHERE run_id=? AND request_id=?", (run_id, request_id)).fetchone()
        is not None
    )


def retirement_for_attempt(tx: SqliteUnitOfWork, run_id: str, attempt_id: str | None) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.* FROM model_retirements r JOIN model_attempts a "
        "ON a.local_retirement_ref=r.id WHERE a.id=? AND a.run_id=?",
        (attempt_id, run_id),
    ).fetchone()
    return row


def supersede(tx: SqliteUnitOfWork, step_id: str) -> None:
    tx.execute("UPDATE model_steps SET status='superseded',version=version+1 WHERE id=?", (step_id,))


def count_for_run(tx: SqliteUnitOfWork, run_id: str) -> int:
    return int(tx.execute("SELECT count(*) FROM model_steps WHERE run_id=?", (run_id,)).fetchone()[0])


def execution_basis(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.graph_thread_id,r.execution_epoch,r.worker_id,c.graph_version,"
        "c.state_schema_version,c.config_hash FROM runs r JOIN run_configurations c ON c.run_id=r.id "
        "WHERE r.id=?", (run_id,)
    ).fetchone()
    return row


def original_step(tx: SqliteUnitOfWork, run_id: str, request_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT rowid AS original_rowid,* FROM model_steps WHERE run_id=? AND request_id=?",
        (run_id, request_id),
    ).fetchone()
    return row


def original_ordinal(tx: SqliteUnitOfWork, run_id: str, rowid: int) -> int:
    return int(tx.execute(
        "SELECT count(*) FROM model_steps WHERE run_id=? AND rowid<=?", (run_id, rowid)
    ).fetchone()[0])
