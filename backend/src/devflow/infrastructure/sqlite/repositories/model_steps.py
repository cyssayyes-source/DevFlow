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


def artifact_for_run(tx: SqliteUnitOfWork, run_id: str, artifact_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM artifacts WHERE id=? AND run_id=?", (artifact_id, run_id)
    ).fetchone()
    return row


def unresolved_attempt_for_worker(connection: sqlite3.Connection, worker_id: str) -> bool:
    return connection.execute(
        "SELECT 1 FROM model_attempts WHERE worker_id=? AND local_retirement_ref IS NULL LIMIT 1", (worker_id,)
    ).fetchone() is not None


def role_request_for_step(tx: SqliteUnitOfWork, run_id: str, request_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT role,purpose_ref FROM agent_role_requests WHERE run_id=? AND id=?", (run_id, request_id)
    ).fetchone()
    return row


def insert_step(
    tx: SqliteUnitOfWork, *, step_id: str, run_id: str, request_id: str, role: str, schema: str,
    request: str, request_hash: str, basis: str, input_ref: str, input_hash: str, input_bound: int,
    counter_version: str, now: str,
) -> None:
    tx.execute(
        "INSERT INTO model_steps(id,run_id,request_id,role,expected_output_schema,request,request_hash,"
        "basis,input_artifact_id,input_hash,input_bound,counter_version,status,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'prepared',?)",
        (step_id,run_id,request_id,role,schema,request,request_hash,basis,input_ref,input_hash,input_bound,counter_version,now),
    )


