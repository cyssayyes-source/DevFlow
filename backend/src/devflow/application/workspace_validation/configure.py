"""Stage a versioned workspace validation policy and its idempotent receipt."""

from collections.abc import Callable
from datetime import datetime
from hashlib import sha256

from contracts.validation import loads, validate
from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.common.time import utc_timestamp
from devflow.application.workspace_validation.ports import PolicyDocument, PolicyLedger


def validate_configuration(workspace_id: str, expected_version: int | None, idempotency_key: str) -> None:
    validate("common.schema.json", workspace_id, "Id", version=2)
    validate("common.schema.json", idempotency_key, "Id", version=2)
    if expected_version is not None and (
        type(expected_version) is not int or not 1 <= expected_version < 9_007_199_254_740_991
    ):
        raise ValueError("An exact previous policy version is required")


def stage_configuration(
    ledger: PolicyLedger,
    workspace_id: str,
    content: bytes,
    *,
    expected_version: int | None,
    idempotency_key: str,
    clock: Callable[[], datetime],
) -> tuple[PolicyDocument, bool]:
    """Return the original document and whether the caller must commit a new version."""
    scope = "workspace_validation:" + workspace_id
    request = {"workspace_id": workspace_id, "expected_version": expected_version, "policy": loads(content)}
    prior = ledger.tx.find_receipt(scope, idempotency_key, request)
    if prior is not None:
        body = prior.response_body
        if not isinstance(body, dict) or type(body.get("version")) is not int:
            raise StorageError("VALIDATION_POLICY_RECEIPT_MISMATCH")
        original = ledger.original(workspace_id, body["version"])
        if original is None or body != {
            "workspace_id": original.workspace_id, "version": original.version, "sha256": original.sha256
        }:
            raise StorageError("VALIDATION_POLICY_RECEIPT_MISMATCH")
        return original, False

    if not ledger.workspace_exists(workspace_id):
        raise AdmissionDenied("WORKSPACE_NOT_AVAILABLE")
    if ledger.current_version(workspace_id) != expected_version:
        raise AdmissionDenied("VALIDATION_POLICY_VERSION_CONFLICT")
    version = (expected_version or 0) + 1
    now = utc_timestamp(clock())
    policy = PolicyDocument(workspace_id, version, content.decode(), sha256(content).hexdigest(), now)
    ledger.insert(policy)
    response = {"workspace_id": workspace_id, "version": version, "sha256": policy.sha256}
    ledger.tx.store_receipt(scope, idempotency_key, request, 200, response, now)
    return policy, True
