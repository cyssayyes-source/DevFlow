"""Render trusted tool arguments into a complete, redacted approval review."""

from dataclasses import asdict, dataclass, field
import hashlib
import re
from typing import Any, Literal

from contracts.approval_display_v1 import MAX_NODES, approval_display_to_json
from contracts.validation import ContractError, loads, validate
from devflow.application.common.artifacts import (
    ArtifactIntegrityError,
    ArtifactLimitExceeded,
    ArtifactRecord,
    ArtifactRef,
    ArtifactWriter,
)
from devflow.tools.validation import canonical_bytes


RedactionReason = Literal["credential", "project_secret", "sensitive_content"]
_REASONS = frozenset({"credential", "project_secret", "sensitive_content"})
_SENSITIVE_NAMES = frozenset(
    {
        "apikey",
        "accesstoken",
        "refreshtoken",
        "token",
        "password",
        "passwd",
        "secret",
        "clientsecret",
        "privatekey",
        "credential",
        "credentials",
        "authorization",
        "cookie",
        "setcookie",
    }
)
_POINTER = re.compile(r"(?:/(?:[^~/]|~[01])*)*\Z")
MAX_ARGUMENT_BYTES = 1048576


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
        if (
            type(self.known_secrets) is not tuple
            or len(self.known_secrets) > 4096
            or any(type(value) is not str or not 1 <= len(value) <= 65536 for value in self.known_secrets)
        ):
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
            if (
                type(path) is not str
                or len(path) > 8192
                or not _POINTER.fullmatch(path)
                or path in paths
                or reason not in _REASONS
            ):
                raise ValueError("Invalid or repeated classified pointer")
            paths.add(path)


def render_arguments(
    run_id: str,
    arguments_ref: ArtifactRef,
    content: bytes,
    *,
    policy: ApprovalRedactionPolicy,
    writer: ArtifactWriter,
) -> tuple[bytes, ArtifactRecord | None]:
    """Publish a projection only when inline review would lose structure or exceed limits."""

    def contains_secret(value: str) -> bool:
        return any(secret in value for secret in policy.known_secrets)

    if (
        type(content) is not bytes
        or len(content) != arguments_ref.size_bytes
        or hashlib.sha256(content).hexdigest() != arguments_ref.sha256
    ):
        raise ArtifactIntegrityError("Approval source differs from registered arguments")
    arguments = loads(content)
    if type(arguments) is not dict or canonical_bytes(arguments) != content:
        raise ArtifactIntegrityError("Approval source must be canonical JSON arguments")
    fields: list[dict[str, Any]] = []
    containers: list[dict[str, Any]] = []
    classified = dict(policy.classified_pointers)

    def visit(value: Any, path: str, reason: str | None = None) -> None:
        if len(fields) + len(containers) >= MAX_NODES or len(path) > 8192:
            raise ArtifactLimitExceeded("Approval structure exceeds its display limit")
        reason = classified.get(path, reason)
        if reason is None and type(value) is str and contains_secret(value):
            reason = "credential"
        if reason is None and type(value) is dict and any(contains_secret(key) for key in value):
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
            kind = (
                "null"
                if value is None
                else "boolean"
                if type(value) is bool
                else "text"
                if type(value) is str
                else "number"
            )
            review = {"type": kind} if value is None else {"type": kind, "value": value}
            fields.append({"path": path, "value": review})

    visit(arguments, "")
    envelope = {
        "format": "devflow.approval-display.v1",
        "arguments_hash": arguments_ref.sha256,
        "redaction_policy_version": policy.version,
        "complete": True,
        "containers": containers,
        "fields": fields,
    }
    encoded = approval_display_to_json(envelope)
    display: dict[str, Any] = {"mode": "inline", "fields": fields}
    projection = None
    try:
        validate("api.schema.json", display, "ArgumentReview", version=2)
        if any(container["size"] == 0 for container in containers):
            raise ContractError("Empty containers require structured display")
    except ContractError:
        projection = writer.publish_projection(
            run_id,
            encoded,
            projection_rule_version=policy.projection_rule_version,
            source_artifact_id=arguments_ref.artifact_id,
        )
        if (
            projection.run_id != run_id
            or projection.source_artifact_id != arguments_ref.artifact_id
            or projection.projection_rule_version != policy.projection_rule_version
            or projection.reference.classification != "redacted_projection"
            or projection.reference.size_bytes != len(encoded)
            or projection.reference.sha256 != hashlib.sha256(encoded).hexdigest()
        ):
            raise ArtifactIntegrityError("Approval projection publication does not match content")
        display = {"mode": "reference", "content_ref": asdict(projection.reference)}
    return canonical_bytes(display), projection
