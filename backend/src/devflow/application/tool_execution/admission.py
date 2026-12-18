"""Business admission rules for a prepared native tool call."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Protocol

from contracts.validation import loads
from devflow.application.runs.graph import GraphIdentity
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.serialization import canonical_digest


class Record(Protocol):
    """Read-only mapping shape shared by SQLite rows and decoded requests."""

    def __getitem__(self, key: str) -> Any: ...


def validate_tool_run_state(
    request: dict[str, Any],
    run: Record,
    *,
    reserved: bool,
    worker_id: str,
    claimed: bool,
) -> None:
    """Require the prepared call to target the active run context."""
    identity = request["identity"]
    if reserved:
        if (
            run["execution_epoch"] != identity["execution_epoch"]
            or run["worker_id"] != worker_id
            or run["graph_thread_id"] != identity["graph_thread_id"]
            or not claimed
        ):
            raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")
        if (
            run["cancel_requested_at"] is not None
            or run["stop_reason"] is not None
            or run["status"] != "running"
        ):
            raise AdmissionDenied("RUN_STOPPING")
    elif (
        run["received_input_seq"] != run["applied_input_seq"]
        or run["applied_input_seq"] != request["based_input_seq"]
        or run["context_revision"] != request["context_revision"]
        or run["blocking_approval_id"] is not None
        or run["blocking_question_id"] is not None
    ):
        raise AdmissionDenied("CONTEXT_SUPERSEDED")


def validate_tool_call_material(
    request: dict[str, Any],
    config: dict[str, Any],
    *,
    policy: Record | None,
    source_artifact: Record | None,
    available_tool: Record | None,
) -> None:
    """Require policy, source evidence and catalog availability to remain exact."""
    if (
        policy is None
        or policy["config_hash"] != canonical_digest(config)
        or policy["execution_policy_digest"] != config["execution_policy_digest"]
    ):
        raise AdmissionDenied("POLICY_CHANGED")

    source = request["source_ref"]
    if source_artifact is None or (
        source_artifact["content_hash"],
        source_artifact["size"],
        source_artifact["classification"],
    ) != (source["sha256"], source["size_bytes"], source["classification"]):
        raise AdmissionDenied("TOOL_SOURCE_INVALID")

    tool = request["tool"]
    expected = next((item for item in config["tools"] if item["tool"] == tool), None)
    if (
        expected is None
        or available_tool is None
        or loads(available_tool["tool_ref"]) != tool
        or available_tool["status"] != "enabled"
        or available_tool["revision"] != expected["availability_revision"]
    ):
        raise AdmissionDenied("TOOL_AVAILABILITY_CHANGED")


def validate_cancel_planned_call_basis(
    row: Record | None,
    identity: GraphIdentity,
    *,
    worker_id: str,
) -> None:
    """Permit cancellation only for the same unreserved, current-epoch call."""
    if (
        row is None
        or loads(row["request"])["identity"] != asdict(identity)
        or row["current_worker"] != worker_id
        or row["worker_id"] != worker_id
        or row["current_epoch"] != identity.execution_epoch
        or row["reservation_id"] is not None
        or row["status"] not in {"planned", "cancelled", "denied"}
    ):
        raise AdmissionDenied("TOOL_NOT_STARTED_UNVERIFIED")
