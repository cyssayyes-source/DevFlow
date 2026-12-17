"""New terminal names over the existing reserved foreground and Git profiles."""

from __future__ import annotations

from contextlib import AbstractContextManager, ExitStack
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import stat
from typing import Any, Protocol

from contracts.validation import validate
from devflow.infrastructure.workspace.git import GitObserver
from devflow.application.tool_execution.ports import GitObservation
from devflow.workspaces.policy import validate_relative_path
from devflow.application.tool_execution.ports import ExecutionReservation, ExecutionSpec, ExecutionWorkspace
from devflow.tools.types import ArtifactRef
from devflow.workspaces.models import WorkspaceError

from .executor import ExecutionControl
from .native_types import Checkpoint, FileAccessGuard, NativeObservation
from .process import ForegroundProcessTool, ProcessFacts
from .terminal_contracts import validate_terminal_arguments


class ExecuteShellTool:
    """Foreground only; the existing backend still verifies the exact reservation."""

    def __init__(self, process: ForegroundProcessTool) -> None:
        self._process = process

    def prepare(self, arguments: dict[str, Any], workspace: ExecutionWorkspace, *,
                call_id: str, reservation_id: str,
                environment_profile_ref: str = "minimal.v1") -> ExecutionSpec:
        arguments = deepcopy(arguments)
        validate_terminal_arguments("execute_shell", arguments)
        return self._process.prepare(arguments, workspace, call_id=call_id,
            reservation_id=reservation_id, environment_profile_ref=environment_profile_ref)

    async def execute(self, spec: ExecutionSpec, reservation: ExecutionReservation,
                      control: ExecutionControl) -> ProcessFacts:
        return await self._process.execute(spec, reservation, control)


def _git_evidence(result: GitObservation, paths: list[str]) -> dict[str, Any]:
    return {"profile_version": result.profile_version, "git_version": result.git_version,
            "head": result.head, "index_before_sha256": result.index_before_sha256,
            "index_after_sha256": result.index_after_sha256, "paths": list(paths),
            "output_sha256": hashlib.sha256(result.output.encode("utf-8")).hexdigest(),
            "atomic_snapshot": False}


def _status_entries(output: str, checkpoint: Checkpoint) -> list[dict[str, Any]]:
    if not output:
        return []
    if not output.endswith("\x00"):
        raise WorkspaceError("GIT_STATUS_INVALID", "Status output has an incomplete record.")
    records = iter(output[:-1].split("\x00"))
    entries: list[dict[str, Any]] = []
    for record in records:
        checkpoint()
        if len(entries) >= 10000:
            raise WorkspaceError("GIT_STATUS_LIMIT", "Status inventory exceeds the entry limit.")
        if len(record) < 4 or record[2] != " ":
            raise WorkspaceError("GIT_STATUS_INVALID", "Status record is malformed.")
        index, worktree, path = record[0], record[1], record[3:]
        if any(code not in " MADRCUT?!" for code in (index, worktree)) or (index == " " and worktree == " "):
            raise WorkspaceError("GIT_STATUS_INVALID", "Status record has unsupported change codes.")
        if (index in "?!" or worktree in "?!") and index + worktree not in {"??", "!!"}:
            raise WorkspaceError("GIT_STATUS_INVALID", "Status record has conflicting change codes.")
        validate_relative_path(path)
        original: str | None = None
        if index in "RC" or worktree in "RC":
            original = next(records, None)
            if original is None:
                raise WorkspaceError("GIT_STATUS_INVALID", "Rename source is missing.")
            validate_relative_path(original)
        entries.append({"path": path, "original_path": original, "index_status": index,
                        "worktree_status": worktree, "staged": index not in " ?!",
                        "unstaged": worktree not in " ?!", "untracked": index + worktree == "??"})
    return entries


@dataclass(frozen=True)
class GitDiffFacts:
    """Runtime publishes these restricted bytes before committing the observation."""

    raw_diff: bytes
    comparison: str
    paths: tuple[str, ...]
    head: str | None
    index_before_sha256: str | None
    index_after_sha256: str | None
    profile_version: int
    git_version: str
    truncated: bool

    def native_observation(self, raw_diff_ref: ArtifactRef) -> NativeObservation:
        validate("tools.schema.json", raw_diff_ref, "ArtifactRef")
        sha256 = hashlib.sha256(self.raw_diff).hexdigest()
        if (raw_diff_ref["classification"] != "restricted_raw" or raw_diff_ref["sha256"] != sha256
                or raw_diff_ref["size_bytes"] != len(self.raw_diff)):
            raise WorkspaceError("ARTIFACT_INTEGRITY_FAILED", "Diff artifact differs from captured bytes.")
        return NativeObservation({"comparison": self.comparison, "paths": list(self.paths),
            "diff_ref": deepcopy(raw_diff_ref), "head": self.head,
            "base_kind": "index" if self.comparison == "worktree" else "head",
            "index_sha256": self.index_before_sha256},
            {"output_sha256": sha256, "output_bytes": len(self.raw_diff),
             "index_before_sha256": self.index_before_sha256, "index_after_sha256": self.index_after_sha256,
             "profile_version": self.profile_version, "git_version": self.git_version,
             "atomic_snapshot": False, "complete": not self.truncated}, self.truncated)


