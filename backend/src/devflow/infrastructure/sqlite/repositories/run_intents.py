"""Persistence for native Run confirmation. The caller owns the transaction."""

import sqlite3
from typing import Any

from devflow.infrastructure.sqlite import SqliteUnitOfWork

Reader = SqliteUnitOfWork | sqlite3.Connection


def load(reader: Reader, intent_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute("SELECT * FROM run_creation_intents WHERE id=?", (intent_id,)).fetchone()
    return row


def for_run(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM run_creation_intents WHERE run_id=?", (run_id,)).fetchone()
    return row


def authorization(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.session_id,r.worker_id,r.execution_epoch,c.config_snapshot,c.config_hash "
        "FROM runs r JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?",
        (run_id,),
    ).fetchone()
    return row


def receipt_facts(
    reader: Reader, row: sqlite3.Row
) -> tuple[sqlite3.Row | None, sqlite3.Row | None, sqlite3.Row | None]:
    receipt = reader.execute(
        "SELECT * FROM command_receipts WHERE scope=? AND idempotency_key=?",
        ("create_run:" + row["session_id"], row["idempotency_key"]),
    ).fetchone()
    config = reader.execute("SELECT * FROM run_configurations WHERE run_id=?", (row["run_id"],)).fetchone()
    inputs = reader.execute("SELECT * FROM run_inputs WHERE run_id=?", (row["run_id"],)).fetchone()
    return receipt, config, inputs


def existing(tx: SqliteUnitOfWork, session_id: str, key: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM run_creation_intents WHERE session_id=? AND idempotency_key=?", (session_id, key)
    ).fetchone()
    return row


def credential_state(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT status,execution_epoch,cancel_requested_at FROM runs WHERE id=?", (run_id,)
    ).fetchone()
    return row


def trigger_message(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (run_id,)
    ).fetchone()
    return row


def credential_receipt(reader: Reader, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT * FROM command_receipts WHERE scope=? AND idempotency_key='install'",
        ("run_credential:" + run_id,),
    ).fetchone()
    return row


def has_receipt(tx: Reader, scope: str, key: str) -> bool:
    return (
        tx.execute("SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=?", (scope, key)).fetchone()
        is not None
    )


def generation_receipt(reader: Reader, intent_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT * FROM command_receipts WHERE scope=? AND idempotency_key='receive'",
        ("generation_confirm:" + intent_id,),
    ).fetchone()
    return row


def insert(tx: SqliteUnitOfWork, document: dict[str, Any], encoded: str, digest: str) -> None:
    tx.execute(
        """INSERT INTO run_creation_intents(id,session_id,idempotency_key,worker_id,
                    instance_id,confirmation_scope,document,document_hash,created_at,expires_at,status)
                    VALUES(?,?,?,?,?,?,?,?,?,?,'prepared')""",
        (
            document["id"],
            document["session_id"],
            document["idempotency_key"],
            document["worker_id"],
            document["instance_id"],
            document["confirmation_scope"],
            encoded,
            digest,
            document["created_at"],
            document["expires_at"],
        ),
    )


def confirmation_used(tx: SqliteUnitOfWork, instance_id: str, scope: str, confirmation_id: str) -> bool:
    return (
        tx.execute(
            "SELECT 1 FROM run_creation_intents WHERE instance_id=? AND confirmation_scope=? AND confirmation_id=?",
            (instance_id, scope, confirmation_id),
        ).fetchone()
        is not None
    )


def consume(
    tx: SqliteUnitOfWork, intent_id: str, run_id: str, confirmation_id: str, receipt_hash: str, consumed_at: str
) -> None:
    tx.execute(
        """UPDATE run_creation_intents SET status='consumed',run_id=?,confirmation_id=?,
                    receipt_hash=?,consumed_at=? WHERE id=? AND status='prepared'""",
        (run_id, confirmation_id, receipt_hash, consumed_at, intent_id),
    )


def revoke(tx: SqliteUnitOfWork, intent_id: str, revoked_at: str) -> None:
    tx.execute("UPDATE run_creation_intents SET status='revoked',revoked_at=? WHERE id=?", (revoked_at, intent_id))
