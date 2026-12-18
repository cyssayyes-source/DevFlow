"""Validation evidence and requirements history. The caller owns each transaction."""

from dataclasses import dataclass
import sqlite3

from devflow.application.workspace_validation.ports import PolicyDocument
from devflow.infrastructure.sqlite import SqliteUnitOfWork


def artifact(tx: SqliteUnitOfWork | sqlite3.Connection, artifact_id: str, run_id: str) -> sqlite3.Row | None:
    result: sqlite3.Row | None = tx.execute(
        "SELECT content_hash,size,classification,id,kind FROM artifacts WHERE id=? AND run_id=?",
        (artifact_id, run_id),
    ).fetchone()
    return result


def request_document(connection: sqlite3.Connection, call_id: str) -> sqlite3.Row | None:
    result: sqlite3.Row | None = connection.execute(
        "SELECT document,request_ref FROM validation_requests WHERE call_id=?", (call_id,)
    ).fetchone()
    return result


def request_hash(tx: SqliteUnitOfWork, call_id: str) -> sqlite3.Row | None:
    result: sqlite3.Row | None = tx.execute(
        "SELECT request_hash FROM validation_requests WHERE call_id=?", (call_id,)
    ).fetchone()
    return result


def superseded_document(tx: SqliteUnitOfWork, record_id: str, run_id: str) -> sqlite3.Row | None:
    result: sqlite3.Row | None = tx.execute(
        "SELECT v.document FROM validation_records r JOIN validation_requests v ON v.call_id=r.call_id "
        "WHERE r.id=? AND r.run_id=?",
        (record_id, run_id),
    ).fetchone()
    return result


def insert_request(
    tx: SqliteUnitOfWork,
    *,
    call_id: str,
    run_id: str,
    execution_epoch: int,
    scope_id: str,
    request_ref: str,
    request_hash: str,
    document: str,
    source_ref: str,
    requirements_ref: str,
    spec_digest: str,
    supersedes_id: str | None,
    worker_id: str,
    created_at: str,
) -> None:
    tx.execute(
        "INSERT INTO validation_requests VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            call_id,
            run_id,
            execution_epoch,
            scope_id,
            request_ref,
            request_hash,
            document,
            source_ref,
            requirements_ref,
            spec_digest,
            supersedes_id,
            worker_id,
            created_at,
        ),
    )


def original_request(tx: SqliteUnitOfWork, call_id: str) -> sqlite3.Row | None:
    result: sqlite3.Row | None = tx.execute(
        "SELECT v.*,c.request AS call_request,c.status,c.reservation_id,p.spec_digest AS actual_spec "
        "FROM validation_requests v JOIN tool_calls c ON c.id=v.call_id "
        "JOIN process_plans p ON p.call_id=c.id WHERE v.call_id=?",
        (call_id,),
    ).fetchone()
    return result


def process_authorization(tx: SqliteUnitOfWork, call_id: str) -> sqlite3.Row | None:
    result: sqlite3.Row | None = tx.execute(
        "SELECT 1 FROM process_authorizations WHERE call_id=?", (call_id,)
    ).fetchone()
    return result


def input_state(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    result: sqlite3.Row | None = tx.execute(
        "SELECT received_input_seq,applied_input_seq,context_revision FROM runs WHERE id=?", (run_id,)
    ).fetchone()
    return result


def insert_precapture(
    tx: SqliteUnitOfWork,
    *,
    call_id: str,
    capture_id: str,
    request_hash: str,
    reservation_id: str,
    documents: str,
    capture_ref: str,
    captured_at: str,
) -> None:
    tx.execute(
        "INSERT INTO validation_precaptures VALUES (?,?,?,?,?,?,?)",
        (call_id, capture_id, request_hash, reservation_id, documents, capture_ref, captured_at),
    )


def reservation(connection: sqlite3.Connection, call_id: str) -> sqlite3.Row | None:
    result: sqlite3.Row | None = connection.execute(
        "SELECT v.request_hash,p.request_hash,p.reservation_id FROM validation_requests v "
        "LEFT JOIN validation_precaptures p ON p.call_id=v.call_id WHERE v.call_id=?",
        (call_id,),
    ).fetchone()
    return result


def insert_record(
    tx: SqliteUnitOfWork,
    *,
    record_id: str,
    call_id: str,
    run_id: str,
    request_hash: str,
    capture_id: str,
    result_ref: str,
    observed_result: str,
    documents: str,
    validation_status: str,
    applicability: str,
    supersedes_id: str | None,
    completed_at: str,
) -> None:
    tx.execute(
        "INSERT INTO validation_records VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            record_id,
            call_id,
            run_id,
            request_hash,
            capture_id,
            result_ref,
            observed_result,
            documents,
            validation_status,
            applicability,
            supersedes_id,
            completed_at,
        ),
    )


def unstarted_result(connection: sqlite3.Connection, call_id: str) -> sqlite3.Row | None:
    result: sqlite3.Row | None = connection.execute(
        "SELECT result FROM tool_calls WHERE id=? AND status IN ('denied','cancelled')", (call_id,)
    ).fetchone()
    return result


