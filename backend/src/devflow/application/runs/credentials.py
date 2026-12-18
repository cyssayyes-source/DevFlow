"""Run-scoped credential receipt and profile binding policy."""

from typing import Any

from contracts.validation import loads
from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.common.serialization import request_digest
from devflow.application.runs.ports import RunRow
from devflow.application.runs.snapshots import encode_snapshot, snapshot_hash


PROFILE_FIELDS = (
    "provider_binding", "model_binding", "tool_catalog", "max_output_tokens",
    "timeout_seconds", "streaming", "capacity", "estimate_policy",
)


def verify_credential_receipt(
    receipt: RunRow | None,
    run_id: str,
    request_bytes: bytes,
    response_bytes: bytes,
) -> None:
    """Bind the in-memory secret slot to its one durable, secretless receipt."""
    if (receipt is None or receipt["response_status"] != 201
            or receipt["request_hash"] != request_digest(loads(request_bytes))
            or receipt["response_body"].encode() != response_bytes):
        raise StorageError("RUN_CREDENTIAL_RECEIPT_CORRUPT")
    request = loads(request_bytes)
    response = loads(response_bytes)
    if (not isinstance(request, dict) or not isinstance(response, dict)
            or request.get("run_id") != run_id or response.get("run_id") != run_id
            or response.get("version") != "devflow.run-credential.v1"):
        raise StorageError("RUN_CREDENTIAL_RECEIPT_CORRUPT")


def validate_credential_scope(
    profile: dict[str, Any],
    expected_profile: dict[str, Any],
    request: dict[str, Any],
    configuration: dict[str, Any],
    credential_reference: str,
) -> None:
    """Ensure a secret lookup is limited to the exact confirmed Run profile."""
    if (any(encode_snapshot(profile.get(key)) != encode_snapshot(expected_profile.get(key))
            for key in PROFILE_FIELDS)
            or credential_reference != profile.get("provider_binding", {}).get("credential_ref")):
        raise AdmissionDenied("RUN_CREDENTIAL_SCOPE_MISMATCH")
    if (request.get("profile_hash") != snapshot_hash(encode_snapshot(profile))
            or request.get("intent_id") != configuration.get("creation_intent_id")
            or request.get("digest") != configuration.get("creation_intent_hash")):
        raise StorageError("RUN_CREDENTIAL_BINDING_CORRUPT")
