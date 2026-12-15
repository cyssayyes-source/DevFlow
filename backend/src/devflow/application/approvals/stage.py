"""Approval proposal validation and replay policy."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from contracts.validation import validate
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.common.errors import AdmissionDenied, IdempotencyConflict


@dataclass(frozen=True, slots=True)
class StoredProposal:
    binding_hash: str
    request: str

    def replay(self, binding_hash: str) -> str:
        if self.binding_hash != binding_hash:
            raise IdempotencyConflict("Approval request already binds another proposal")
        return self.request


def validate_proposal(
    request_id: str, call_id: str, arguments_ref: ArtifactRef, review: dict[str, Any],
    based_input_seq: int, context_revision: int, expires_at: str | None,
) -> None:
    for value in (request_id, call_id):
        validate("common.schema.json", value, "Id", version=2)
    validate("../approval-v2/approval.schema.json", review, "ApprovalReview", version=2)
    if type(review["tool_version"]) is not int:
        raise ValueError("Approval tool version requires an integer")
    for counter in (based_input_seq, context_revision):
        if type(counter) is not int or not 0 <= counter <= 9007199254740991:
            raise ValueError("Approval basis requires integer counters")
    validate("common.schema.json", expires_at, "NullableTimestamp", version=2)
    if arguments_ref.classification != "restricted_raw" or review["arguments_hash"] != arguments_ref.sha256:
        raise AdmissionDenied("APPROVAL_ARGUMENTS_MISMATCH")
    if arguments_ref.size_bytes > 1048576:
        raise AdmissionDenied("APPROVAL_ARGUMENTS_TOO_LARGE")


def require_current_basis(
    *, received: int, applied: int, revision: int, policy: str,
    based_input_seq: int, context_revision: int, reviewed_policy: str,
    expires_at: str | None, clock: Callable[[], datetime],
) -> None:
    if (received, applied, revision) != (based_input_seq, based_input_seq, context_revision):
        raise AdmissionDenied("CONTEXT_SUPERSEDED")
    if reviewed_policy != policy:
        raise AdmissionDenied("POLICY_CHANGED")
    if expires_at is not None and clock() >= datetime.fromisoformat(expires_at):
        raise AdmissionDenied("APPROVAL_EXPIRED")
