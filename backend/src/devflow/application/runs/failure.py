"""Failure admission, time evidence replay and terminal explanations for owned Runs."""

from collections.abc import Callable
from datetime import datetime
from typing import Any, cast

from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.time import utc_timestamp
from devflow.application.runs.ports import GraphIdentity, RunRow


DEADLINE = "RUN_DEADLINE_EXCEEDED"
ACTIVE_TIME = "RUN_ACTIVE_TIME_EXCEEDED"
LOOP_LIMIT = "MODEL_LOOP_LIMIT_REACHED"
VALIDATION_FAILED = "REQUIRED_VALIDATION_FAILED"
_EXPLANATIONS = {
    "CONTEXT_LIMIT_EXCEEDED": "Mandatory context exceeds the fixed capacity.",
    DEADLINE: "The fixed Run deadline has elapsed.",
    ACTIVE_TIME: "The fixed Run active-time budget is exhausted.",
    LOOP_LIMIT: "The configured number of logical model steps has been reached.",
    VALIDATION_FAILED: "Required project tests failed. The patch was retained and no successful repair is claimed.",
}
FAILURE_CAUSES = frozenset(_EXPLANATIONS)


def failure_summary(cause: str) -> str:
    if cause not in FAILURE_CAUSES:
        raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED")
    return f"Run failed: {cause}. {_EXPLANATIONS[cause]} Execution has stopped; recorded work and usage are retained."


def require_time_failure(run: RunRow, cause: str) -> None:
    if (
        cause not in {DEADLINE, ACTIVE_TIME}
        or run["status"] not in {"running", "waiting_approval", "waiting_input", "recovering", "recovery_required"}
        or run["cancel_requested_at"] is not None
        or run["stop_reason"] not in {None, cause}
    ):
        raise AdmissionDenied("FAILURE_INTENT_CONFLICT")


def deadline_origin(run: RunRow, origin: Any) -> dict[str, str]:
    if (
        run["deadline_at"] is None
        or not isinstance(origin, dict)
        or set(origin) != {"error_code", "deadline_at", "observed_at"}
        or origin.get("error_code") != DEADLINE
        or origin.get("deadline_at") != run["deadline_at"]
        or not isinstance(origin.get("observed_at"), str)
    ):
        raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED")
    try:
        deadline = datetime.fromisoformat(run["deadline_at"].replace("Z", "+00:00"))
        observed = datetime.fromisoformat(origin["observed_at"].replace("Z", "+00:00"))
        if utc_timestamp(observed) != origin["observed_at"] or observed < deadline:
            raise ValueError("Deadline was not due at the original observation")
    except (TypeError, ValueError) as error:
        raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED") from error
    return cast(dict[str, str], origin)


def active_origin(
    identity: GraphIdentity,
    worker_id: str,
    origin: Any,
    *,
    facts: Callable[[], tuple[RunRow | None, RunRow | None]],
) -> dict[str, Any]:
    fields = {
        "error_code",
        "mode",
        "ledger_version",
        "interval_id",
        "owner_token",
        "high_water_ns",
        "total_ns",
        "limit_ns",
        "observed_at",
    }
    if (
        type(origin) is not dict
        or set(origin) != fields
        or origin["error_code"] != ACTIVE_TIME
        or origin["mode"] != "monotonic.v1"
        or any(
            type(origin[key]) is not int or origin[key] < 0
            for key in ("ledger_version", "high_water_ns", "total_ns", "limit_ns")
        )
        or origin["limit_ns"] == 0
        or origin["total_ns"] < origin["limit_ns"]
    ):
        raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED")
    state, interval = facts()
    if (
        state is None
        or interval is None
        or state["mode"] != origin["mode"]
        or state["limit_ns"] != origin["limit_ns"]
        or state["version"] < origin["ledger_version"]
        or interval["id"] != origin["interval_id"]
        or interval["owner_token"] != origin["owner_token"]
        or (
            interval["graph_thread_id"],
            interval["execution_epoch"],
            interval["worker_id"],
            interval["graph_version"],
            interval["state_schema_version"],
        )
        != (
            identity.graph_thread_id,
            identity.execution_epoch,
            worker_id,
            identity.graph_version,
            identity.state_schema_version,
        )
        or not interval["origin_ns"] <= origin["high_water_ns"] <= interval["high_water_ns"]
        or state["total_ns"] - interval["high_water_ns"] + origin["high_water_ns"] != origin["total_ns"]
    ):
        raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED")
    try:
        observed = datetime.fromisoformat(origin["observed_at"].replace("Z", "+00:00"))
        if utc_timestamp(observed) != origin["observed_at"]:
            raise ValueError("Noncanonical observation time")
    except (AttributeError, TypeError, ValueError) as error:
        raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED") from error
    return cast(dict[str, Any], origin)
