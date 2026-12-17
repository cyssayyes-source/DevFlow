"""Approval proposal validation and replay policy."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from contracts.validation import loads, validate
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.common.errors import AdmissionDenied, IdempotencyConflict
from devflow.application.runs.ports import RunRow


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


def _basis_reason(
    run: RunRow, based_input_seq: int, context_revision: int, reviewed_policy: str,
) -> str | None:
    if (run["received_input_seq"], run["applied_input_seq"], run["context_revision"]) != (
        based_input_seq, based_input_seq, context_revision,
    ):
        return "CONTEXT_SUPERSEDED"
    if reviewed_policy != run["execution_policy_digest"]:
        return "POLICY_CHANGED"
    return None


def expired(expires_at: str | None, clock: Callable[[], datetime]) -> bool:
    return expires_at is not None and clock() >= datetime.fromisoformat(expires_at)


def require_current_basis(
    run: RunRow, *, based_input_seq: int, context_revision: int, reviewed_policy: str,
    expires_at: str | None, clock: Callable[[], datetime],
) -> None:
    reason = _basis_reason(run, based_input_seq, context_revision, reviewed_policy)
    if reason:
        raise AdmissionDenied(reason)
    if expired(expires_at, clock):
        raise AdmissionDenied("APPROVAL_EXPIRED")


def invalidation_reason(
    run: RunRow, proposal: RunRow, *, deadline_exceeded: Callable[[], bool], clock: Callable[[], datetime],
) -> str | None:
    """For an existing wait, stop and expiry take precedence over a stale basis."""
    request = loads(proposal["request"])
    if run["cancel_requested_at"] is not None or run["stop_reason"] is not None or run["status"] == "cancelling":
        return "RUN_STOPPING"
    if deadline_exceeded():
        return "RUN_DEADLINE_EXCEEDED"
    if expired(proposal["expires_at"], clock):
        return "APPROVAL_EXPIRED"
    return _basis_reason(
        run, request["based_input_seq"], request["context_revision"],
        loads(proposal["review"])["execution_policy_digest"],
    )
