"""Common admission checks for takeover and cancellation of an unstarted Run."""

from collections.abc import Callable
from datetime import datetime

from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.ports import GraphIdentity, RunRow
from devflow.application.tool_execution.backend_process import (
    BackendProcessIdentity,
    BackendProcessObservation,
    BackendProcessProbe,
)
from devflow.application.workspace_protection.checkpoint import CheckpointAbsence


def require_absence(absence: CheckpointAbsence, store_id: str, identity: GraphIdentity) -> None:
    if (
        absence.store_instance_id != store_id
        or absence.graph_thread_id != identity.graph_thread_id
        or type(absence.checkpoint_rows) is not int
        or absence.checkpoint_rows != 0
        or type(absence.write_rows) is not int
        or absence.write_rows != 0
    ):
        raise AdmissionDenied("RECOVERY_CHECKPOINT_ABSENCE_UNVERIFIED")


def require_version(expected_run_version: int) -> None:
    if type(expected_run_version) is not int or not 1 <= expected_run_version <= 9007199254740991:
        raise ValueError("A precise Run version is required")


def require_candidate(
    row: RunRow | None,
    identity: GraphIdentity,
    version: int,
    worker_id: str,
    clock: Callable[[], datetime],
    cancelling: bool,
) -> None:
    if row is None or (
        row["graph_thread_id"],
        row["execution_epoch"],
        row["graph_version"],
        row["state_schema_version"],
    ) != (identity.graph_thread_id, identity.execution_epoch, identity.graph_version, identity.state_schema_version):
        raise AdmissionDenied("RECOVERY_IDENTITY_CONFLICT")
    if row["version"] != version:
        raise AdmissionDenied("RUN_VERSION_CONFLICT")
    statuses = {"running", "recovering", "recovery_required"}
    if cancelling:
        statuses.add("cancelling")
    if row["status"] not in statuses or row["worker_id"] == worker_id:
        raise AdmissionDenied("RECOVERY_OWNER_CONFLICT")
    if cancelling and row["cancel_requested_at"] is None:
        raise AdmissionDenied("CANCELLATION_INTENT_REQUIRED")
    if (
        (
            not cancelling
            and (
                row["pause_status"] != "active"
                or row["cancel_requested_at"] is not None
                or row["stop_reason"] is not None
            )
        )
        or row["blocking_approval_id"] is not None
        or row["blocking_question_id"] is not None
    ):
        raise AdmissionDenied("RECOVERY_CONTROL_BLOCKED")
    if not cancelling and clock() >= datetime.fromisoformat(row["deadline_at"].replace("Z", "+00:00")):
        raise AdmissionDenied("RUN_DEADLINE_EXCEEDED")


def require_unused_budget(budget: RunRow | None) -> None:
    if budget is not None and any(
        budget[key] != 0
        for key in ("model_attempts", "consumed_tokens", "reserved_tokens", "active_seconds", "reserved_seconds")
    ):
        raise AdmissionDenied("RECOVERY_EXECUTION_HISTORY_PRESENT")


def require_original_exit(probe: BackendProcessProbe, process: BackendProcessIdentity) -> BackendProcessObservation:
    observation = probe.inspect(process)
    if observation.identity != process or observation.state != "exited":
        raise AdmissionDenied("RECOVERY_ORIGINAL_OWNER_NOT_EXITED")
    return observation
