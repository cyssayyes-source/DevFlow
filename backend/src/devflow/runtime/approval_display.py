"""Trusted, complete approval projections of registered immutable arguments."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import hmac
import secrets
from typing import Any

from contracts.validation import loads, validate
from devflow.application.approvals.display import (
    MAX_ARGUMENT_BYTES, ApprovalRedactionPolicy as ApprovalRedactionPolicy,
    RedactionReason as RedactionReason, render_arguments,
)
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import approvals
from devflow.application.common.artifacts import (
    ArtifactAccessDenied, ArtifactIntegrityError, ArtifactLimitExceeded,
    ArtifactRecord, ArtifactRef, ArtifactRegistryStore, ArtifactWriter, InternalArtifactReader,
)
from devflow.tools.validation import canonical_bytes


@dataclass(frozen=True, slots=True)
class PreparedApprovalDisplay:
    run_id: str
    arguments_ref: ArtifactRef
    redaction_policy_version: str
    _display: bytes = field(repr=False)
    projection: ArtifactRecord | None
    _issuer: object = field(repr=False, compare=False)
    _proof: bytes = field(repr=False)

    @property
    def arguments_display(self) -> dict[str, Any]:
        value = loads(self._display)
        if not isinstance(value, dict):
            raise ArtifactIntegrityError("Invalid approval display")
        return value


class ApprovalDisplayService:
    """Constructed with trusted secret policy; never accepts policy from a model."""

    def __init__(self, database: SqliteDatabase, reader: InternalArtifactReader, writer: ArtifactWriter,
                 *, policy: ApprovalRedactionPolicy) -> None:
        if not isinstance(policy, ApprovalRedactionPolicy):
            raise TypeError("Trusted approval redaction policy is required")
        self.database, self.reader, self.writer, self.policy = database, reader, writer, policy
        registry = getattr(reader, "registry", None)
        if not isinstance(registry, ArtifactRegistryStore):
            raise ValueError("Approval display requires the original artifact registry capability")
        self.registry = registry
        self._issuer, self._key = object(), secrets.token_bytes(32)

    def _proof(self, run_id: str, arguments_ref: ArtifactRef, display: bytes,
               projection: ArtifactRecord | None) -> bytes:
        facts = {"run_id": run_id, "arguments_ref": asdict(arguments_ref), "display_sha256": hashlib.sha256(display).hexdigest(),
                 "policy": self.policy.version, "projection": None if projection is None else asdict(projection)}
        return hmac.digest(self._key, canonical_bytes(facts), "sha256")

    def prepare(self, run_id: str, arguments_ref: ArtifactRef) -> PreparedApprovalDisplay:
        validate("common.schema.json", run_id, "Id", version=2)
        if arguments_ref.classification != "restricted_raw":
            raise ArtifactAccessDenied("Approval source must be restricted arguments")
        if arguments_ref.size_bytes > MAX_ARGUMENT_BYTES:
            raise ArtifactLimitExceeded("Approval arguments exceed the byte limit")
        record = self.registry.get_artifact(arguments_ref.artifact_id)
        if record is None or record.run_id != run_id or record.reference != arguments_ref:
            raise ArtifactAccessDenied("No matching approval source is registered")
        with self.database.snapshot() as connection:
            row = approvals.source_artifact(connection, run_id, arguments_ref.artifact_id)
        if row is None or row["kind"] != "tool_arguments":
            raise ArtifactAccessDenied("Approval source must be registered tool arguments")
        content = self.reader.read_internal(arguments_ref, run_id=run_id)
        display_bytes, projection = render_arguments(
            run_id, arguments_ref, content, policy=self.policy, writer=self.writer,
        )
        return PreparedApprovalDisplay(run_id, arguments_ref, self.policy.version, display_bytes, projection,
            self._issuer, self._proof(run_id, arguments_ref, display_bytes, projection))

    def register(self, tx: SqliteUnitOfWork, prepared: PreparedApprovalDisplay, *, created_at: str) -> dict[str, Any]:
        with tx._operation():
            if (prepared._issuer is not self._issuer or prepared.redaction_policy_version != self.policy.version
                    or not hmac.compare_digest(prepared._proof,
                        self._proof(prepared.run_id, prepared.arguments_ref, prepared._display, prepared.projection))):
                raise ArtifactIntegrityError("Approval publication proof is invalid")
            reference = prepared.arguments_ref
            source = approvals.source_artifact(tx, prepared.run_id, reference.artifact_id)
            if source is None or tuple(source) != (reference.sha256, reference.size_bytes, "restricted_raw", "tool_arguments"):
                raise ArtifactAccessDenied("Approval source registration is unavailable")
            if prepared.projection is not None:
                self.registry.register(tx, prepared.projection, kind="approval_arguments_display", created_at=created_at)
            return prepared.arguments_display
