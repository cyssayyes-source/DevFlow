"""Tool dispositions and replay decisions independent of storage."""

from dataclasses import dataclass
from typing import Literal, TypedDict

from contracts.validation import loads
from devflow.application.common.errors import AdmissionDenied, IdempotencyConflict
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
