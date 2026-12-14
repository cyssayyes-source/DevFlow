"""Discover bounded build entry points using existing workspace read authority."""

from dataclasses import dataclass
from pathlib import PurePosixPath

from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.workspaces.policy import validate_relative_path
from devflow.runtime.ports.workspace import FileIdentity, WorkspaceError
from devflow.tools.native_types import Checkpoint, FileAccessGuard


_MAX_ENTRY_BYTES = 16 * 1024
_MAX_NEARBY_SCOPES = 2
_ECOSYSTEMS = (
    ("Python", (".py", ".pyi"), ("pyproject.toml", "requirements.txt")),
    ("JavaScript", (".js", ".jsx", ".mjs", ".cjs"), ("package.json",)),
    ("TypeScript", (".ts", ".tsx", ".mts", ".cts"), ("package.json", "tsconfig.json")),
    ("Go", (".go",), ("go.mod",)),
    ("Rust", (".rs",), ("Cargo.toml",)),
    ("Java", (".java",), ("pom.xml", "build.gradle")),
)


@dataclass(frozen=True, slots=True)
class BuildEntry:
    path: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class WorkspaceSnapshot:
    workspace_id: str
    canonical_root: str
    root_identity: FileIdentity
    target: str
    language_hint: str
    build_entries: tuple[BuildEntry, ...]


def capture_workspace_snapshot(workspace_id: str, canonical_root: str, root_identity: FileIdentity, target: str, *,
                               access_guard: FileAccessGuard, checkpoint: Checkpoint) -> WorkspaceSnapshot | None:
    """Probe exact file names at the root and up to two nearby ancestor directories."""
    parts = validate_relative_path(target)
    suffix = PurePosixPath(parts[-1]).suffix.casefold()
    ecosystem = next(((language, markers) for language, extensions, markers in _ECOSYSTEMS
                      if suffix in extensions), None)
    if ecosystem is None:
        return None
    checkpoint()
    if access_guard(target, "read") is not True:
        raise WorkspaceError("FILE_ACCESS_DENIED", "The snapshot target is outside the authorized scope.")
    workspace = WindowsWorkspace(canonical_root, max_file_bytes=_MAX_ENTRY_BYTES)
    if workspace.root_identity != root_identity:
        raise WorkspaceError("WORKSPACE_IDENTITY_CHANGED", "The registered workspace root has changed.")

    language, markers = ecosystem
    scopes = range(len(parts) - 1, max(0, len(parts) - 1 - _MAX_NEARBY_SCOPES), -1)
    entries: list[BuildEntry] = []
    for depth in (*scopes, 0):
        for marker in markers:
            path = "/".join((*parts[:depth], marker))
            checkpoint()
            try:
                validate_relative_path(path)
                if access_guard(path, "read") is not True:
                    continue
                observed = workspace.inspect_file(path).snapshot
            except WorkspaceError as error:
                if error.code == "WORKSPACE_IDENTITY_CHANGED":
                    raise
                continue
            except OSError:
                continue
            if observed.sha256 is not None and access_guard(path, "read") is True:
                entries.append(BuildEntry(path, observed.sha256, observed.size))
    checkpoint()
    if access_guard(target, "read") is not True:
        raise WorkspaceError("FILE_ACCESS_DENIED", "The snapshot target is outside the authorized scope.")
    # Without an observed entry the extension contributes no additional project evidence.
    if not entries:
        return None
    return WorkspaceSnapshot(workspace_id, str(workspace.root), root_identity, target, language, tuple(entries))
