"""Read bounded repository rules for an authorized workspace-relative target."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.workspaces.policy import decode_text
from devflow.workspaces.policy import validate_relative_path
from devflow.workspaces.models import FileIdentity, WorkspaceError
from devflow.tools.native_types import Checkpoint, FileAccessGuard


_MAX_TARGET_DEPTH = 16
_MAX_RULE_BYTES = 32 * 1024
_MAX_TEXT_BYTES = 64 * 1024
_RULE_FILE = "AGENTS.md"

RuleStatus = Literal["available", "missing", "denied", "unavailable", "over_budget"]


@dataclass(frozen=True, slots=True)
class ProjectRule:
    path: str
    scope: str
    status: RuleStatus
    sha256: str | None = None
    # Raw repository data for a consumer to quote with its own trust boundary.
    text: str | None = None


@dataclass(frozen=True, slots=True)
class ProjectRuleSnapshot:
    workspace_id: str
    root_identity: FileIdentity
    target: str
    rules: tuple[ProjectRule, ...]
    version: Literal["workspace-rules.v1"] = "workspace-rules.v1"


class ProjectRuleSource:
    """Observe root-to-leaf rules using the caller's current workspace authority."""

    def __init__(self, workspace_id: str, root: str | Path, root_identity: FileIdentity, *,
                 access_guard: FileAccessGuard, checkpoint: Checkpoint) -> None:
        self._workspace_id = workspace_id
        self._root = root
        self._root_identity = root_identity
        self._access_guard = access_guard
        self._checkpoint = checkpoint

    def capture(self, target: str) -> ProjectRuleSnapshot:
        """Read a file's ancestor rules. A dot selects only the root rule."""
        parts = validate_relative_path(target, directory=True)
        if len(parts) > _MAX_TARGET_DEPTH:
            raise WorkspaceError("PATH_INVALID", "Project rule target is too deep.")
        if self._access_guard(target, "read") is not True:
            raise WorkspaceError("FILE_ACCESS_DENIED", "The rule target is outside the authorized scope.")
        self._checkpoint()
        workspace = WindowsWorkspace(self._root, max_file_bytes=_MAX_RULE_BYTES)
        if workspace.root_identity != self._root_identity:
            raise WorkspaceError("WORKSPACE_IDENTITY_CHANGED", "The registered workspace root has changed.")

        rules: list[ProjectRule] = []
        remaining = _MAX_TEXT_BYTES
        # Reserve space for the most specific applicable rules first.
        for depth in reversed(range(max(1, len(parts)))):
            self._checkpoint()
            scope = "/".join(parts[:depth]) or "."
            path = _RULE_FILE if depth == 0 else f"{scope}/{_RULE_FILE}"
            validate_relative_path(path)
            rule = self._read(workspace, path, scope, remaining)
            if rule.text is not None:
                remaining -= len(rule.text.encode("utf-8"))
            rules.append(rule)
        self._checkpoint()
        if self._access_guard(target, "read") is not True:
            raise WorkspaceError("FILE_ACCESS_DENIED", "The rule target is outside the authorized scope.")
        return ProjectRuleSnapshot(self._workspace_id, self._root_identity, target, tuple(reversed(rules)))

    def is_current(self, snapshot: ProjectRuleSnapshot) -> bool:
        """Check the full selection, including previously absent rule files."""
        if (snapshot.workspace_id, snapshot.root_identity) != (self._workspace_id, self._root_identity):
            return False
        try:
            return self.capture(snapshot.target) == snapshot
        except (OSError, WorkspaceError):
            return False

    def _read(self, workspace: WindowsWorkspace, path: str, scope: str, remaining: int) -> ProjectRule:
        if self._access_guard(path, "read") is not True:
            return ProjectRule(path, scope, "denied")
        try:
            observation = workspace.inspect_file(path)
        except FileNotFoundError:
            return ProjectRule(path, scope, "missing")
        except WorkspaceError as error:
            if error.code == "WORKSPACE_IDENTITY_CHANGED":
                raise
            return ProjectRule(path, scope, "over_budget" if error.code == "FILE_TOO_LARGE" else "unavailable")
        except OSError:
            return ProjectRule(path, scope, "unavailable")

        if observation.content is None:
            return ProjectRule(path, scope, "missing")
        if self._access_guard(path, "read") is not True:
            return ProjectRule(path, scope, "denied")
        sha256 = observation.snapshot.sha256
        try:
            text, _ = decode_text(observation.content)
        except WorkspaceError:
            return ProjectRule(path, scope, "unavailable", sha256)
        if len(text.encode("utf-8")) > remaining:
            return ProjectRule(path, scope, "over_budget", sha256)
        return ProjectRule(path, scope, "available", sha256, text)
