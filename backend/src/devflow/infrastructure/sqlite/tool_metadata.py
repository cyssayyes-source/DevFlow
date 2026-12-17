"""Transactional tool management over C's validated immutable tool definitions."""

from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Callable
from datetime import datetime
import os
import sqlite3
from typing import Literal, cast

from contracts.validation import loads, validate
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories.tool_catalog import catalog_artifact
from devflow.application.common.artifacts import CatalogArtifactPublication, validate_artifact_id
from devflow.application.common.errors import StorageError
from devflow.tools.types import ArtifactRef, ToolAvailability, ToolDefinition, ToolRef
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import ArtifactReader, SchemaCatalog, canonical_bytes, read_artifact, validate_harness


AvailabilityStatus = Literal["enabled", "disabled", "revoked", "unavailable"]


@dataclass(frozen=True, slots=True)
class VerifiedCatalogArtifact:
    """In-process proof from a trusted reader; not a wire or authorization token."""

    reference: bytes
    _issuer: object = field(repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class VerifiedToolDefinition:
    """Validated by C before opening the business transaction."""

    tool: bytes
    definition: bytes
    references: tuple[bytes, ...]
    _issuer: object = field(repr=False, compare=False)


def _timestamp(value: str) -> None:
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("A timezone-aware creation timestamp is required")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("A timezone-aware creation timestamp is required") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("A timezone-aware creation timestamp is required")


def _reference(row: sqlite3.Row) -> ArtifactRef:
    return {"artifact_id": row["id"], "sha256": row["content_hash"], "size_bytes": row["size"],
            "classification": cast(Literal["restricted_raw", "redacted_projection"], row["classification"])}


def _definition_references(tool: ToolRef, definition: ToolDefinition) -> tuple[ArtifactRef, ...]:
    references = [tool["definition_ref"], definition["description_ref"],
                  definition["input_schema"]["document_ref"], definition["output_schema"]["document_ref"],
                  definition["effect_profile_ref"], definition["permission_profile_ref"]]
    if definition["verifier_profile_ref"] is not None:
        references.append(definition["verifier_profile_ref"])
    unique: dict[str, ArtifactRef] = {}
    for reference in references:
        previous = unique.setdefault(reference["artifact_id"], reference)
        if previous != reference:
            raise StorageError("Tool definition contains conflicting artifact references")
    return tuple(unique.values())


class SqliteToolMetadata:
    """Trusted management capability, never injected into graphs or tool code.

    The owner is an application catalog identity, never a synthetic Run. All
    bytes are read and C's schemas compiled during prepare methods, outside the
    caller's UoW. Registration repeats committed metadata checks in the UoW.
    Only ``availability`` and ``read_artifact`` are passed to C's ToolRegistry.
    """

    def __init__(self, database: SqliteDatabase, *, owner_id: str, reader: ArtifactReader) -> None:
        validate_artifact_id(owner_id)
        if not callable(reader):
            raise TypeError("A trusted catalog artifact reader is required")
        self._database, self._owner_id, self._reader = database, owner_id, reader
        self._issuer = object()
        # SchemaCatalog is bounded and content-addressed. Keep this owner-scoped
        # registry for the metadata lifetime so repeated registrations reuse
        # compiled validators while read_artifact still verifies bytes each time.
        self._schemas = SchemaCatalog(self.read_artifact)

    @property
    def database(self) -> SqliteDatabase:
        """Database identity owned by this metadata adapter."""
        return self._database

    def _require_transaction(self, transaction: SqliteUnitOfWork) -> None:
        databases = transaction.execute("PRAGMA database_list").fetchall()
        main = next((row["file"] for row in databases if row["name"] == "main"), None)
        expected = os.path.normcase(os.path.abspath(self._database.path))
        if main is None or os.path.normcase(os.path.abspath(main)) != expected:
            raise StorageError("Tool management transaction belongs to a different database")

    def prepare_artifact(self, reference: ArtifactRef) -> VerifiedCatalogArtifact:
        """Verify already published bytes without assigning a fabricated Run."""
        encoded = canonical_bytes(reference)
        read_artifact(self._reader, cast(ArtifactRef, loads(encoded)), 1048576)
        return VerifiedCatalogArtifact(encoded, self._issuer)

    def prepare_publication(
        self, publication: CatalogArtifactPublication, *,
        verify: Callable[[CatalogArtifactPublication], bytes],
    ) -> VerifiedCatalogArtifact:
        """Trusted management bridge: verify a store-issued precommit publication."""
        record = publication.record
        if record.owner_id != self._owner_id:
            raise StorageError("Catalog publication belongs to another owner")
        reference: ArtifactRef = {
            "artifact_id": record.reference.artifact_id, "sha256": record.reference.sha256,
            "size_bytes": record.reference.size_bytes, "classification": record.reference.classification,
        }
        content = verify(publication)
        encoded = canonical_bytes(reference)
        read_artifact(lambda expected, maximum: content, reference, 1048576)
        return VerifiedCatalogArtifact(encoded, self._issuer)

    def register_artifact(
        self, transaction: SqliteUnitOfWork, artifact: VerifiedCatalogArtifact, *, created_at: str,
    ) -> ArtifactRef:
        with transaction._operation():
            self._require_transaction(transaction)
            if not isinstance(artifact, VerifiedCatalogArtifact) or artifact._issuer is not self._issuer:
                raise StorageError("Catalog artifact must be verified by this owner")
            _timestamp(created_at)
            reference = cast(ArtifactRef, loads(artifact.reference))
            validate("tools.schema.json", reference, "ArtifactRef")
            if transaction.execute("SELECT 1 FROM artifacts WHERE id=?", (reference["artifact_id"],)).fetchone() is not None:
                raise StorageError("Catalog artifact identity is already registered as Run evidence")
            row = catalog_artifact(transaction, reference["artifact_id"])
            if row is not None:
                if row["owner_id"] != self._owner_id or _reference(row) != reference:
                    raise StorageError("Catalog artifact identity conflicts with its registration")
                return reference
            transaction.execute(
                "INSERT INTO catalog_artifacts VALUES (?, ?, ?, ?, ?, ?)",
                (reference["artifact_id"], self._owner_id, reference["sha256"], reference["size_bytes"],
                 reference["classification"], created_at),
            )
            return reference

    def _require_committed_artifact(self, reference: ArtifactRef) -> None:
        validate("tools.schema.json", reference, "ArtifactRef")
        row = self._database.read_one("SELECT * FROM catalog_artifacts WHERE id=?", (reference["artifact_id"],))
        if row is None or row["owner_id"] != self._owner_id or _reference(row) != reference:
            raise StorageError("Catalog artifact is not committed for this owner and reference")

    def _require_transaction_artifact(self, transaction: SqliteUnitOfWork, reference: ArtifactRef) -> None:
        self._require_committed_artifact(reference)
        row = catalog_artifact(transaction, reference["artifact_id"])
        if row is None or row["owner_id"] != self._owner_id or _reference(row) != reference:
            raise StorageError("Catalog artifact changed within the management transaction")

    def read_artifact(self, reference: ArtifactRef, maximum: int) -> bytes:
        """Owner-bound reader for C; bytes never read from inside stage methods."""
        reference = cast(ArtifactRef, loads(canonical_bytes(reference)))
        if type(maximum) is not int or maximum < 0:
            raise ValueError("Artifact read limit must be a nonnegative integer")
        self._require_committed_artifact(reference)
        return read_artifact(self._reader, reference, min(maximum, 1048576))

    def prepare_registration(self, tool: ToolRef) -> VerifiedToolDefinition:
        registry = ToolRegistry(self.read_artifact, self.availability, schemas=self._schemas)
        canonical = registry.register(tool)
        definition = registry.definition(canonical)
        references = _definition_references(canonical, definition)
        for reference in references:
            self.read_artifact(reference, 1048576)
        return VerifiedToolDefinition(
            canonical_bytes(canonical), canonical_bytes(definition),
            tuple(canonical_bytes(reference) for reference in references), self._issuer,
        )

    def register(
        self, transaction: SqliteUnitOfWork, verified: VerifiedToolDefinition, *,
        evidence_ref: ArtifactRef, created_at: str,
    ) -> ToolRef:
        with transaction._operation():
            self._require_transaction(transaction)
            if not isinstance(verified, VerifiedToolDefinition) or verified._issuer is not self._issuer:
                raise StorageError("Tool definition must pass this owner's registry validation")
            _timestamp(created_at)
            tool = cast(ToolRef, loads(verified.tool))
            evidence_ref = cast(ArtifactRef, loads(canonical_bytes(evidence_ref)))
            self._require_transaction_artifact(transaction, evidence_ref)
            for encoded in verified.references:
                self._require_transaction_artifact(transaction, cast(ArtifactRef, loads(encoded)))
            row = transaction.execute(
                "SELECT * FROM tool_definitions WHERE tool_id=? AND version=?", (tool["tool_id"], tool["version"]),
            ).fetchone()
            if row is not None:
                if row["owner_id"] != self._owner_id or row["definition_digest"] != tool["definition_digest"]:
                    raise StorageError("Tool version is already bound to a different definition")
                return cast(ToolRef, loads(row["tool_ref"]))
            transaction.execute(
                "INSERT INTO tool_definitions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (tool["tool_id"], tool["version"], self._owner_id, tool["definition_digest"],
                 tool["definition_ref"]["artifact_id"], verified.tool.decode("utf-8"),
                 verified.definition.decode("utf-8"), created_at),
            )
            for encoded in verified.references:
                reference = cast(ArtifactRef, loads(encoded))
                transaction.execute("INSERT INTO tool_definition_artifacts VALUES (?, ?, ?, ?)",
                                    (tool["tool_id"], tool["version"], self._owner_id, reference["artifact_id"]))
            evidence_json = canonical_bytes(evidence_ref).decode("utf-8")
            transaction.execute(
                "INSERT INTO tool_availability VALUES (?, ?, ?, 'disabled', 1, ?, ?, ?)",
                (tool["tool_id"], tool["version"], self._owner_id, evidence_ref["artifact_id"], evidence_json, created_at),
            )
            self._audit(transaction, tool, "disabled", 1, evidence_ref, created_at)
            return tool

    def definition(self, tool: ToolRef) -> ToolDefinition:
        validate_harness("ToolRef", tool)
        row = self._database.read_one("SELECT * FROM tool_definitions WHERE tool_id=? AND version=?",
                                      (tool["tool_id"], tool["version"]))
        self._require_exact(row, tool)
        assert row is not None
        return cast(ToolDefinition, loads(row["definition"]))

    def _require_exact(self, row: sqlite3.Row | None, tool: ToolRef) -> None:
        if row is None or row["owner_id"] != self._owner_id or loads(row["tool_ref"]) != tool:
            raise StorageError("Unknown exact tool definition for this catalog owner")

    def availability(self, tool: ToolRef) -> ToolAvailability:
        validate_harness("ToolRef", tool)
        row = self._database.read_one(
            """SELECT d.tool_ref, a.* FROM tool_definitions AS d
               JOIN tool_availability AS a USING (tool_id, version, owner_id)
               WHERE d.tool_id=? AND d.version=?""", (tool["tool_id"], tool["version"]),
        )
        self._require_exact(row, tool)
        assert row is not None
        result: ToolAvailability = {
            "tool": cast(ToolRef, loads(row["tool_ref"])), "status": cast(AvailabilityStatus, row["status"]),
            "revision": row["revision"], "evidence_ref": cast(ArtifactRef, loads(row["evidence_ref"])),
        }
        validate_harness("ToolAvailability", result)
        return result

    def set_availability(
        self, transaction: SqliteUnitOfWork, tool: ToolRef, *, expected_revision: int,
        status: AvailabilityStatus, evidence_ref: ArtifactRef, occurred_at: str,
    ) -> ToolAvailability:
        with transaction._operation():
            self._require_transaction(transaction)
            tool = cast(ToolRef, loads(canonical_bytes(tool)))
            evidence_ref = cast(ArtifactRef, loads(canonical_bytes(evidence_ref)))
            validate_harness("ToolRef", tool)
            _timestamp(occurred_at)
            if type(expected_revision) is not int or not 1 <= expected_revision < 9007199254740991:
                raise StorageError("Invalid tool availability revision")
            candidate: ToolAvailability = {
                "tool": cast(ToolRef, loads(canonical_bytes(tool))), "status": status,
                "revision": expected_revision + 1,
                "evidence_ref": cast(ArtifactRef, loads(canonical_bytes(evidence_ref))),
            }
            validate_harness("ToolAvailability", candidate)
            self._require_transaction_artifact(transaction, evidence_ref)
            row = transaction.execute(
                """SELECT d.tool_ref, a.* FROM tool_definitions AS d
                   JOIN tool_availability AS a USING (tool_id, version, owner_id)
                   WHERE d.tool_id=? AND d.version=?""", (tool["tool_id"], tool["version"]),
            ).fetchone()
            self._require_exact(row, tool)
            assert row is not None
            if row["revision"] != expected_revision or row["status"] == "revoked":
                raise StorageError("Tool availability CAS failed or tool is revoked")
            changed = transaction.execute(
                """UPDATE tool_availability SET status=?, revision=?, evidence_artifact_id=?, evidence_ref=?, updated_at=?
                   WHERE tool_id=? AND version=? AND owner_id=? AND revision=? AND status<>'revoked'""",
                (status, candidate["revision"], evidence_ref["artifact_id"], canonical_bytes(evidence_ref).decode("utf-8"),
                 occurred_at, tool["tool_id"], tool["version"], self._owner_id, expected_revision),
            )
            if changed.rowcount != 1:
                raise StorageError("Tool availability CAS failed")
            self._audit(transaction, tool, status, candidate["revision"], evidence_ref, occurred_at)
            return candidate

    def _audit(
        self, transaction: SqliteUnitOfWork, tool: ToolRef, status: AvailabilityStatus,
        revision: int, evidence_ref: ArtifactRef, occurred_at: str,
    ) -> None:
        transaction.execute(
            "INSERT INTO tool_availability_audit VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (tool["tool_id"], tool["version"], self._owner_id, revision, status, evidence_ref["artifact_id"],
             canonical_bytes(evidence_ref).decode("utf-8"), occurred_at),
        )
