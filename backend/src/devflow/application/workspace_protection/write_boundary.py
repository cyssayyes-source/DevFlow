"""Checkpoint lifecycle shared by every workspace-writing tool adapter."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from devflow.application.workspace_protection.ports import WorkspaceWriteProtection


@contextmanager
def protected_workspace_write(
    protection: WorkspaceWriteProtection | None,
    run_id: str,
    call_id: str,
    paths: tuple[str, ...],
) -> Iterator[None]:
    """Bracket a possibly mutating operation with durable before/after states.

    A failed before checkpoint prevents the operation from starting. The after
    checkpoint runs for successful, failed, cancelled, and indeterminate exits.
    """
    if protection is not None:
        protection.before(run_id, call_id, paths)
    try:
        yield
    finally:
        if protection is not None:
            protection.after(run_id, call_id)
