"""Disposition of a retired model attempt and its caller-visible outcome."""

from dataclasses import dataclass
from typing import Literal

from devflow.agent.ports import ModelOutcome
from devflow.application.models.retry_policy import RETRYABLE_ERRORS


@dataclass(frozen=True, slots=True)
class AttemptSettlement:
    attempt_status: str
    step_status: Literal["completed", "superseded", "retry_wait", "failed"]
    error_code: str | None

    def outcome(
        self,
        step_id: str,
        attempt_id: str,
        *,
        response_ref: str | None,
        retry_ref: str | None,
    ) -> ModelOutcome:
        if self.step_status == "completed":
            return ModelOutcome(step_id, "accepted", attempt_id, response_ref)
        if self.step_status == "retry_wait":
            return ModelOutcome(step_id, "retry_wait", attempt_id, retry_ref=retry_ref, error_code=self.error_code)
        if self.step_status == "superseded":
            return ModelOutcome(step_id, "stale", attempt_id, error_code="MODEL_CONTEXT_SUPERSEDED")
        return ModelOutcome(step_id, "fault", attempt_id, error_code=self.error_code or "MODEL_NOT_ADOPTED")


def decide_settlement(
    *,
    attempt_status: str,
    result_status: str,
    error_code: str | None,
    response_complete: bool,
    current: bool,
    owns_step: bool,
    already_accepted: bool,
    allow_adoption: bool,
    allow_retry: bool,
) -> AttemptSettlement:
    """Late cleanup can settle fees, but cannot reopen an unknown attempt."""
    status = result_status if attempt_status in {"reserved", "requesting"} else attempt_status
    if not current:
        return AttemptSettlement(status, "superseded", error_code)
    if status == "completed":
        if allow_adoption and response_complete and owns_step and not already_accepted:
            return AttemptSettlement(status, "completed", error_code)
    elif allow_retry and attempt_status != "unknown" and error_code in RETRYABLE_ERRORS:
        return AttemptSettlement(status, "retry_wait", error_code)
    return AttemptSettlement(status, "failed", error_code)
