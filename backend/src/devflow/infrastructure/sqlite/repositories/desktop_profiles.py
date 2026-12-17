"""SQLite queries for versioned desktop model profiles."""

import sqlite3

from devflow.infrastructure.sqlite import SqliteUnitOfWork

Reader = SqliteUnitOfWork | sqlite3.Connection


def head(reader: Reader, config_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT config_version,revoked_at FROM provider_configuration_heads WHERE config_id=?",
        (config_id,),
    ).fetchone()
    return row


def in_use(reader: Reader, config_id: str) -> bool:
    return reader.execute(
        "SELECT 1 FROM run_configurations c JOIN runs r ON r.id=c.run_id "
        "WHERE c.provider_config_id=? AND r.status NOT IN ('succeeded','failed','cancelled') LIMIT 1",
        (config_id,),
    ).fetchone() is not None


def config_ids(reader: Reader) -> list[sqlite3.Row]:
    return reader.execute(
        "SELECT DISTINCT config_id FROM desktop_profile_versions ORDER BY config_id"
    ).fetchall()


def profile(reader: Reader, config_id: str, version: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT * FROM desktop_profile_versions WHERE config_id=? AND config_version=?",
        (config_id, version),
    ).fetchone()
    return row


def provider_configuration(reader: Reader, config_id: str, version: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT * FROM provider_configurations WHERE config_id=? AND config_version=?",
        (config_id, version),
    ).fetchone()
    return row


def receipt(reader: Reader, scope: str, key: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT * FROM command_receipts WHERE scope=? AND idempotency_key=?", (scope, key)
    ).fetchone()
    return row


def revoked_audit(reader: Reader, config_id: str, version: int, occurred_at: str) -> bool:
    return reader.execute(
        "SELECT 1 FROM provider_configuration_audit WHERE config_id=? AND config_version=? "
        "AND action='revoked' AND occurred_at=?",
        (config_id, version, occurred_at),
    ).fetchone() is not None


def has_profile(reader: Reader, config_id: str) -> bool:
    return reader.execute(
        "SELECT 1 FROM desktop_profile_versions WHERE config_id=? LIMIT 1", (config_id,)
    ).fetchone() is not None


def page_current(reader: Reader, after: str, limit: int) -> list[sqlite3.Row]:
    return reader.execute(
        "SELECT DISTINCT config_id FROM desktop_profile_versions WHERE config_id>? "
        "ORDER BY config_id LIMIT ?", (after, limit)
    ).fetchall()


def history(reader: Reader, config_id: str, after_version: int, limit: int) -> list[sqlite3.Row]:
    return reader.execute(
        "SELECT config_version FROM desktop_profile_versions WHERE config_id=? "
        "AND config_version>? ORDER BY config_version LIMIT ?", (config_id, after_version, limit)
    ).fetchall()


def insert_profile(
    tx: SqliteUnitOfWork, config_id: str, version: int, proposal: str,
    profile_document: str, profile_hash: str, created_at: str,
) -> None:
    tx.execute(
        "INSERT INTO desktop_profile_versions "
        "(config_id,config_version,proposal,profile_document,profile_hash,created_at) VALUES(?,?,?,?,?,?)",
        (config_id, version, proposal, profile_document, profile_hash, created_at),
    )
