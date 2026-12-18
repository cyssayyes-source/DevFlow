"""Budget arbitration without a graph, database, or real timers."""

from datetime import datetime, timedelta, timezone

import pytest

from devflow.application.runs.supervision import BudgetCheck, check_budget


@pytest.mark.parametrize(
    "reason,cancelled,expected",
    [
        (None, False, "RUN_ACTIVE_TIME_EXCEEDED"),
        ("RUN_DEADLINE_EXCEEDED", False, "RUN_DEADLINE_EXCEEDED"),
        ("RUN_ACTIVE_TIME_EXCEEDED", False, "RUN_ACTIVE_TIME_EXCEEDED"),
        ("OTHER", False, None),
        ("RUN_ACTIVE_TIME_EXCEEDED", True, None),
    ],
)
def test_simultaneous_limits(reason, cancelled, expected):
    now = datetime.now(timezone.utc)
    decision = check_budget(
        now=now,
        deadline=now,
        total_ns=1,
        limit_ns=1,
        interval_open=True,
        stop_reason=reason,
        cancelled=cancelled,
        flush_interval=0.25,
    )
    assert decision == BudgetCheck(0.25, expected)


@pytest.mark.parametrize(
    "limit,opened,seconds,expected",
    [
        (None, True, None, BudgetCheck(0.25)),
        (1, True, None, BudgetCheck(0.001)),
        (1, False, 0.1, BudgetCheck(0.1)),
        (None, False, 0, BudgetCheck(0.25, "RUN_DEADLINE_EXCEEDED")),
    ],
)
def test_next_wakeup(limit, opened, seconds, expected):
    now = datetime.now(timezone.utc)
    deadline = None if seconds is None else now + timedelta(seconds=seconds)
    assert (
        check_budget(
            now=now,
            deadline=deadline,
            total_ns=0,
            limit_ns=limit,
            interval_open=opened,
            stop_reason=None,
            cancelled=False,
            flush_interval=0.25,
        )
        == expected
    )
