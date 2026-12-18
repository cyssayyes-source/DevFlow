"""Pure invocation-gate decisions used by the native executor."""

from __future__ import annotations

from typing import Any

from devflow.tools.types import ReservedInvocation


def candidate_is_claimable(
    candidate: ReservedInvocation,
    expected: ReservedInvocation,
    *,
    already_claimed: bool,
    stopped: bool,
    row: Any | None,
) -> bool:
    """Require exact invocation bytes and a still-started durable reservation."""
    if already_claimed or stopped or candidate != expected:
        return False
    return row is not None and row["status"] == "started" and row["invocation"] == expected


def run_requires_stop(
    row: Any | None,
    invocation: ReservedInvocation,
    *,
    worker_id: str,
    healthy: bool,
    lease_held: bool,
    local_stop: bool,
) -> bool:
    """Fail closed when the durable run no longer owns this invocation."""
    if local_stop or not lease_held or not healthy or row is None:
        return True
    return bool(
        row["execution_epoch"] != invocation["execution_epoch"]
        or row["worker_id"] != worker_id
        or row["cancel_requested_at"] is not None
        or row["status"] != "running"
        or row["stop_reason"] is not None
    )
