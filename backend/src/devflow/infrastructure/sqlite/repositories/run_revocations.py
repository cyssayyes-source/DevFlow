"""Revocation evidence and cancellation receipts in caller-owned SQLite scopes."""

import sqlite3

from devflow.infrastructure.sqlite import SqliteUnitOfWork


def revoked(tx: SqliteUnitOfWork, run_id: str) -> bool:
    return tx.execute("SELECT 1 FROM run_authorization_revocations WHERE run_id=?", (run_id,)).fetchone() is not None


def original(reader: SqliteUnitOfWork | sqlite3.Connection, intent_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT * FROM run_authorization_revocations WHERE intent_id=?", (intent_id,)
    ).fetchone()
    return row


def cancellation_receipt(tx: SqliteUnitOfWork, run_id: str, key: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT response_body,response_status FROM command_receipts WHERE scope=? AND idempotency_key=?",
        ("cancel:" + run_id, key),
    ).fetchone()
    return row


def run_state(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.*,c.graph_version,c.state_schema_version FROM runs r "
        "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?",
        (run_id,),
    ).fetchone()
    return row


def record(
    tx: SqliteUnitOfWork,
    *,
    intent_id: str,
    run_id: str,
    key: str,
    request_hash: str,
    response: str,
    response_hash: str,
    cancellation_key: str | None,
    revoked_at: str,
) -> None:
    tx.execute(
        """INSERT INTO run_authorization_revocations
        (intent_id,run_id,idempotency_key,request_hash,response,response_hash,cancellation_key,revoked_at)
        VALUES(?,?,?,?,?,?,?,?)""",
        (intent_id, run_id, key, request_hash, response, response_hash, cancellation_key, revoked_at),
    )
