"""A-owned admission facts; callers must read them inside the owning transaction.

These checks never issue a reservation or establish process/checkpoint retirement.
Graph, model and tool adapters receive only the specific capability they need.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal, Protocol

from contracts.runtime_v2 import validate_runtime_snapshot
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.ports import GraphIdentity, RunRow


RunStatus = Literal[
    "queued", "running", "waiting_approval", "waiting_input", "recovering",
    "recovery_required", "cancelling", "succeeded", "failed", "cancelled",
]
PauseStatus = Literal["active", "requested", "paused"]
HealthStatus = Literal["healthy", "storage_fault", "reconciling"]
Operation = Literal["graph_control", "model_request", "tool_start"]


@dataclass(frozen=True, slots=True)
class RunAdmission:
    run_id: str
    workspace_id: str
    status: RunStatus
    pause_status: PauseStatus
    execution_epoch: int
    received_input_seq: int
    applied_input_seq: int
    context_revision: int
    cancel_requested_at: str | None
    graph_thread_id: str
    graph_version: str
    state_schema_version: int
    blocking_approval_id: str | None
    blocking_question_id: str | None
    stop_reason: str | None
    deadline_at: datetime | None

    def validate(self) -> None:
        validate_runtime_snapshot({
            "run_id": self.run_id, "status": self.status,
            "pause_status": self.pause_status, "execution_epoch": self.execution_epoch,
            "received_input_seq": self.received_input_seq,
            "applied_input_seq": self.applied_input_seq,
            "context_revision": self.context_revision,
            "cancel_requested_at": self.cancel_requested_at,
            "graph_thread_id": self.graph_thread_id, "graph_version": self.graph_version,
            "state_schema_version": self.state_schema_version,
            "blocking_approval_id": self.blocking_approval_id,
            "blocking_question_id": self.blocking_question_id,
        })


@dataclass(frozen=True, slots=True)
class WorkspaceClaim:
    workspace_id: str
    run_id: str
    execution_epoch: int
    worker_id: str


@dataclass(frozen=True, slots=True)
class AdmissionGate:
    health: HealthStatus
    maintenance_reasons: frozenset[str]


@dataclass(frozen=True, slots=True)
class AdmissionRequest:
    run_id: str
    execution_epoch: int
    worker_id: str
    operation: Operation
    based_input_seq: int
    context_revision: int


class AdmissionPort(Protocol):
    """Transaction owner checks and records a concrete operation separately."""

    def check(self, request: AdmissionRequest) -> None: ...


def check_admission(
    run: RunAdmission, claim: WorkspaceClaim | None, gate: AdmissionGate,
    request: AdmissionRequest, *, now: datetime,
) -> None:
    """Validate current facts, never use a successful return as an execution token."""
    run.validate()
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Server time must include a timezone")
    if run.deadline_at is not None and (
        run.deadline_at.tzinfo is None or run.deadline_at.utcoffset() is None
    ):
        raise ValueError("Deadline must include a timezone")
    if request.operation not in ("graph_control", "model_request", "tool_start"):
        raise AdmissionDenied("OPERATION_UNSUPPORTED")
    if gate.health != "healthy":
        raise AdmissionDenied("BACKEND_NOT_READY")
    if gate.maintenance_reasons:
        raise AdmissionDenied("ADMISSION_CLOSED")
    if run.run_id != request.run_id or run.status != "running":
        raise AdmissionDenied("RUN_NOT_READY")
    if run.cancel_requested_at is not None or run.stop_reason is not None:
        raise AdmissionDenied("RUN_STOPPING")
    if run.deadline_at is not None and now >= run.deadline_at:
        raise AdmissionDenied("RUN_DEADLINE_EXCEEDED")
    if run.pause_status != "active":
        raise AdmissionDenied("RUN_PAUSED")
    if (
        type(request.execution_epoch) is not int or request.execution_epoch <= 0
        or request.execution_epoch != run.execution_epoch
    ):
        raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")
    if claim is None or (
        claim.workspace_id != run.workspace_id or claim.run_id != run.run_id
        or claim.execution_epoch != run.execution_epoch
        or claim.worker_id != request.worker_id or not request.worker_id
    ):
        raise AdmissionDenied("WORKSPACE_CLAIM_CONFLICT")
    # Control segments must be able to consume waits and synchronize pending inputs.
    if request.operation != "graph_control":
        if run.received_input_seq != run.applied_input_seq:
            raise AdmissionDenied("INPUTS_PENDING")
        if run.blocking_approval_id is not None or run.blocking_question_id is not None:
            raise AdmissionDenied("RUN_WAIT_NOT_CONSUMED")
        if (
            type(request.based_input_seq) is not int
            or type(request.context_revision) is not int
            or request.based_input_seq != run.applied_input_seq
            or request.context_revision != run.context_revision
        ):
            raise AdmissionDenied("CONTEXT_SUPERSEDED")


class AdmissionReader(Protocol):
    def state(self, run_id: str) -> RunRow | None: ...
    def deadline(self, run_id: str) -> datetime | None: ...
    def claimed(self, workspace_id: str, run_id: str) -> bool: ...


def admit_graph(
    reader: AdmissionReader,
    identity: GraphIdentity,
    worker_id: str,
    *,
    health: Callable[[], AdmissionGate],
    clock: Callable[[], datetime],
    finishing_preparation: bool = False,
) -> None:
    """Check graph control against the original execution and workspace claim."""
    row = reader.state(identity.run_id)
    if row is None or (row["graph_thread_id"], row["graph_version"], row["state_schema_version"]) != (
        identity.graph_thread_id, identity.graph_version, identity.state_schema_version,
    ):
        raise AdmissionDenied("GRAPH_IDENTITY_CONFLICT")
    run = RunAdmission(
        run_id=identity.run_id, workspace_id=row["workspace_id"], status=row["status"],
        pause_status=row["pause_status"], execution_epoch=row["execution_epoch"],
        received_input_seq=row["received_input_seq"], applied_input_seq=row["applied_input_seq"],
        context_revision=row["context_revision"], cancel_requested_at=row["cancel_requested_at"],
        graph_thread_id=row["graph_thread_id"], graph_version=row["graph_version"],
        state_schema_version=row["state_schema_version"], blocking_approval_id=row["blocking_approval_id"],
        blocking_question_id=row["blocking_question_id"], stop_reason=row["stop_reason"],
        deadline_at=reader.deadline(identity.run_id),
    )
    claim = None
    if reader.claimed(run.workspace_id, run.run_id):
        claim = WorkspaceClaim(run.workspace_id, run.run_id, run.execution_epoch, row["worker_id"])
    # An already admitted preparation may persist its result before the pause
    # boundary. A confirmed pause still blocks it, and this never admits a send.
    if finishing_preparation and run.pause_status == "requested":
        run = replace(run, pause_status="active")
    request = AdmissionRequest(
        run.run_id, identity.execution_epoch, worker_id, "graph_control", run.applied_input_seq, run.context_revision,
    )
    check_admission(run, claim, health(), request, now=clock())