def configured_run(db: sqlite3.Connection, run_id: str) -> sqlite3.Row | None:
    result: sqlite3.Row | None = db.execute(
        "SELECT r.*,c.config_snapshot,c.graph_version,c.state_schema_version FROM runs r "
        "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?",
        (run_id,),
    ).fetchone()
    return result


def history(db: sqlite3.Connection, run_id: str, scopes: tuple[str, ...]) -> list[sqlite3.Row]:
    placeholders = ",".join("?" for _ in scopes)
    result: list[sqlite3.Row] = db.execute(
        "SELECT v.call_id,v.scope_id,v.execution_epoch,v.request_ref,v.request_hash,v.supersedes_id,"
        "v.source_ref,v.requirements_ref,v.spec_digest,v.worker_id,v.created_at,"
        "length(CAST(v.document AS BLOB)) AS document_bytes,c.status,c.reservation_id,"
        "r.id AS validation_id,r.result_ref,r.request_hash AS record_hash,r.supersedes_id AS record_supersedes "
        "FROM validation_requests v LEFT JOIN tool_calls c ON c.id=v.call_id "
        "LEFT JOIN validation_records r ON r.call_id=v.call_id "
        f"WHERE v.run_id=? AND v.scope_id IN ({placeholders}) ORDER BY v.rowid LIMIT 129",
        (run_id, *scopes),
    ).fetchall()
    return result


def record(db: sqlite3.Connection, record_id: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT * FROM validation_records WHERE id=? AND run_id=?", (record_id, run_id)
    ).fetchone()
    return row


def request(db: sqlite3.Connection, call_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute("SELECT * FROM validation_requests WHERE call_id=?", (call_id,)).fetchone()
    return row


def precapture(db: sqlite3.Connection, call_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute("SELECT * FROM validation_precaptures WHERE call_id=?", (call_id,)).fetchone()
    return row


def tool_call(db: sqlite3.Connection, call_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute("SELECT * FROM tool_calls WHERE id=?", (call_id,)).fetchone()
    return row


def related_records(db: sqlite3.Connection, run_id: str, scope_id: str, *, limit: int) -> list[sqlite3.Row]:
    rows: list[sqlite3.Row] = db.execute(
        "SELECT v.call_id,v.supersedes_id,r.id FROM validation_requests v "
        "LEFT JOIN validation_records r ON r.call_id=v.call_id WHERE v.run_id=? AND v.scope_id=? "
        "ORDER BY v.rowid LIMIT ?",
        (run_id, scope_id, limit),
    ).fetchall()
    return rows


def latest_policy(db: sqlite3.Connection | SqliteUnitOfWork, workspace_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT * FROM workspace_validation_policies WHERE workspace_id=? ORDER BY version DESC LIMIT 1",
        (workspace_id,),
    ).fetchone()
    return row


def policy(db: sqlite3.Connection | SqliteUnitOfWork, workspace_id: str, version: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT * FROM workspace_validation_policies WHERE workspace_id=? AND version=?", (workspace_id, version)
    ).fetchone()
    return row


def frozen_policy(db: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute("SELECT * FROM run_validation_policies WHERE run_id=?", (run_id,)).fetchone()
    return row


def freeze_source(db: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT r.*,i.trigger_message_id FROM runs r JOIN run_inputs i ON i.run_id=r.id WHERE r.id=?", (run_id,)
    ).fetchone()
    return row


def run_basis(db: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT workspace_id,status,execution_epoch,version FROM runs WHERE id=?", (run_id,)
    ).fetchone()
    return row


def workspace_exists(db: sqlite3.Connection | SqliteUnitOfWork, workspace_id: str) -> bool:
    return db.execute("SELECT 1 FROM workspaces WHERE id=?", (workspace_id,)).fetchone() is not None


@dataclass(frozen=True, slots=True)
class SqlitePolicyLedger:
    tx: SqliteUnitOfWork

    def workspace_exists(self, workspace_id: str) -> bool:
        return workspace_exists(self.tx, workspace_id)

    def current_version(self, workspace_id: str) -> int | None:
        row = latest_policy(self.tx, workspace_id)
        return row["version"] if row else None

    def original(self, workspace_id: str, version: int) -> PolicyDocument | None:
        row = policy(self.tx, workspace_id, version)
        if row is None:
            return None
        return PolicyDocument(row["workspace_id"], row["version"], row["document"], row["policy_hash"], row["created_at"])

    def insert(self, policy: PolicyDocument) -> None:
        self.tx.execute(
            "INSERT INTO workspace_validation_policies (workspace_id,version,document,policy_hash,created_at) "
            "VALUES (?,?,?,?,?)",
            (policy.workspace_id, policy.version, policy.document, policy.sha256, policy.created_at),
        )


def freeze_policy(
    tx: SqliteUnitOfWork,
    run_id: str,
    workspace_id: str,
    version: int | None,
    document: str,
    digest: str,
    requirements_ref: str | None,
    now: str,
) -> None:
    tx.execute(
        "INSERT INTO run_validation_policies VALUES (?,?,?,?,?,?,?)",
        (run_id, workspace_id, version, document, digest, requirements_ref, now),
    )
