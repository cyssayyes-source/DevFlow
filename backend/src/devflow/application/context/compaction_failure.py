"""Eligibility rules for compaction failure evidence."""

from collections.abc import Mapping


def is_invalid_summary_response(result: Mapping[str, object], outcome_code: str | None) -> bool:
    """Only an incomplete invalid-response failure can enter this fallback path."""
    return (
        result["error_code"] == outcome_code == "MODEL_RESPONSE_INVALID"
        and result["response_complete"] is False
        and result["continuation_ref"] is None
        and result["finish_reason"] == "error"
    )
