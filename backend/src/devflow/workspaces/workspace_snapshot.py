"""Compatibility exports for bounded build-entry workspace observations."""

from devflow.infrastructure.workspace.workspace_snapshot import (
    BuildEntry as BuildEntry,
    WorkspaceSnapshot as WorkspaceSnapshot,
    capture_workspace_snapshot as capture_workspace_snapshot,
)

__all__ = ["BuildEntry", "WorkspaceSnapshot", "capture_workspace_snapshot"]
