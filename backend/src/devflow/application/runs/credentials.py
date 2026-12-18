"""Run-scoped credential receipt and profile binding policy."""

from collections.abc import Callable
from datetime import datetime
from typing import Any, Protocol
from uuid import uuid4

from contracts.validation import loads
from devflow.application.common.credentials import ProviderBinding
from devflow.application.common.ports import BusinessUnitOfWork
from devflow.application.common.time import utc_timestamp
from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.common.serialization import request_digest
from devflow.application.runs.ports import RunRow
from devflow.application.runs.snapshots import encode_snapshot, snapshot_hash


PROFILE_FIELDS = (
    "provider_binding", "model_binding", "tool_catalog", "max_output_tokens",
    "timeout_seconds", "streaming", "capacity", "estimate_policy",
)
TERMINAL_RUN_STATUSES = frozenset({"succeeded", "failed", "cancelled"})


def require_credential_store_open(closed: bool) -> None:
    if closed:
        raise AdmissionDenied("RUN_CREDENTIAL_STORE_CLOSED")


def require_credential_capacity(entry_count: int, maximum: int) -> None:
    if entry_count >= maximum:
        raise AdmissionDenied("RUN_CREDENTIAL_CAPACITY")


def require_consumed_intent(status: str) -> None:
    if status != "consumed":
        raise AdmissionDenied("RUN_NATIVE_CONFIRMATION_REQUIRED")


def require_unstarted_queued_run(run: RunRow | None) -> None:
    if run is None or run["status"] != "queued" or run["execution_epoch"] != 0:
        raise AdmissionDenied("RUN_CREDENTIAL_ALREADY_STARTED")


def require_not_already_installed(installed: bool) -> None:
    if installed:
        raise AdmissionDenied("RUN_CREDENTIAL_ALREADY_INSTALLED")


def require_executable_run(run: RunRow | None) -> None:
    if (run is None or run["status"] in TERMINAL_RUN_STATUSES
            or run["cancel_requested_at"] is not None):
        raise AdmissionDenied("RUN_CREDENTIAL_NOT_EXECUTABLE")


def credential_state(*, has_entry: bool, closed: bool, durable_install_exists: bool) -> str:
    if has_entry:
        return "blocked" if closed else "installed"
    return "unavailable" if durable_install_exists else "absent"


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


class InstallationStore[Tx](Protocol):
    def credential_state(self, tx: Tx, run_id: str) -> RunRow | None: ...
    def has_receipt(self, tx: Tx, scope: str, key: str) -> bool: ...


def stage_installation[Tx: BusinessUnitOfWork](
    tx: Tx, store: InstallationStore[Tx], *, intent_id: str, digest: str,
    confirmation_scope: str, confirmation_id: str, run_id: str, profile: dict[str, Any],
    instance_id: str, worker_id: str, store_token: str,
    require_native: Callable[[Tx, str], None], require_current: Callable[[ProviderBinding], None],
    clock: Callable[[], datetime],
) -> tuple[bytes, bytes]:
    """Stage a secretless receipt after the original intent confirmation in the same transaction."""
    require_native(tx, run_id)
    require_unstarted_queued_run(store.credential_state(tx, run_id))
    scope = "run_credential:" + run_id
    require_not_already_installed(store.has_receipt(tx, scope, "install"))
    try:
        require_current(ProviderBinding(**profile["provider_binding"]))
    except (ValueError, TypeError, KeyError) as error:
        raise StorageError("RUN_CREDENTIAL_CONFIGURATION_CORRUPT") from error
    request = {
        "intent_id": intent_id, "digest": digest, "confirmation_scope": confirmation_scope,
        "confirmation_id": confirmation_id, "run_id": run_id, "profile_hash": snapshot_hash(encode_snapshot(profile)),
    }
    response = {
        "version": "devflow.run-credential.v1", "run_id": run_id,
        "instance_id": instance_id, "worker_id": worker_id, "store_token": store_token,
        "slot_id": "credential_" + uuid4().hex,
    }
    tx.store_receipt(scope, "install", request, 201, response, utc_timestamp(clock()))
    return encode_snapshot(request).encode(), encode_snapshot(response).encode()
