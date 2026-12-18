"""Model retry scheduling and resolution against transaction-bound evidence."""

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Literal

from devflow.application.common.errors import AdmissionDenied
from devflow.application.models.retry import RetryAfter

Disposition = Literal["wait", "ready", "superseded"]
RETRYABLE_ERRORS = frozenset({
    "MODEL_RATE_LIMITED", "MODEL_SERVICE_ERROR", "MODEL_CONNECTION_ERROR", "MODEL_TIMEOUT",
    "MODEL_RESPONSE_INCOMPLETE", "MODEL_STREAM_INTERRUPTED", "MODEL_STREAM_INCOMPLETE",
})
_SOURCE_CHANGES = frozenset({"CONTEXT_SOURCE_CHANGED", "CONTEXT_SOURCE_EXPIRED", "CONTEXT_SUPERSEDED"})
_AGENT_CHANGES = frozenset({"AGENT_PLAN_SUPERSEDED", "AGENT_EVIDENCE_SUPERSEDED"})
_SUPERSESSION_REASONS = _SOURCE_CHANGES | _AGENT_CHANGES | {"MODEL_CONTEXT_SUPERSEDED", "CONTEXT_SOURCE_INVALIDATED"}


def schedule_retry(
    *, settled_at: datetime, attempt_no: int, jitter: float, retry_after: RetryAfter | None,
) -> tuple[datetime, float]:
    """Return the dispatch deadline and accounting charge from the same backoff."""
    if not 0 <= jitter <= 1:
        raise ValueError("Retry jitter must be between zero and one")
    delay = min(60.0, float(2 ** min(attempt_no - 1, 6))) * (0.5 + 0.5 * jitter)
    deadline = settled_at + timedelta(seconds=delay)
    if retry_after is not None:
        deadline = max(deadline, retry_after.received_at + timedelta(seconds=retry_after.delay_seconds))
        delay = (deadline - settled_at).total_seconds()
    return deadline, delay


def retry_due(now: datetime, retry_at: str) -> bool:
    return now >= datetime.fromisoformat(retry_at.replace("Z", "+00:00"))


def require_retry_reason(disposition: Disposition, reason: str | None) -> None:
    if disposition == "superseded":
        if reason not in _SUPERSESSION_REASONS:
            raise ValueError("Original retry reason differs")
    elif reason is not None:
        raise ValueError("Original retry reason differs")


def resolve_retry(
    *,
    received_input_seq: int,
    applied_input_seq: int,
    context_revision: int,
    expected_input_seq: int,
    expected_revision: int,
    check_source: Callable[[], None],
    invalidation_proven: Callable[[], bool],
    require_agent_change: Callable[[str], None],
    clock: Callable[[], datetime],
    retry_at: str,
) -> tuple[Disposition, str | None]:
    """Only a proven source or input change can retire an authorized retry."""
    if (received_input_seq, applied_input_seq, context_revision) != (
        expected_input_seq, expected_input_seq, expected_revision,
    ):
        return "superseded", "MODEL_CONTEXT_SUPERSEDED"
    try:
        check_source()
    except AdmissionDenied as error:
        if error.code == "CONTEXT_SOURCE_INVALIDATED":
            if not invalidation_proven():
                raise
        elif error.code in _AGENT_CHANGES:
            require_agent_change(error.code)
        elif error.code not in _SOURCE_CHANGES:
            raise
        return "superseded", error.code
    return ("ready" if retry_due(clock(), retry_at) else "wait"), None
