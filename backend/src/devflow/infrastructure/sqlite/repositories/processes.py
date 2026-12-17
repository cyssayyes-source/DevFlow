"""Process preparation, dispatch evidence and results on caller-owned SQLite readers."""

import sqlite3

from devflow.infrastructure.sqlite import SqliteUnitOfWork


def manifest_hash(tx: SqliteUnitOfWork, call_id: str) -> str | None:
    row = tx.execute("SELECT manifest_hash FROM process_plans WHERE call_id=?", (call_id,)).fetchone()
    return None if row is None else str(row["manifest_hash"])


def progress_record(tx: SqliteUnitOfWork, call_id: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT p.spec,p.workspace,p.environment_digest,p.spec_digest,r.* FROM process_plans p "
        "JOIN process_results r USING(call_id) WHERE p.call_id=? AND p.run_id=?", (call_id, run_id)
    ).fetchone()
    return row


def insert_plan(
    tx: SqliteUnitOfWork,
    call_id: str,
    run_id: str,
    manifest_id: str,
    digest: str,
    reservation_id: str,
    spec: str,
    spec_digest: str,
    workspace: str,
    environment_digest: str,
    now: str,
) -> None:
    tx.execute(
        "INSERT INTO process_plans VALUES (?,?,?,?,?,?,?,?,?,?)",
        (call_id, run_id, manifest_id, digest, reservation_id, spec, spec_digest, workspace, environment_digest, now),
    )


def published(connection: sqlite3.Connection, reference: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM process_plans WHERE json_extract(workspace,'$.execution_workspace_ref')=?", (reference,)
        ).fetchone()
        is not None
    )


def insert_result(
    tx: SqliteUnitOfWork,
    call_id: str,
    evidence: str,
    stdout: str,
    stderr: str,
    observation: str | None,
    outcome: str,
    disposed: bool,
    observed_at: str,
) -> None:
    tx.execute(
        "INSERT INTO process_results VALUES (?,?,?,?,?,?,?,?)",
        (call_id, evidence, stdout, stderr, observation, outcome, int(disposed), observed_at),
    )


def approval_basis(connection: sqlite3.Connection, call_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = connection.execute(
        "SELECT c.*,p.spec,p.workspace,p.environment_digest,p.spec_digest FROM tool_calls c "
        "JOIN process_plans p ON p.call_id=c.id WHERE c.id=?",
        (call_id,),
    ).fetchone()
    return row


def dispatch_basis(connection: sqlite3.Connection, call_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = connection.execute(
        "SELECT c.*,p.spec,p.spec_digest,p.environment_digest,p.workspace,"
        "r.execution_epoch AS current_epoch,r.worker_id AS current_worker,r.status AS run_status,"
        "r.cancel_requested_at,r.stop_reason,k.execution_policy_digest AS current_policy "
        "FROM tool_calls c JOIN process_plans p ON p.call_id=c.id JOIN process_authorizations a ON a.call_id=c.id "
        "JOIN runs r ON r.id=c.run_id JOIN run_configurations k ON k.run_id=c.run_id "
        "JOIN workspace_claims w ON w.run_id=r.id AND w.workspace_id=r.workspace_id WHERE c.id=?",
        (call_id,),
    ).fetchone()
    return row


def cleanup_basis(connection: sqlite3.Connection, call_id: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = connection.execute(
        "SELECT c.request,c.status,c.reservation_id,p.workspace FROM tool_calls c "
        "JOIN process_plans p ON p.call_id=c.id WHERE c.id=? AND c.run_id=?",
        (call_id, run_id),
    ).fetchone()
    return row
