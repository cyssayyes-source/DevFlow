"""Cross-record integrity policy for original Run creation receipts."""

from typing import Any, cast

from contracts.validation import loads
from devflow.application.common.errors import RunCreationError, StorageError
from devflow.application.common.serialization import request_digest
from devflow.application.runs.ports import RunRow
from devflow.application.runs.snapshots import encode_snapshot, snapshot_hash


def verify_creation_receipt(
    intent: RunRow,
    document: dict[str, Any],
    receipt: RunRow | None,
    configuration: RunRow | None,
    inputs: RunRow | None,
) -> dict[str, Any]:
    """Verify immutable creation receipt, configuration and input provenance facts."""
    try:
        if (receipt is None or configuration is None or inputs is None
                or receipt["response_status"] != 201
                or receipt["request_hash"] != request_digest(document["request"])
                or snapshot_hash(receipt["response_body"]) != intent["receipt_hash"]
                or snapshot_hash(configuration["config_snapshot"]) != configuration["config_hash"]
                or snapshot_hash(inputs["input_snapshot"]) != inputs["input_hash"]):
            raise ValueError("Original receipt bytes differ")
        original = loads(receipt["response_body"])
        config = loads(configuration["config_snapshot"])
        source = loads(inputs["input_snapshot"])
        if (original.get("id") != intent["run_id"] or original.get("session_id") != intent["session_id"]
                or config.get("creation_intent_id") != intent["id"]
                or config.get("creation_intent_hash") != intent["document_hash"]
                or any(encode_snapshot(config.get(key)) != encode_snapshot(value)
                       for key, value in document["configuration"].items())
                or encode_snapshot(source.get("source_messages")) != encode_snapshot(document["sources"])
                or encode_snapshot(loads(inputs["source_message_ids"]))
                   != encode_snapshot([item["id"] for item in document["sources"]])
                or source.get("trigger_message", {}).get("content") != document["request"]["text"]
                or source.get("config_hash") != configuration["config_hash"]):
            raise ValueError("Original creation facts differ")
        return cast(dict[str, Any], original)
    except (ValueError, KeyError, TypeError, AttributeError, RunCreationError) as error:
        raise StorageError("RUN_CREATION_RECEIPT_CORRUPT") from error
