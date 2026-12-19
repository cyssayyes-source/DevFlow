"""Shared tool catalog queries for Run preflight and dispatch."""

import sqlite3
from typing import cast

from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork


def catalog_artifact(tx: sqlite3.Connection | SqliteUnitOfWork, artifact_id: str) -> sqlite3.Row | None:
    return cast(sqlite3.Row | None, tx.execute("SELECT * FROM catalog_artifacts WHERE id=?", (artifact_id,)).fetchone())


def artifact_by_content(
    tx: SqliteDatabase | sqlite3.Connection | SqliteUnitOfWork, owner_id: str, content_hash: str, size: int,
) -> sqlite3.Row | None:
    sql = (
        "SELECT * FROM catalog_artifacts WHERE owner_id=? AND content_hash=? AND size=? "
        "AND classification='restricted_raw' ORDER BY id LIMIT 1"
    )
    parameters = (owner_id, content_hash, size)
    if isinstance(tx, SqliteDatabase):
        return tx.read_one(sql, parameters)
    return cast(sqlite3.Row | None, tx.execute(sql, parameters).fetchone())


def tool_definition(
    tx: sqlite3.Connection | SqliteUnitOfWork, tool_id: str, version: int, owner_id: str
) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        tx.execute(
            "SELECT d.tool_ref,d.definition,a.status,a.revision FROM tool_definitions d "
            "JOIN tool_availability a USING(tool_id,version,owner_id) "
            "WHERE d.tool_id=? AND d.version=? AND d.owner_id=?",
            (tool_id, version, owner_id),
        ).fetchone(),
    )
