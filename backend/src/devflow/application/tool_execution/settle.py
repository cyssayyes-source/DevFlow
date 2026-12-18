"""Tool dispositions and replay decisions independent of storage."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol, TypedDict, cast
from uuid import uuid4

from contracts.validation import loads
from devflow.application.common.errors import AdmissionDenied, IdempotencyConflict
from devflow.tools.validation import canonical_bytes
from devflow.tools.types import AdapterResult, ArtifactRef as WireRef, ToolRef


TERMINAL = frozenset({"succeeded", "failed", "cancelled", "denied", "unknown"})


class NotStartedResult(TypedDict):
    """A-owned disposition, distinct from a validated C adapter output."""

    kind: Literal["not_started"]
    call_id: str
    tool: ToolRef
    status: Literal["denied", "cancelled"]
    reason_code: str
    evidence_ref: WireRef


class InputSupersededResult(TypedDict):
    """Never-started cancellation proved by the atomic input invalidation ledger."""

    kind: Literal["input_superseded"]
    call_id: str
    input_id: str
    reason_code: Literal["superseded_by_input"]


CallResult = AdapterResult | NotStartedResult | InputSupersededResult


def validate_settlement_row(
    row: Any,
    request_hash: str,
    *,
    not_started: bool,
    reservation_id: str | None,
) -> ToolCallResult | None:
    """Validate the durable row before settlement writes begin.

    An input-superseded result is already terminal and can be replayed safely.
    """
    if (
        not_started
        and row is not None
        and row["request_hash"] == request_hash
        and row["status"] == "cancelled"
        and loads(row["result"]).get("kind") == "input_superseded"
    ):
        result = loads(row["result"])
        return ToolCallResult(row["id"], "cancelled", result, False, None, None)
    if row is None or row["request_hash"] != request_hash or row["status"] not in ("planned", "started"):
        raise AdmissionDenied("TOOL_CALL_CONFLICT")
    if not_started and (
        row["status"] != ("planned" if reservation_id is None else "started")
        or row["reservation_id"] != reservation_id
    ):
        raise AdmissionDenied("TOOL_CALL_CONFLICT")
    return None


def result_status(result: CallResult) -> str:
    """Map an adapter or not-started disposition to its durable status."""
    if result["kind"] == "not_started":
        return result["status"]
    return cast(str, result.get("outcome", "unknown"))


def result_projection_document(result: CallResult, call_id: str) -> dict[str, str | None]:
    """Build the redacted projection metadata without exposing result bodies."""
    return {
        "call_id": call_id,
        "kind": result["kind"],
        "outcome": result_status(result),
        "error_code": cast(str | None, result.get("error_code", result.get("reason_code"))),
    }


@dataclass(frozen=True, slots=True)
class ToolCallResult:
    call_id: str
    status: str
    result: CallResult
    adopted: bool
    projection_ref: str | None
    observation_id: str | None


@dataclass(frozen=True, slots=True)
class CallReceipt:
    request: str
    request_hash: str
    status: str
    result: str | None
    adopted: bool
    projection_id: str | None
    observation_id: str | None


def replay(call_id: str, request_hash: str, receipt: CallReceipt | None) -> ToolCallResult | None:
    if receipt is None:
        return None
    if receipt.request_hash != request_hash:
        raise IdempotencyConflict("Tool call is bound to another request")
    if receipt.status == "started":
        raise AdmissionDenied("TOOL_CALL_UNSETTLED")
    if receipt.status not in TERMINAL:
        return None
    if receipt.result is None:
        raise AdmissionDenied("TOOL_CALL_UNSETTLED")
    return ToolCallResult(
        call_id, receipt.status, loads(receipt.result), receipt.adopted,
        receipt.projection_id, receipt.observation_id,
    )


@dataclass(frozen=True, slots=True)
class AdoptionBasis:
    """Run facts captured in the settlement transaction before live capability checks."""

    status: str
    execution_epoch: int
    worker_id: str | None
    cancel_requested_at: str | None
    stop_reason: str | None
    received_input_seq: int
    applied_input_seq: int
    context_revision: int
    blocking_approval_id: str | None
    blocking_question_id: str | None

    def matches(self, *, epoch: int, worker_id: str, input_seq: int, revision: int) -> bool:
        return (
            self.status == "running"
            and self.execution_epoch == epoch
            and self.worker_id == worker_id
            and self.cancel_requested_at is None
            and self.stop_reason is None
            and self.received_input_seq == self.applied_input_seq == input_seq
            and self.context_revision == revision
            and self.blocking_approval_id is None
            and self.blocking_question_id is None
        )


def can_adopt_completed_result(
    result: CallResult,
    basis: AdoptionBasis,
    *,
    epoch: int,
    worker_id: str,
    input_seq: int,
    revision: int,
    lease_held: bool,
    healthy: bool,
    deadline_exceeded: bool,
    tool_enabled: bool,
    availability_matches: bool,
    workspace_claimed: bool,
    owner_active: bool,
) -> bool:
    """Evaluate immutable facts before settlement writes or capability rechecks."""
    return bool(
        result["kind"] == "completed"
        and result["outcome"] == "succeeded"
        and basis.matches(epoch=epoch, worker_id=worker_id, input_seq=input_seq, revision=revision)
        and lease_held
        and healthy
        and not deadline_exceeded
        and tool_enabled
        and availability_matches
        and workspace_claimed
        and owner_active
    )


def patch_status(
    expected_ids: tuple[str, ...], results: tuple[tuple[str, str], ...]
) -> Literal["unknown", "applied", "partial", "failed"]:
    """Require every planned file in manifest order before reporting a known outcome."""
    if not expected_ids or tuple(identifier for identifier, _ in results) != expected_ids:
        return "unknown"
    statuses = {status for _, status in results}
    if not statuses <= {"applied", "not_applied", "failed"}:
        return "unknown"
    if statuses == {"applied"}:
        return "applied"
    return "partial" if "applied" in statuses else "failed"


def approval_denial_consumed(status: str, settled: bool | int) -> bool:
    """A denial is terminal only after its graph consumption is recorded."""
    return status == "denied" and settled == 1


class SettlementLedger(Protocol):
    """All writes use the transaction that checked the original reservation."""

    def finish(self, call_id: str, status: str, result: str, projection_id: str,
               adopted: bool, finished_at: str) -> None: ...

    def record_observation(
        self, *, observation_id: str, call_id: str, run_id: str, epoch: int,
        input_seq: int, revision: int, data_id: str, evidence_id: str,
        truncated: bool, adopted: bool, created_at: str,
    ) -> None: ...

    def completed(self, run_id: str, payload: dict[str, Any], now: str) -> None: ...


def recheck_adoption(
    candidate: bool,
    *,
    authorize: Callable[[], None],
    checkpoint: Callable[[], Callable[[], None] | None],
    verify_call: Callable[[], None],
) -> bool:
    """Charge elapsed time even if the result can no longer enter the Run context."""
    if candidate:
        try:
            authorize()
        except AdmissionDenied:
            candidate = False
    require_budget = checkpoint()
    if candidate:
        try:
            if require_budget is not None:
                require_budget()
            verify_call()
        except AdmissionDenied:
            return False
    return candidate


def stage_settlement(
    ledger: SettlementLedger,
    request: dict[str, Any],
    result: AdapterResult | NotStartedResult,
    *,
    adopted: bool,
    projection_id: str,
    now: str,
    register_artifacts: Callable[[], None],
    settle_observation: Callable[[], None],
    finish_process: Callable[[bool], None],
    retire_patch: Callable[[], None],
) -> ToolCallResult:
    """Stage the terminal receipt and event, leaving commit to the caller."""
    call_id, run_id = request["call_id"], request["identity"]["run_id"]
    status = result_status(result)
    register_artifacts()
    operation = request["operation"]
    if adopted and operation == "observe":
        try:
            settle_observation()
        except AdmissionDenied as refusal:
            if refusal.code not in {"INDEX_CONFIGURATION_CHANGED", "RUN_PAUSED", "RUN_PAUSE_REQUESTED"}:
                raise
            adopted = False
    if operation == "execute_process":
        finish_process(adopted)
    ledger.finish(call_id, status, canonical_bytes(result).decode(), projection_id, adopted, now)
    if operation == "apply_patch" and result["kind"] == "not_started":
        retire_patch()

    observation_id = None
    if result["kind"] == "completed" and result["outcome"] == "succeeded":
        # A successful observation remains evidence even if it was not adopted.
        observation_id = "observation_" + uuid4().hex
        ledger.record_observation(
            observation_id=observation_id, call_id=call_id, run_id=run_id,
            epoch=request["identity"]["execution_epoch"], input_seq=request["based_input_seq"],
            revision=request["context_revision"], data_id=result["data_ref"]["artifact_id"],
            evidence_id=result["evidence_ref"]["artifact_id"], truncated=result["truncated"],
            adopted=adopted, created_at=now,
        )
    payload = {"call_id": call_id, "status": status, "result_ref": projection_id}
    error = result.get("error_code", result.get("reason_code"))
    if error is not None:
        payload["error_code"] = error
    ledger.completed(run_id, payload, now)
    return ToolCallResult(call_id, status, result, adopted, projection_id, observation_id)
