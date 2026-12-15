"""Durable artifact registrations staged inside the runtime's business UoW."""

from __future__ import annotations

import sqlite3
from typing import cast

from devflow.infrastructure.sqlite.database import SqliteDatabase, SqliteUnitOfWork
from devflow.application.common.artifacts import (
    ArtifactClassification, ArtifactRecord, ArtifactRef, validate_artifact_id,
)
from devflow.application.common.errors import StorageError


def _record(row: sqlite3.Row) -> ArtifactRecord:
    return ArtifactRecord(
        run_id=row["run_id"],
        reference=ArtifactRef(
            artifact_id=row["id"], sha256=row["content_hash"],
            size_bytes=row["size"],
            classification=cast(ArtifactClassification, row["classification"]),
        ),
        source_artifact_id=row["source_artifact_id"],
        projection_rule_version=row["projection_rule_version"],
    )


class SqliteArtifactRegistry:
    """The read capability exposes only committed immutable registrations.

    ``register`` is an internal runtime operation. Bytes must already have been
    published by the trusted ArtifactStore before it is called. Registration
    does not inspect files or grant a caller access to a Run.
    """

    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    @property
    def database(self) -> SqliteDatabase:
        """Database identity owned by this registry adapter."""
        return self._database

    def get_artifact(self, artifact_id: str) -> ArtifactRecord | None:
        validate_artifact_id(artifact_id)
        row = self._database.read_one("SELECT a.* FROM artifacts AS a WHERE a.id=? "
            "AND NOT EXISTS(SELECT 1 FROM catalog_artifacts WHERE id=a.id)", (artifact_id,))
        return None if row is None else _record(row)

    def register(
        self, transaction: SqliteUnitOfWork, record: ArtifactRecord, *,
        kind: str, created_at: str,
    ) -> ArtifactRecord:
        """Stage an immutable registration; a conflicting retry fails the UoW."""
        with transaction._operation():
            if not isinstance(record, ArtifactRecord):
                raise TypeError("Artifact registration requires a validated record")
            if not isinstance(kind, str) or not 1 <= len(kind) <= 128:
                raise ValueError("Artifact kind must contain 1 to 128 characters")
            if not isinstance(created_at, str) or not created_at:
                raise ValueError("Artifact creation timestamp is required")
            if transaction.execute(
                "SELECT 1 FROM catalog_artifacts WHERE id=?", (record.reference.artifact_id,),
            ).fetchone() is not None:
                raise StorageError("Artifact identity belongs to an application catalog")
            existing = transaction.execute(
                "SELECT * FROM artifacts WHERE id = ?", (record.reference.artifact_id,),
            ).fetchone()
            if existing is not None:
                if _record(existing) != record or existing["kind"] != kind:
                    raise StorageError("Artifact identity is already bound to different metadata")
                return record
            reference = record.reference
            transaction.execute(
                """INSERT INTO artifacts
                   (id, run_id, kind, content_hash, size, created_at, classification,
                    source_artifact_id, projection_rule_version)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (reference.artifact_id, record.run_id, kind, reference.sha256,
                 reference.size_bytes, created_at, reference.classification,
                 record.source_artifact_id, record.projection_rule_version),
            )
            return record
