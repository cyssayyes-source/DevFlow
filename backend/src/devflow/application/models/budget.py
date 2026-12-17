"""Admission rules for bounded model attempts and run-wide accounting."""

from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.limits import CumulativeBudget

MAX_ACCOUNTING_INTEGER = 9007199254740991


def require_attempt_capacity(
    *,
    budget: CumulativeBudget | None,
    attempt_no: int,
    model_attempts: int,
    tokens: int,
    consumed_tokens: int,
    reserved_tokens: int,
    seconds: int,
    active_seconds: int,
    reserved_seconds: int,
) -> None:
    if budget is not None and (
        model_attempts >= budget.max_model_attempts
        or attempt_no > min(100, budget.max_attempts_per_step)
        or tokens + consumed_tokens + reserved_tokens > budget.max_total_tokens
        or seconds + active_seconds + reserved_seconds > budget.max_active_seconds
    ):
        raise AdmissionDenied("MODEL_BUDGET_EXHAUSTED")
    if (
        attempt_no > MAX_ACCOUNTING_INTEGER
        or model_attempts >= MAX_ACCOUNTING_INTEGER
        or tokens + consumed_tokens + reserved_tokens > MAX_ACCOUNTING_INTEGER
        or seconds + active_seconds + reserved_seconds > MAX_ACCOUNTING_INTEGER
    ):
        raise AdmissionDenied("MODEL_ACCOUNTING_CAPACITY_EXCEEDED")
