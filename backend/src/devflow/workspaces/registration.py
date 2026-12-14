"""Trusted, read-only Windows directory observations for workspace registration."""

from pathlib import Path, PureWindowsPath
import re

from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.workspaces.policy import validate_relative_path
from devflow.runtime.ports.workspace import WorkspaceError
from devflow.workspaces.service import WorkspaceRoot


def _local_path(value: str) -> Path:
    if type(value) is not str or not 1 <= len(value) <= 4096:
        raise WorkspaceError("WORKSPACE_ROOT_INVALID", "A bounded local directory path is required.")
    normalized = value.replace("\\", "/")
    if not re.fullmatch(r"[A-Za-z]:/.+", normalized):
        raise WorkspaceError("WORKSPACE_ROOT_INVALID", "A local absolute directory below a volume is required.")
    # Validate before pathlib/abspath can erase traversal or Win32 aliases.
    for component in normalized[3:].split("/"):
        validate_relative_path(component)
    return Path(value)


def _observe(path: Path) -> WorkspaceRoot:
    try:
        adapter = WindowsWorkspace(path)
        # The native adapter verifies every component first. Resolution here
        # only detects additional drive aliases; it never supplies identity.
        if PureWindowsPath(path.resolve(strict=True)) != PureWindowsPath(adapter.root):
            raise WorkspaceError("PATH_ALIAS_UNSUPPORTED", "Use the original local directory path.")
        with adapter.directory():
            return WorkspaceRoot(str(adapter.root), adapter.root_identity)
    except FileNotFoundError as error:
        raise WorkspaceError("WORKSPACE_ROOT_NOT_FOUND", "Workspace directory does not exist.") from error
    except OSError as error:
        raise WorkspaceError("WORKSPACE_ROOT_UNAVAILABLE", "Workspace directory could not be verified.") from error


def _overlap(first: str, second: str) -> bool:
    left, right = PureWindowsPath(first), PureWindowsPath(second)
    return left == right or left in right.parents or right in left.parents


class WindowsWorkspaceObserver:
    """Observe a selected directory without reading files or granting execution.

    Protected roots are trusted composition inputs, observed when this object is
    built and reverified on every call. The returned identity is a point-in-time
    fact; execution must verify the stored identity again.
    """

    def __init__(self, *, protected_roots: tuple[Path, ...]) -> None:
        self._protected = tuple(_observe(_local_path(str(root))) for root in protected_roots)

    def __call__(self, root: str) -> WorkspaceRoot:
        path = _local_path(root)
        for protected in self._protected:
            if _overlap(str(path), protected.canonical_root):
                raise WorkspaceError("WORKSPACE_ROOT_PROTECTED", "Workspace overlaps an application directory.")
            current = _observe(Path(protected.canonical_root))
            if current.identity != protected.identity:
                raise WorkspaceError("WORKSPACE_PROTECTION_CHANGED", "Protected directory identity changed.")
        observed = _observe(path)
        if any(observed.identity == protected.identity for protected in self._protected):
            raise WorkspaceError("WORKSPACE_ROOT_PROTECTED", "Workspace overlaps an application directory.")
        return observed
