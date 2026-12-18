"""Framework-independent workspace facts and write capabilities."""

from dataclasses import dataclass
import os
from pathlib import Path
from pathlib import PureWindowsPath
from typing import Any, Literal, Protocol


class WorkspaceError(RuntimeError):
    """A workspace operation cannot provide a safe result."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class FileIdentity:
    volume: int
    file_id: int


@dataclass(frozen=True, slots=True)
class WorkspaceRoot:
    """Verified canonical workspace directory identity supplied by infrastructure."""

    canonical_root: str
    identity: FileIdentity

    def __post_init__(self) -> None:
        path = PureWindowsPath(self.canonical_root)
        if (
            not path.is_absolute() or path.anchor.startswith("\\\\") or path == PureWindowsPath(path.anchor)
            or ".." in path.parts or not 1 <= len(self.canonical_root) <= 4096
            or not isinstance(self.identity, FileIdentity)
            or type(self.identity.volume) is not int or self.identity.volume < 0
            or type(self.identity.file_id) is not int or self.identity.file_id < 0
        ):
            raise WorkspaceError("WORKSPACE_IDENTITY_UNAVAILABLE", "A verified local workspace root is required.")

    @property
    def identity_key(self) -> str:
        return f"{self.identity.volume}:{self.identity.file_id}"


@dataclass(frozen=True)
class FileSnapshot:
    path: str
    root_identity: FileIdentity
    parent_identity: FileIdentity
    identity: FileIdentity | None
    exists: bool
    sha256: str | None
    size: int


@dataclass(frozen=True)
class FileObservation:
    snapshot: FileSnapshot
    content: bytes | None


@dataclass(frozen=True)
class FileWritePlan:
    expected: FileSnapshot
    after_sha256: str | None
    after_size: int


class WriteEvidenceGuard(Protocol):
    """Verify the persisted evidence for one authorized file mutation."""

    def verify(self, plan: FileWritePlan) -> None: ...


@dataclass(frozen=True)
class FileWriteResult:
    status: Literal["applied", "not_applied", "unknown"]
    observation: FileSnapshot | None
    error_code: str | None


class WorkspacePort(Protocol):
    def inspect_file(self, path: str) -> FileObservation: ...

    def write_file(self, expected: FileSnapshot, content: bytes | None) -> FileWriteResult: ...


class WorkspaceReader(Protocol):
    """Read-only workspace capability supplied by the infrastructure adapter."""

    @property
    def root_identity(self) -> FileIdentity: ...
    @property
    def root(self) -> Path: ...
    @property
    def max_file_bytes(self) -> int: ...
    def inspect_file(self, path: str) -> FileObservation: ...
    def scandir(self, path: str = ".") -> Any: ...
    def stat(self, path: str = ".") -> os.stat_result: ...
    def directory(self, path: str = ".") -> Any: ...
