"""Application use case for native Run creation authorization fences."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from contracts.validation import loads
from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.runs.intent_documents import creation_document
from devflow.application.runs.intent_receipts import verify_creation_receipt
from devflow.application.runs.ports import RunRow
from devflow.application.runs.snapshots import snapshot_hash


@dataclass(frozen=True, slots=True)
class AuthorizationOwner:
    worker_id: str
    instance_id: str
    identity: dict[str, Any]
    storage_binding: dict[str, Any]


class RunAuthorizationReader(Protocol):
    def authorization(self, run_id: str) -> RunRow | None: ...
    def intent_for_run(self, run_id: str) -> RunRow | None: ...
    def receipt_facts(
        self, intent: RunRow,
    ) -> tuple[RunRow | None, RunRow | None, RunRow | None]: ...
    def is_revoked(self, run_id: str) -> bool: ...


def require_run_authorization(
    reader: RunAuthorizationReader,
    run_id: str,
    *,
    owner: AuthorizationOwner | None,
    require_native: bool = False,
    allow_revoked: bool = False,
    require_current_owner: Callable[[], None] | None = None,
) -> None:
    """Validate durable authorization facts without depending on SQLite or runtime owners."""
    row = reader.authorization(run_id)
    if row is None:
        raise AdmissionDenied("RUN_CONFIGURATION_UNAVAILABLE")
    try:
        if snapshot_hash(row["config_snapshot"]) != row["config_hash"]:
            raise ValueError("Run configuration hash differs")
        config = loads(row["config_snapshot"])
        if not isinstance(config, dict):
            raise ValueError("Run configuration is not an object")
    except (ValueError, TypeError) as error:
        raise StorageError("RUN_AUTHORIZATION_CONFIGURATION_CORRUPT") from error

    intent = reader.intent_for_run(run_id)
    markers = {"creation_intent_id", "creation_intent_hash"} & config.keys()
    if intent is None and not markers:
        if require_native:
            raise AdmissionDenied("RUN_NATIVE_CONFIRMATION_REQUIRED")
        return
    if (intent is None or len(markers) != 2 or intent["status"] != "consumed"
            or intent["id"] != config["creation_intent_id"]
            or intent["document_hash"] != config["creation_intent_hash"]
            or intent["session_id"] != row["session_id"]):
        raise StorageError("RUN_AUTHORIZATION_BINDING_CORRUPT")

    document = creation_document(intent)
    verify_creation_receipt(intent, document, *reader.receipt_facts(intent))
    if owner is None or require_current_owner is None:
        raise AdmissionDenied("RUN_AUTHORIZATION_OWNER_REQUIRED")
    try:
        require_current_owner()
    except OSError as error:
        raise StorageError("RUN_AUTHORIZATION_OWNER_STORAGE_UNAVAILABLE") from error
    if ((intent["worker_id"], intent["instance_id"]) != (owner.worker_id, owner.instance_id)
            or document["backend_identity"] != owner.identity
            or document["storage_binding"] != owner.storage_binding
            or (row["execution_epoch"] > 0 and row["worker_id"] != owner.worker_id)):
        raise AdmissionDenied("RUN_AUTHORIZATION_OWNER_CHANGED")
    if not allow_revoked and reader.is_revoked(run_id):
        raise AdmissionDenied("RUN_AUTHORIZATION_REVOKED")
