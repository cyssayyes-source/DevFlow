"""File level rollback decisions that must preserve unowned workspace changes."""

from dataclasses import dataclass
from typing import Any, Literal

from devflow.workspaces.models import FileIdentity, FileSnapshot

FileState = tuple[str | None, str | None, str | None]
RollbackDisposition = Literal[
    "unchanged", "FILE_PRECONDITION_CHANGED", "UNATTRIBUTED_WORKSPACE_CHANGE",
]


@dataclass(frozen=True, slots=True)
class CheckpointFileState:
    sha256: str
    size: int
    file_identity: str
    parent_identity: str


def identity_key(identity: FileIdentity | None) -> str | None:
    """Return the persisted representation used by workspace file states."""
    return None if identity is None else f"{identity.volume}:{identity.file_id}"


def file_state(snapshot: FileSnapshot) -> FileState:
    return snapshot.sha256, identity_key(snapshot.identity), identity_key(snapshot.parent_identity)


def checkpoint_file_state(item: dict[str, Any] | None) -> CheckpointFileState | None:
    if item is None:
        return None
    return CheckpointFileState(item["sha256"], item["size"], item["file_identity"], item["parent_identity"])


def classify_unattributed_file(
    target: CheckpointFileState | None,
    latest: CheckpointFileState | None,
    current: FileSnapshot,
) -> RollbackDisposition:
    """Never write a path whose changes lack Agent file write evidence."""
    same_checkpoint_state = (
        target is None and latest is None
        or target is not None and latest is not None
        and (target.sha256, target.size) == (latest.sha256, latest.size)
    )
    matches_latest = (
        latest is None and not current.exists
        or latest is not None and file_state(current) == (
            latest.sha256, latest.file_identity, latest.parent_identity,
        )
    )
    if same_checkpoint_state:
        return "unchanged" if matches_latest else "FILE_PRECONDITION_CHANGED"
    return "UNATTRIBUTED_WORKSPACE_CHANGE"
