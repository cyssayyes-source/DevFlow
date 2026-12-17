"""Persistence for backend process ownership and Run epoch bindings."""

import sqlite3

from devflow.agent.state.ports import GraphIdentity
from devflow.infrastructure.sqlite import SqliteUnitOfWork


def owner(tx: SqliteUnitOfWork, worker_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM backend_owners WHERE worker_id=?", (worker_id,)
    ).fetchone()
    return row


def worker_has_run(tx: SqliteUnitOfWork, worker_id: str) -> bool:
    return tx.execute("SELECT 1 FROM runs WHERE worker_id=? LIMIT 1", (worker_id,)).fetchone() is not None


def insert_owner(
    tx: SqliteUnitOfWork, worker_id: str, instance_id: str,
    process_identity: str, storage_binding: str, registered_at: str,
) -> None:
    tx.execute(
        "INSERT INTO backend_owners VALUES(?,?,?,?,?)",
        (worker_id, instance_id, process_identity, storage_binding, registered_at),
    )


def bind_run(tx: SqliteUnitOfWork, identity: GraphIdentity, worker_id: str, now: str) -> None:
    tx.execute(
        "INSERT INTO run_backend_owners VALUES(?,?,?,?)",
        (identity.run_id, identity.execution_epoch, worker_id, now),
    )
