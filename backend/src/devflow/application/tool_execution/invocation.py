"""Build and validate the immutable native invocation envelope."""

from __future__ import annotations

from typing import Any

from devflow.application.common.artifacts import ArtifactRecord
from devflow.tools.types import ReservedInvocation, ArtifactRef as WireRef
from devflow.tools.validation import digest, validate_harness


def build_reserved_invocation(
    request: dict[str, Any],
    config: dict[str, Any],
    definition: dict[str, Any],
    arguments: ArtifactRecord,
    workspace: ArtifactRecord,
    reservation: ArtifactRecord,
    deadline_at: str,
) -> ReservedInvocation:
    """Bind call identity, evidence references and execution policy exactly once."""
    invocation: ReservedInvocation = {
        "run_id": request["identity"]["run_id"],
        "workspace_id": config["workspace_id"],
        "execution_epoch": request["identity"]["execution_epoch"],
        "call_id": request["call_id"],
        "tool": request["tool"],
        "arguments_ref": _wire(arguments),
        "arguments_hash": arguments.reference.sha256,
        "execution_policy_digest": config["execution_policy_digest"],
        "execution_workspace_ref": _wire(workspace),
        "reservation_ref": _wire(reservation),
        "deadline_at": deadline_at,
        "limits": definition["limits"],
    }
    validate_harness("ReservedInvocation", invocation)
    return invocation


def reservation_document(request: dict[str, Any], reservation_id: str) -> dict[str, Any]:
    """Create the restricted reservation evidence payload."""
    return {
        "reservation_id": reservation_id,
        "call_id": request["call_id"],
        "request_hash": digest(request),
        "identity": request["identity"],
    }


def _wire(record: ArtifactRecord) -> WireRef:
    reference = record.reference
    return {
        "artifact_id": reference.artifact_id,
        "sha256": reference.sha256,
        "size_bytes": reference.size_bytes,
        "classification": reference.classification,
    }
