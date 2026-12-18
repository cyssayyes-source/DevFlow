"""Validation for persisted Run creation intent documents."""

from typing import Any, cast

from contracts.validation import loads
from devflow.application.common.errors import RunCreationError, StorageError
from devflow.application.runs.ports import RunRow
from devflow.application.runs.snapshots import encode_snapshot, snapshot_hash


def creation_document(row: RunRow) -> dict[str, Any]:
    """Verify canonical intent bytes against their indexed persistence facts."""
    try:
        encoded = row["document"]
        if (len(encoded.encode("utf-8")) > 8 * 1024 * 1024
                or snapshot_hash(encoded) != row["document_hash"]):
            raise ValueError("Stored intent bytes differ")
        document = loads(encoded)
        if (not isinstance(document, dict) or encode_snapshot(document) != encoded
                or document["version"] != "devflow.run-creation-intent.v1"
                or any(not isinstance(document.get(key), dict) for key in (
                    "backend_identity", "storage_binding", "configuration", "request"))
                or any(document[key] != row[key] for key in (
                    "id", "session_id", "idempotency_key", "worker_id", "instance_id",
                    "confirmation_scope", "created_at", "expires_at"))):
            raise ValueError("Stored intent binding differs")
        return cast(dict[str, Any], document)
    except (ValueError, KeyError, TypeError, AttributeError, RunCreationError) as error:
        raise StorageError("RUN_CREATION_INTENT_CORRUPT") from error
