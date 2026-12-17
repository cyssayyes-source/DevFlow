"""A user decision authorizes a tool only after a matching graph resume."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from contracts.validation import loads
from devflow.application.approvals.stage import expired
from devflow.application.common.errors import AdmissionDenied


@dataclass(frozen=True, slots=True)
class ApprovalEvidence:
    approval_id: str
    revision: int
    execution_epoch: int
    status: str
    decision: str | None
    settled: int
    confirmed_segment_id: str | None
    arguments_ref: str
    arguments_artifact_id: str
    review: str
    request: str
    binding_hash: str
    expires_at: str | None
    intent_id: str | None
    intent_kind: str | None
    intent_status: str | None
    payload: str | None
    dispatch_segment_id: str | None
    segment_status: str | None
    segment_operation: str | None


def require_consumed(
    evidence: ApprovalEvidence | None,
    request: dict[str, Any],
    *,
    clock: Callable[[], datetime],
    refusal: Literal["PROCESS_APPROVAL_NOT_CONSUMED", "PATCH_APPROVAL_NOT_CONSUMED"],
) -> ApprovalEvidence:
    if (
        evidence is None
        or evidence.execution_epoch != request["identity"]["execution_epoch"]
        or evidence.status != "approved"
        or evidence.decision != "approve"
        or evidence.settled != 1
        or evidence.intent_id is None
        or evidence.intent_kind != "decision"
        or evidence.intent_status != "settled"
        or evidence.segment_status != "settled"
        or evidence.segment_operation != "resume"
        or not evidence.confirmed_segment_id
        or evidence.confirmed_segment_id != evidence.dispatch_segment_id
        or evidence.arguments_ref != evidence.arguments_artifact_id
        or evidence.payload is None
        or loads(evidence.payload) != {"decision": "approve", "binding_hash": evidence.binding_hash}
        or expired(evidence.expires_at, clock)
    ):
        raise AdmissionDenied(refusal)
    original = loads(evidence.request)
    if (original["based_input_seq"], original["context_revision"]) != (
        request["based_input_seq"], request["context_revision"]
    ):
        raise AdmissionDenied("CONTEXT_SUPERSEDED")
    return evidence
