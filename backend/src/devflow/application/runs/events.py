"""Single-event append requests for the current Run version and cursor."""

from typing import Any


def event_request(
    transaction_id: str,
    run_id: str,
    *,
    version: int,
    last_seq: int,
    kind: str,
    payload: dict[str, Any],
    occurred_at: str,
    schema_version: int = 2,
) -> dict[str, Any]:
    """Build the envelope. The transaction validates it against durable state."""
    return {
        "transaction_id": transaction_id,
        "run_id": run_id,
        "expected_run_version": version,
        "events": [
            {
                "schema_version": schema_version,
                "type": kind,
                "run_id": run_id,
                "seq": last_seq + 1,
                "run_version": version,
                "occurred_at": occurred_at,
                "payload": payload,
            }
        ],
    }
