"""Cancellation command validation and versioned receipt policy."""

from typing import Any

from contracts.validation import validate
from devflow.application.common.errors import AdmissionDenied


TERMINAL = frozenset({"succeeded", "failed", "cancelled"})


def validate_cancel(expected_run_version: int, idempotency_key: str) -> None:
    validate("api.schema.json", {"expected_run_version": expected_run_version}, "VersionRequest", version=2)
    if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 128:
        raise ValueError("A bounded idempotency key is required")


def cancellation_receipt(
    identity: dict[str, Any], command_id: str, status: str, version: int, expected_version: int,
) -> tuple[int, dict[str, Any]]:
    if version != expected_version:
        raise AdmissionDenied("RUN_VERSION_CONFLICT")
    terminal = status in TERMINAL
    return (200 if terminal else 202), {
        "identity": identity, "command_id": command_id, "run_id": identity["run_id"],
        "status": status if terminal else "cancelling", "run_version": version if terminal else version + 1,
    }
