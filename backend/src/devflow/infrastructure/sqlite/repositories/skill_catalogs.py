"""Storage for frozen per-Run skill catalogs."""

import sqlite3

from devflow.application.common.artifacts import ArtifactRef
from devflow.application.skills.catalog import SKILL_CATALOG_KIND
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.tools.validation import canonical_bytes


def for_run(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT artifact_id,content_hash,workspace_id FROM run_skill_catalogs WHERE run_id=?", (run_id,)
    ).fetchone()
    return row


def insert(tx: SqliteUnitOfWork, run_id: str, workspace_id: str, artifact: ArtifactRef, now: str) -> None:
    tx.execute(
        "INSERT INTO run_skill_catalogs VALUES (?,?,?,?,?)",
        (run_id, workspace_id, artifact.artifact_id, artifact.sha256, now),
    )


def published_artifact(database: SqliteDatabase, run_id: str, artifact_id: str) -> sqlite3.Row | None:
    return database.read_one(
        "SELECT content_hash FROM artifacts WHERE id=? AND run_id=? AND kind=?",
        (artifact_id, run_id, SKILL_CATALOG_KIND),
    )


def artifact(tx: SqliteUnitOfWork, run_id: str, artifact_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT content_hash,kind FROM artifacts WHERE id=? AND run_id=?", (artifact_id, run_id)
    ).fetchone()
    return row


def matching_sources(tx: SqliteUnitOfWork, run_id: str, source_ids: tuple[str, ...]) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT artifact_id FROM run_skill_catalogs WHERE run_id=? AND artifact_id IN (SELECT value FROM json_each(?))",
        (run_id, canonical_bytes(list(source_ids)).decode()),
    ).fetchall()
