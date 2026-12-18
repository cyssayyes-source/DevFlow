"""Application orchestration for idempotent tool-call planning."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol, cast

from devflow.application.common.artifacts import ArtifactRecord
from devflow.application.tool_execution.admission import Record
from devflow.application.common.errors import AdmissionDenied, IdempotencyConflict
from devflow.application.common.serialization import canonical_json, request_digest


@dataclass(frozen=True, slots=True)
class PlannedCall:
    call_id: str
    run_id: str
    epoch: int
    worker_id: str
    request_hash: str
    request: str
    tool_id: str
    version: int
    tool_ref: str
    operation: str
    input_seq: int
    revision: int
    arguments_id: str
    source_id: str
    now: str


class PlanningLedger(Protocol):
    def existing(self, call_id: str) -> Record | None: ...
    def plan(self, call: PlannedCall, payload: dict[str, Any]) -> None: ...


def persist_tool_plan(
    ledger: PlanningLedger,
    request: Mapping[str, Any],
    raw: ArtifactRecord,
    *,
    worker_id: str,
    now: str,
    validate_basis: Callable[[], None],
    register_arguments: Callable[[], None],
) -> str:
    """Create or replay one planned call without deciding its capabilities."""
    call_id = request["call_id"]
    run_id = request["identity"]["run_id"]
    existing = ledger.existing(call_id)
    request_hash = request_digest(request)
    if existing is not None:
        if existing["request_hash"] != request_hash:
            raise IdempotencyConflict("Tool call is bound to another request")
        if existing["status"] != "planned":
            raise AdmissionDenied("TOOL_CALL_UNSETTLED")
        return cast(str, existing["arguments_artifact_id"])

    validate_basis()
    register_arguments()
    call = PlannedCall(
        call_id=call_id,
        run_id=run_id,
        epoch=request["identity"]["execution_epoch"],
        worker_id=worker_id,
        request_hash=request_hash,
        request=canonical_json(dict(request)),
        tool_id=request["tool"]["tool_id"],
        version=request["tool"]["version"],
        tool_ref=canonical_json(request["tool"]),
        operation=request["operation"],
        input_seq=request["based_input_seq"],
        revision=request["context_revision"],
        arguments_id=raw.reference.artifact_id,
        source_id=request["source_ref"]["artifact_id"],
        now=now,
    )
    ledger.plan(
        call,
        {
            "call_id": call_id,
            "tool_name": request["tool"]["tool_id"],
            "tool_version": request["tool"]["version"],
            "arguments_hash": raw.reference.sha256,
            "context_revision": request["context_revision"],
            "based_input_seq": request["based_input_seq"],
        },
    )
    return raw.reference.artifact_id
