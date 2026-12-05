"""Candidate C-owned workspace facts; persistence and admission belong to runtime."""

from dataclasses import dataclass
from typing import Literal, Protocol


class WorkspaceError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class FileIdentity:
    volume: int
    file_id: int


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
    """Trusted runtime verifies admission, persisted before-image and journal intent.

    A return permits only this exact plan. Exceptions prevent mutation. This is
    an injected capability, not a model-supplied approval flag or artifact ID.
    """

    def verify(self, plan: FileWritePlan) -> None: ...


@dataclass(frozen=True)
class FileWriteResult:
    status: Literal["applied", "not_applied", "unknown"]
    observation: FileSnapshot | None
    error_code: str | None


class WorkspacePort(Protocol):
    def inspect_file(self, path: str) -> FileObservation: ...

    def write_file(self, expected: FileSnapshot, content: bytes | None) -> FileWriteResult: ...
