"""Stable failures raised when workspace protection cannot act safely."""

from devflow.workspaces.models import WorkspaceError


def protection_error(code: str) -> WorkspaceError:
    return WorkspaceError(code, "Workspace checkpoint protection could not complete safely.")
