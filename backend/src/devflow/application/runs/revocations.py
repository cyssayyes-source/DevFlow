"""Application policy for idempotent Run authorization revocation receipts."""

from typing import Any, cast

from contracts.validation import loads
from devflow.application.common.errors import RunCreationError, StorageError
from devflow.application.runs.ports import RunRow
from devflow.application.runs.snapshots import encode_snapshot, snapshot_hash


_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})


def verify_revocation_receipt(
    prior: RunRow,
    intent: RunRow,
    cancellation_receipt: RunRow | None,
) -> dict[str, Any]:
    """Check an original revocation response against its intent and cancellation facts."""
    try:
        response = loads(prior["response"])
        if (not isinstance(response, dict) or snapshot_hash(prior["response"]) != prior["response_hash"]
                or encode_snapshot(response) != prior["response"] or prior["run_id"] != intent["run_id"]
                or response.get("intent_id") != intent["id"] or response.get("run_id") != intent["run_id"]
                or response.get("authorization") != "revoked"
                or type(response.get("run_version")) is not int or response["run_version"] < 1):
            raise ValueError("Original revocation response differs")
        if prior["cancellation_key"] is not None:
            body = loads(cancellation_receipt["response_body"]) if cancellation_receipt is not None else None
            if (not isinstance(body, dict) or cancellation_receipt is None
                    or cancellation_receipt["response_status"] != 202
                    or body.get("status") != "cancelling"
                    or body.get("command_id") != prior["cancellation_key"]
                    or not isinstance(body.get("identity"), dict)
                    or body["identity"].get("run_id") != intent["run_id"]
                    or encode_snapshot(body | {"intent_id": intent["id"], "authorization": "revoked"})
                    != prior["response"]):
                raise ValueError("Original cancellation response differs")
        elif (response.get("status") not in _TERMINAL
                or type(response.get("result_message_id")) is not str
                or not response["result_message_id"]
                or "identity" in response or "command_id" in response):
            raise ValueError("Original terminal response differs")
        return cast(dict[str, Any], response)
    except (ValueError, TypeError, KeyError, AttributeError, RunCreationError) as error:
        raise StorageError("RUN_AUTHORIZATION_RECEIPT_CORRUPT") from error
