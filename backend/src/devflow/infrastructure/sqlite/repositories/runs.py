"""Read Run snapshots and creation intent ownership in caller-held scopes."""

import sqlite3

from devflow.infrastructure.sqlite import SqliteUnitOfWork


def creation_intent(tx: SqliteUnitOfWork, session_id: str, key: str) -> tuple[str, str] | None:
    row = tx.execute(
        "SELECT id, status FROM run_creation_intents WHERE session_id=? AND idempotency_key=?",
        (session_id, key),
    ).fetchone()
    return None if row is None else (row["id"], row["status"])


def configuration(connection: sqlite3.Connection, run_id: str) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT config_snapshot, config_hash FROM run_configurations WHERE run_id=?", (run_id,)
    ).fetchone()


def configured_run(connection: sqlite3.Connection, run_id: str) -> sqlite3.Row | None:
    return connection.execute(
        """SELECT r.*, c.config_snapshot, c.config_hash FROM runs AS r
           JOIN run_configurations AS c ON c.run_id=r.id WHERE r.id=?""", (run_id,)
    ).fetchone()


def input_snapshot(connection: sqlite3.Connection, run_id: str) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT input_snapshot, input_hash FROM run_inputs WHERE run_id=?", (run_id,)
    ).fetchone()
