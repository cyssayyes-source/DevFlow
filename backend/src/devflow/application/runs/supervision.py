"""Decide when an active run needs failure settlement or another budget check."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal


@dataclass(frozen=True, slots=True)
class BudgetCheck:
    delay: float
    failure: Literal["RUN_ACTIVE_TIME_EXCEEDED", "RUN_DEADLINE_EXCEEDED"] | None = None


def check_budget(
    *,
    now: datetime,
    deadline: datetime | None,
    total_ns: int,
    limit_ns: int | None,
    interval_open: bool,
    stop_reason: str | None,
    cancelled: bool,
    flush_interval: float,
) -> BudgetCheck:
    """A recorded stop wins over new limits. Cancellation owns its own drain."""
    if cancelled:
        return BudgetCheck(flush_interval)
    if stop_reason == "RUN_ACTIVE_TIME_EXCEEDED":
        return BudgetCheck(flush_interval, "RUN_ACTIVE_TIME_EXCEEDED")
    if stop_reason == "RUN_DEADLINE_EXCEEDED":
        return BudgetCheck(flush_interval, "RUN_DEADLINE_EXCEEDED")
    if stop_reason is not None:
        return BudgetCheck(flush_interval)

    if limit_ns is not None and total_ns >= limit_ns:
        return BudgetCheck(flush_interval, "RUN_ACTIVE_TIME_EXCEEDED")
    delay = flush_interval
    if deadline is not None:
        if now >= deadline:
            return BudgetCheck(flush_interval, "RUN_DEADLINE_EXCEEDED")
        delay = min(delay, max(0.001, (deadline - now).total_seconds()))
    if limit_ns is not None and interval_open:
        delay = min(delay, max(0.001, (limit_ns - total_ns) / 1_000_000_000))
    return BudgetCheck(delay)
