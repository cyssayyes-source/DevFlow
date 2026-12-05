"""Application catalog metadata and management bridge over the shared blob store."""

from __future__ import annotations

from dataclasses import dataclass, field

from devflow.infrastructure.artifacts.store import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata, VerifiedCatalogArtifact
from devflow.runtime.ports.artifacts import (
    ArtifactAccessDenied, ArtifactLimitExceeded, ArtifactRef, CatalogArtifactRecord,
    validate_artifact_id,
)
from devflow.runtime.ports.tools import ArtifactRef as ToolArtifactRef


class SqliteCatalogArtifactRegistry:
    """Committed application ownership, distinct from the Run artifact registry."""

    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    def get_catalog_artifact(self, artifact_id: str) -> CatalogArtifactRecord | None:
        validate_artifact_id(artifact_id)
        with self._database.snapshot() as connection:
            row = connection.execute("SELECT * FROM catalog_artifacts WHERE id=?", (artifact_id,)).fetchone()
            if row is None:
                return None
            if connection.execute("SELECT 1 FROM artifacts WHERE id=?", (artifact_id,)).fetchone() is not None:
                raise ArtifactAccessDenied("Artifact has conflicting Run and catalog ownership")
            return CatalogArtifactRecord(row["owner_id"], ArtifactRef(
                row["id"], row["content_hash"], row["size"], row["classification"],
            ))


@dataclass(frozen=True, slots=True)
class PreparedCatalogArtifact:
    record: CatalogArtifactRecord
    _verified: VerifiedCatalogArtifact = field(repr=False)
    _issuer: object = field(repr=False, compare=False)


class CatalogArtifactManagement:
    """Never inject this writer or its publication proofs into tools or graphs.

    Pass only ``metadata.read_artifact`` and ``metadata.availability`` to C.
    ``prepare`` performs all file I/O; ``register`` joins the caller's UoW.
    """

    def __init__(self, database: SqliteDatabase, store: LocalArtifactStore, *, owner_id: str) -> None:
        validate_artifact_id(owner_id)
        self._store, self._owner_id = store, owner_id
        self._issuer = object()
        self.metadata = SqliteToolMetadata(database, owner_id=owner_id, reader=self._read)

    def _read(self, reference: ToolArtifactRef, maximum: int) -> bytes:
        if type(maximum) is not int or maximum < 0:
            raise ValueError("Catalog read limit must be nonnegative")
        ref = ArtifactRef(**reference)
        if ref.size_bytes > min(maximum, 1048576):
            raise ArtifactLimitExceeded("Catalog material exceeds the read limit")
        return self._store.read_catalog(ref, owner_id=self._owner_id)

    def prepare(self, content: bytes) -> PreparedCatalogArtifact:
        publication = self._store.publish_catalog_raw(self._owner_id, content)
        verified = self.metadata.prepare_publication(publication, verify=self._store.verify_catalog_publication)
        return PreparedCatalogArtifact(publication.record, verified, self._issuer)

    def register(
        self, transaction: SqliteUnitOfWork, artifact: PreparedCatalogArtifact, *, created_at: str,
    ) -> ToolArtifactRef:
        with transaction._operation():
            if not isinstance(artifact, PreparedCatalogArtifact) or artifact._issuer is not self._issuer:
                raise ArtifactAccessDenied("Catalog preparation belongs to another manager")
            result = self.metadata.register_artifact(transaction, artifact._verified, created_at=created_at)
            if ArtifactRef(**result) != artifact.record.reference or artifact.record.owner_id != self._owner_id:
                raise ArtifactAccessDenied("Catalog preparation metadata changed")
            return result
