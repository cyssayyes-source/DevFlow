"""File level rollback decisions that must preserve unowned workspace changes."""

from collections.abc import Callable
import hashlib
from dataclasses import dataclass
from typing import Any, Literal

from contracts.execution_v2 import execution_from_wire, validate_file_write_binding
from contracts.validation import ContractError, loads
from devflow.application.workspace_protection.errors import protection_error
from devflow.application.workspace_protection.ports import WorkspaceFactory, WorkspaceProtectionWorkspace
from devflow.workspaces.models import FileIdentity, FileSnapshot, FileWritePlan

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


def snapshot_from_wire(item: dict[str, Any]) -> FileSnapshot:
    return FileSnapshot(
        path=item["path"],
        root_identity=FileIdentity(**item["root_identity"]),
        parent_identity=FileIdentity(**item["parent_identity"]),
        identity=None if item["identity"] is None else FileIdentity(**item["identity"]),
        exists=item["exists"],
        sha256=item["sha256"],
        size=item["size"],
    )


class _RollbackGuard:
    def __init__(self, plan: FileWritePlan) -> None:
        self.plan = plan
        self.used = False

    def verify(self, plan: FileWritePlan) -> None:
        if self.used or plan != self.plan:
            raise protection_error("PROTECTION_ROLLBACK_PLAN_CHANGED")
        self.used = True


def reverse_file(
    workspace: WorkspaceProtectionWorkspace,
    run_id: str,
    steps: list[Any],
    *,
    artifact: Callable[[str, str], bytes],
    workspace_factory: WorkspaceFactory,
) -> str:
    """Undo only a continuous chain of verified writes to this workspace and path."""
    if not steps or any(step["status"] != "applied" for step in steps):
        return "FILE_WRITE_UNVERIFIED"
    path = steps[-1]["path"]
    expected_post = None
    original = None
    for step in steps:
        raw_plan = loads(step["plan"])
        plan = execution_from_wire("FileWritePlan", raw_plan)
        expected = snapshot_from_wire(plan["expected"])
        if expected.path != path or step["path"] != path or expected.root_identity != workspace.root_identity:
            return "FILE_WRITE_UNVERIFIED"
        if expected_post is not None and expected_post != expected:
            return "INTERVENING_FILE_CHANGE"
        if original is None:
            original = expected
        evidence = loads(artifact(step["evidence_ref"], run_id))
        if evidence["file_change_id"] != step["id"] or evidence["status"] != "applied":
            return "FILE_WRITE_UNVERIFIED"
        try:
            validate_file_write_binding(raw_plan, evidence["result"])
        except ContractError:
            return "FILE_WRITE_UNVERIFIED"
        result = execution_from_wire("FileWriteResult", evidence["result"])
        if result["status"] != "applied" or result["observation"] is None:
            return "FILE_WRITE_UNVERIFIED"
        expected_post = snapshot_from_wire(result["observation"])
    current = workspace.inspect_file(path).snapshot
    if current != expected_post:
        return "FILE_PRECONDITION_CHANGED"
    first = steps[0]
    source = first["before_ref"]
    content = None if source is None else artifact(source, run_id)
    digest = None if content is None else hashlib.sha256(content).hexdigest()
    if original is None or digest != original.sha256 or (content is not None and len(content) != original.size):
        return "FILE_WRITE_UNVERIFIED"
    if digest == current.sha256:
        return "unchanged"
    guard = _RollbackGuard(FileWritePlan(current, digest, 0 if content is None else len(content)))
    write_result = workspace_factory(workspace.root, write_guard=guard).write_file(current, content)
    return "restored" if write_result.status == "applied" else write_result.error_code or "FILE_WRITE_UNVERIFIED"
