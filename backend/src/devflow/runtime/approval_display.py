"""Trusted, complete approval projections of registered immutable arguments."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import hmac
import re
import secrets
from typing import Any, Literal

from contracts.approval_display_v1 import MAX_NODES, approval_display_to_json
from contracts.validation import ContractError, loads, validate
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import approvals
from devflow.application.common.artifacts import (
    ArtifactAccessDenied, ArtifactIntegrityError, ArtifactLimitExceeded,
    ArtifactRecord, ArtifactRef, ArtifactRegistryStore, ArtifactWriter, InternalArtifactReader,
)
from devflow.tools.validation import canonical_bytes


RedactionReason = Literal["credential", "project_secret", "sensitive_content"]
_REASONS = frozenset({"credential", "project_secret", "sensitive_content"})
_SENSITIVE_NAMES = frozenset({"apikey", "accesstoken", "refreshtoken", "token", "password", "passwd",
    "secret", "clientsecret", "privatekey", "credential", "credentials", "authorization", "cookie", "setcookie"})
_POINTER = re.compile(r"(?:/(?:[^~/]|~[01])*)*\Z")
_MAX_ARGUMENT_BYTES = 1048576


@dataclass(frozen=True, slots=True)
class ApprovalRedactionPolicy:
    version: str
    projection_rule_version: int
    known_secrets: tuple[str, ...] = field(default=(), repr=False)
    classified_pointers: tuple[tuple[str, RedactionReason], ...] = ()

    def __post_init__(self) -> None:
        validate("common.schema.json", self.version, "Id", version=2)
        if type(self.projection_rule_version) is not int or not 1 <= self.projection_rule_version <= 9007199254740991:
            raise ValueError("Projection rule version must be a positive integer")
        if (type(self.known_secrets) is not tuple or len(self.known_secrets) > 4096
                or any(type(value) is not str or not 1 <= len(value) <= 65536 for value in self.known_secrets)):
            raise ValueError("Known secrets must be a bounded immutable string collection")
        if sum(len(value) for value in self.known_secrets) > 1048576:
            raise ValueError("Known secret material exceeds its size limit")
        if type(self.classified_pointers) is not tuple or len(self.classified_pointers) > 4096:
            raise ValueError("Classified pointers must be a bounded immutable collection")
        paths = set()
        for item in self.classified_pointers:
            if type(item) is not tuple or len(item) != 2:
                raise ValueError("Invalid classified pointer")
            path, reason = item
            if (type(path) is not str or len(path) > 8192 or not _POINTER.fullmatch(path)
                    or path in paths or reason not in _REASONS):
                raise ValueError("Invalid or repeated classified pointer")
            paths.add(path)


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

    def _secret(self, value: str) -> bool:
        return any(secret in value for secret in self.policy.known_secrets)

    def prepare(self, run_id: str, arguments_ref: ArtifactRef) -> PreparedApprovalDisplay:
        validate("common.schema.json", run_id, "Id", version=2)
        if arguments_ref.classification != "restricted_raw":
            raise ArtifactAccessDenied("Approval source must be restricted arguments")
        if arguments_ref.size_bytes > _MAX_ARGUMENT_BYTES:
            raise ArtifactLimitExceeded("Approval arguments exceed the byte limit")
        record = self.registry.get_artifact(arguments_ref.artifact_id)
        if record is None or record.run_id != run_id or record.reference != arguments_ref:
            raise ArtifactAccessDenied("No matching approval source is registered")
        with self.database.snapshot() as connection:
            row = approvals.source_artifact(connection, run_id, arguments_ref.artifact_id)
        if row is None or row["kind"] != "tool_arguments":
            raise ArtifactAccessDenied("Approval source must be registered tool arguments")
        content = self.reader.read_internal(arguments_ref, run_id=run_id)
        if (type(content) is not bytes or len(content) != arguments_ref.size_bytes
                or hashlib.sha256(content).hexdigest() != arguments_ref.sha256):
            raise ArtifactIntegrityError("Approval source differs from registered arguments")
        arguments = loads(content)
        if type(arguments) is not dict or canonical_bytes(arguments) != content:
            raise ArtifactIntegrityError("Approval source must be canonical JSON arguments")
        fields: list[dict[str, Any]] = []
        containers: list[dict[str, Any]] = []
        classified = dict(self.policy.classified_pointers)

        def visit(value: Any, path: str, reason: str | None = None) -> None:
            if len(fields) + len(containers) >= MAX_NODES or len(path) > 8192:
                raise ArtifactLimitExceeded("Approval structure exceeds its display limit")
            reason = classified.get(path, reason)
            if reason is None and type(value) is str and self._secret(value):
                reason = "credential"
            if reason is None and type(value) is dict and any(self._secret(key) for key in value):
                reason = "credential"
            if reason is not None:
                fields.append({"path": path, "value": {"type": "redacted", "reason": reason}})
            elif type(value) in (dict, list):
                containers.append({"path": path, "type": "object" if type(value) is dict else "array", "size": len(value)})
                entries = sorted(value.items()) if type(value) is dict else enumerate(value)
                for key, child in entries:
                    name = str(key)
                    child_path = path + "/" + name.replace("~", "~0").replace("/", "~1")
                    sensitive = type(value) is dict and re.sub(r"[^a-z0-9]", "", name.lower()) in _SENSITIVE_NAMES
                    visit(child, child_path, "credential" if sensitive else None)
            else:
                kind = "null" if value is None else "boolean" if type(value) is bool else "text" if type(value) is str else "number"
                review = {"type": kind} if value is None else {"type": kind, "value": value}
                fields.append({"path": path, "value": review})

        visit(arguments, "")
        envelope = {"format": "devflow.approval-display.v1", "arguments_hash": arguments_ref.sha256,
                    "redaction_policy_version": self.policy.version, "complete": True,
                    "containers": containers, "fields": fields}
        encoded = approval_display_to_json(envelope)
        display: dict[str, Any] = {"mode": "inline", "fields": fields}
        projection = None
        try:
            validate("api.schema.json", display, "ArgumentReview", version=2)
            if any(container["size"] == 0 for container in containers):
                raise ContractError("Empty containers require structured display")
        except ContractError:
            projection = self.writer.publish_projection(run_id, encoded,
                projection_rule_version=self.policy.projection_rule_version, source_artifact_id=arguments_ref.artifact_id)
            if (projection.run_id != run_id or projection.source_artifact_id != arguments_ref.artifact_id
                    or projection.projection_rule_version != self.policy.projection_rule_version
                    or projection.reference.classification != "redacted_projection"
                    or projection.reference.size_bytes != len(encoded)
                    or projection.reference.sha256 != hashlib.sha256(encoded).hexdigest()):
                raise ArtifactIntegrityError("Approval projection publication does not match content")
            display = {"mode": "reference", "content_ref": asdict(projection.reference)}
        display_bytes = canonical_bytes(display)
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