def find_by_id(tx: SqliteUnitOfWork, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM model_steps WHERE id=?", (step_id,)).fetchone()
    return row


def ensure_budget_account(tx: SqliteUnitOfWork, run_id: str) -> None:
    tx.execute("INSERT INTO budget_accounts(run_id) VALUES(?) ON CONFLICT DO NOTHING", (run_id,))


def step_attempts(tx: SqliteUnitOfWork, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM model_attempts WHERE model_step_id=? ORDER BY attempt_no DESC LIMIT 1", (step_id,)
    ).fetchone()
    return row


def budget_account_for_reservation(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM budget_accounts WHERE run_id=?", (run_id,)).fetchone()
    return row


def mark_attempt_sending(tx: SqliteUnitOfWork, attempt_id: str, started_at: str) -> bool:
    changed = tx.execute(
        "UPDATE model_attempts SET status='requesting',started_at=? WHERE id=? AND status='reserved'",
        (started_at, attempt_id),
    )
    return changed.rowcount == 1


def mark_attempt_unknown(tx: SqliteUnitOfWork, attempt_id: str) -> None:
    tx.execute(
        "UPDATE model_attempts SET status='unknown',error_code='MODEL_RETIREMENT_UNVERIFIED' "
        "WHERE id=? AND status IN ('reserved','requesting')",
        (attempt_id,),
    )


def insert_retirement(
    tx: SqliteUnitOfWork, retirement_id: str, attempt_id: str, epoch: int, worker_id: str, now: str,
) -> None:
    tx.execute(
        "INSERT INTO model_retirements VALUES(?,?,?,?,1,1,?)",
        (retirement_id, attempt_id, epoch, worker_id, now),
    )


def settle_attempt(
    tx: SqliteUnitOfWork, *, attempt_id: str, status: str, charged_tokens: int,
    measurement_quality: str, usage: str, response_ref: str | None, result: str,
    error_code: str | None, finished_at: str, retirement_id: str,
    retry_at: str | None, retry_ref: str | None,
) -> None:
    tx.execute(
        "UPDATE model_attempts SET status=?,charged_tokens=?,measurement_quality=?,usage=?,response_ref=?,"
        "result=?,error_code=?,local_finished_at=?,local_retirement_ref=?,retry_at=?,retry_ref=? WHERE id=?",
        (status, charged_tokens, measurement_quality, usage, response_ref, result, error_code,
         finished_at, retirement_id, retry_at, retry_ref, attempt_id),
    )


def insert_initial_usage(
    tx: SqliteUnitOfWork, attempt_id: str, usage: str, usage_hash: str, charged_tokens: int, now: str,
) -> None:
    tx.execute(
        "INSERT INTO model_usage_evidence VALUES(?,?,1,?,?,?,?)",
        (attempt_id, "initial", usage, usage_hash, charged_tokens, now),
    )


def settle_budget(
    tx: SqliteUnitOfWork, run_id: str, charged_tokens: int, reserved_tokens: int,
    active_seconds: float, reserved_seconds: int,
) -> None:
    tx.execute(
        "UPDATE budget_accounts SET version=version+1,consumed_tokens=consumed_tokens+?,"
        "reserved_tokens=reserved_tokens-?,active_seconds=active_seconds+?,"
        "reserved_seconds=reserved_seconds-? WHERE run_id=?",
        (charged_tokens, reserved_tokens, active_seconds, reserved_seconds, run_id),
    )


def settle_step(
    tx: SqliteUnitOfWork, step_id: str, status: str,
    accepted_attempt_id: str | None, response_ref: str | None,
) -> None:
    tx.execute(
        "UPDATE model_steps SET status=?,version=version+1,current_attempt_id=NULL,"
        "accepted_attempt_id=?,response_ref=? WHERE id=?",
        (status, accepted_attempt_id, response_ref, step_id),
    )


def usage_evidence(tx: SqliteUnitOfWork, attempt_id: str, evidence_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM model_usage_evidence WHERE attempt_id=? AND evidence_id=?",
        (attempt_id, evidence_id),
    ).fetchone()
    return row


def latest_usage_revision(tx: SqliteUnitOfWork, attempt_id: str) -> int:
    row = tx.execute(
        "SELECT max(revision) FROM model_usage_evidence WHERE attempt_id=?", (attempt_id,)
    ).fetchone()
    return int(row[0])


def insert_usage_revision(
    tx: SqliteUnitOfWork, attempt_id: str, evidence_id: str, revision: int,
    usage: str, usage_hash: str, charged_tokens: int, now: str,
) -> None:
    tx.execute(
        "INSERT INTO model_usage_evidence VALUES(?,?,?,?,?,?,?)",
        (attempt_id, evidence_id, revision, usage, usage_hash, charged_tokens, now),
    )


def apply_usage_revision(
    tx: SqliteUnitOfWork, attempt_id: str, run_id: str, charged_tokens: int,
    previous_charge: int, quality: str, usage: str,
) -> None:
    tx.execute(
        "UPDATE budget_accounts SET version=version+1,consumed_tokens=consumed_tokens+? WHERE run_id=?",
        (charged_tokens - previous_charge, run_id),
    )
    tx.execute(
        "UPDATE model_attempts SET charged_tokens=?,measurement_quality=?,usage=? WHERE id=?",
        (charged_tokens, quality, usage, attempt_id),
    )


def reserve_attempt(
    tx: SqliteUnitOfWork, *, attempt_id: str, run_id: str, step_id: str, step_version: int,
    attempt_no: int, epoch: int, worker_id: str, request_id: str, request: str,
    tokens: int, seconds: int, now: str,
) -> bool:
    tx.execute(
        "INSERT INTO model_attempts(id,run_id,model_step_id,attempt_no,execution_epoch,worker_id,"
        "request_id,request,status,reserved_tokens,reserved_seconds,reserved_at) "
        "VALUES(?,?,?,?,?,?,?,?,'reserved',?,?,?)",
        (attempt_id,run_id,step_id,attempt_no,epoch,worker_id,request_id,request,tokens,seconds,now),
    )
    changed = tx.execute(
        "UPDATE model_steps SET status='requesting',current_attempt_id=?,version=version+1 "
        "WHERE id=? AND version=? AND current_attempt_id IS NULL AND accepted_attempt_id IS NULL",
        (attempt_id,step_id,step_version),
    )
    return changed.rowcount == 1


def reserve_budget(tx: SqliteUnitOfWork, run_id: str, tokens: int, seconds: int) -> None:
    tx.execute(
        "UPDATE budget_accounts SET version=version+1,model_attempts=model_attempts+1,"
        "reserved_tokens=reserved_tokens+?,reserved_seconds=reserved_seconds+? WHERE run_id=?",
        (tokens, seconds, run_id),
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


def has_unretired_attempts_anywhere(tx: SqliteUnitOfWork) -> bool:
    return tx.execute(
        "SELECT 1 FROM model_attempts WHERE local_retirement_ref IS NULL LIMIT 1"
    ).fetchone() is not None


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
