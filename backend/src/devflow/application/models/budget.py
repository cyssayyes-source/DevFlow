"""Admission rules for bounded model attempts and run-wide accounting."""

from typing import Any, cast

from contracts.validation import validate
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


def token_charge(usage: dict[str, Any], reservation: int) -> int:
    """Release unused reservation only for measured usage, including revised evidence."""
    validate("modules.schema.json", usage, "ModelUsage", version=2)
    cached, inputs = usage["cached_input_tokens"], usage["input_tokens"]
    if cached is not None and inputs is not None and cached > inputs:
        raise ValueError("Cached tokens exceed total input tokens")
    observed = (inputs or 0) + (usage["output_tokens"] or 0)
    amount = observed if usage["measurement_quality"] == "measured" else max(reservation, observed)
    if amount > MAX_ACCOUNTING_INTEGER:
        raise ValueError("Token accounting exceeds supported range")
    return cast(int, amount)


def revised_token_charge(
    usage: dict[str, Any], reservation: int, *, revision: int, previous_revision: int, previous_quality: str,
) -> int:
    if revision != previous_revision + 1:
        raise AdmissionDenied("MODEL_USAGE_REVISION_CONFLICT")
    if previous_quality == "measured" and usage["measurement_quality"] != "measured":
        raise AdmissionDenied("MODEL_USAGE_QUALITY_REGRESSION")
    return token_charge(usage, reservation)
