"""Durable evidence emitted by desktop startup and shutdown."""

from devflow.infrastructure.sqlite import SqliteUnitOfWork


def database_integrity_ok(tx: SqliteUnitOfWork) -> bool:
    return tx.execute("PRAGMA quick_check").fetchall()[0][0] == "ok" and not tx.execute(
        "PRAGMA foreign_key_check"
    ).fetchall()


def insert_evidence(
    tx: SqliteUnitOfWork, evidence_id: str, instance_id: str, shutdown_id: str | None,
    kind: str, evidence: str, now: str,
) -> None:
    tx.execute(
        "INSERT INTO backend_lifecycle_evidence VALUES (?,?,?,?,?,?)",
        (evidence_id, instance_id, shutdown_id, kind, evidence, now),
    )