class ExactGitDiffScope(Protocol):
    def hold(self, comparison: str, paths: tuple[str, ...]) -> AbstractContextManager[None]:
        """Verify and retain exact tracked-file scope throughout the observation.

        The trusted owner binds this capability to the original workspace and
        comparison sources. It must reject historical directory pathspecs and
        prevent HEAD/index changes from expanding paths while Git reads content.
        A successful return from an ordinary stat or model assertion is not proof.
        """
        ...


class GitTools:
    """Use C's fixed profile with an invocation-scoped read/list capability.

    Diff v1 requires existing files and a trusted comparison-scope lease. Windows
    file handles retain the current paths; the owner must also bind Git history.
    """

    def __init__(self, observer: GitObserver, *, access_guard: FileAccessGuard,
                 checkpoint: Checkpoint, diff_scope: ExactGitDiffScope | None = None) -> None:
        if not callable(access_guard) or not callable(checkpoint):
            raise TypeError("Git observations require scoped access and cancellation checks")
        self._observer = observer
        self._guard = access_guard
        self._check = checkpoint
        self._diff_scope = diff_scope

    def git_status(self, arguments: dict[str, Any]) -> NativeObservation:
        arguments = deepcopy(arguments)
        validate_terminal_arguments("git_status", arguments)
        self._check()
        for path in arguments["paths"] or ["."]:
            if self._guard(path, "list") is not True:
                raise WorkspaceError("FILE_ACCESS_DENIED", "Status scope is not authorized.")
        result = self._observer.observe("status", tuple(arguments["paths"]),
                                        max_output_bytes=arguments["max_output_bytes"])
        self._check()
        if result.truncated:
            raise WorkspaceError("GIT_OUTPUT_LIMIT", "Status output is incomplete; narrow its file scope.")
        entries = _status_entries(result.output, self._check)
        visible: list[dict[str, Any]] = []
        excluded = 0
        omitted = 0
        for entry in entries:
            self._check()
            if (self._guard(entry["path"], "list") is not True
                    or entry["original_path"] is not None and self._guard(entry["original_path"], "list") is not True):
                excluded += 1
            elif len(visible) < arguments["max_entries"]:
                visible.append(entry)
            else:
                omitted += 1
        truncated = bool(excluded or omitted)
        return NativeObservation({"entries": visible, "head": result.head,
            "coverage": {"complete": not truncated, "excluded_entries": excluded, "omitted_entries": omitted}},
            _git_evidence(result, arguments["paths"]), truncated)

    def git_diff(self, arguments: dict[str, Any]) -> GitDiffFacts:
        arguments = deepcopy(arguments)
        validate_terminal_arguments("git_diff", arguments)
        for path in arguments["paths"]:
            self._check()
            if self._guard(path, "read") is not True:
                raise WorkspaceError("FILE_ACCESS_DENIED", "Diff file is not authorized for content reads.")
            try:
                info = self._observer.workspace.stat(path)
            except FileNotFoundError as exc:
                raise WorkspaceError("GIT_DIFF_SCOPE_UNVERIFIED",
                    "A missing target cannot be verified as one tracked file.") from exc
            else:
                if not stat.S_ISREG(info.st_mode):
                    raise WorkspaceError("GIT_ARGUMENT_INVALID", "Diff v1 requires exact file paths.")
        if self._diff_scope is None:
            raise WorkspaceError("GIT_DIFF_SCOPE_UNVERIFIED", "A trusted Git comparison-scope lease is required.")
        with ExitStack() as retained:
            total_image_bytes = 0
            for path in arguments["paths"]:
                self._check()
                try:
                    content = retained.enter_context(self._observer.workspace.locked_file(path))
                except FileNotFoundError as exc:
                    raise WorkspaceError("GIT_DIFF_SCOPE_UNVERIFIED",
                        "Diff target changed before its file handle was retained.") from exc
                total_image_bytes += len(content)
                if total_image_bytes > 32 * 1024 * 1024:
                    raise WorkspaceError("GIT_DIFF_SCOPE_LIMIT", "Retained file images exceed the diff scope limit.")
            retained.enter_context(self._diff_scope.hold(arguments["comparison"], tuple(arguments["paths"])))
            self._check()
            result = self._observer.observe("diff_" + arguments["comparison"], tuple(arguments["paths"]),
                                            max_output_bytes=arguments["max_output_bytes"])
            self._check()
        return GitDiffFacts(result.output.encode("utf-8"), arguments["comparison"], tuple(arguments["paths"]),
            result.head, result.index_before_sha256, result.index_after_sha256,
            result.profile_version, result.git_version, result.truncated)
