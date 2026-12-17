"""Failed and cancelled run transitions and their formal result messages."""

from collections.abc import Sequence
import hashlib
from typing import Any, Literal

from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.ports import RunRow


def intermediate_status(origin: str, outcome: Literal["cancelled", "failed"]) -> str | None:
    if outcome == "cancelled" and origin != "cancelling":
        return "cancelling"
    if outcome == "failed" and origin == "recovery_required":
        return "recovering"
    return None


def result_message(
    *, message_id: str, session_id: str, run_id: str, projection_id: str | None,
    summary: str, now: str, applied_input_seq: int, context_revision: int,
) -> dict[str, Any]:
    return {
        "id": message_id, "session_id": session_id, "run_id": run_id,
        "role": "assistant", "status": "final", "version": 1,
        **({"content_ref": projection_id} if projection_id is not None else {"content": summary}),
        "content_hash": hashlib.sha256(summary.encode()).hexdigest(), "content_offset": len(summary),
        "created_at": now, "source_model_step_id": None, "source_attempt_id": None,
        "source_input_entry_id": None, "based_input_seq": applied_input_seq,
        "context_revision": context_revision, "usage_class": "run_result", "superseded_reason": None,
    }


def require_settled(
    prefix: str, processes: Sequence[RunRow], files: Sequence[RunRow], account: RunRow | None,
) -> None:
    """Reject terminal transitions while execution evidence is incomplete."""
    if any(row["reservation_id"] is not None and (row["disposed"] != 1 or row["outcome"] in {None, "unknown"})
           for row in processes):
        raise AdmissionDenied(prefix + "_PROCESS_UNSETTLED")
    if any(row["status"] in {"planned", "started", "unknown"} for row in files):
        raise AdmissionDenied(prefix + "_FILE_UNSETTLED")
    if account is not None and (account["reserved_tokens"] != 0 or account["reserved_seconds"] != 0):
        raise AdmissionDenied(prefix + "_BUDGET_UNSETTLED")
