"""Fail-closed Git observation profile with an injected supervised command port."""

import configparser
from dataclasses import dataclass
import hashlib
import io
from pathlib import Path
import re
import stat
import time
from typing import Callable

from devflow.runtime.ports.workspace import WorkspaceError
from .windows import WindowsWorkspace, validate_relative_path


GIT_ENVIRONMENT = {
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "NUL", "GIT_CONFIG_SYSTEM": "NUL",
    "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
    "GIT_LITERAL_PATHSPECS": "1", "GIT_PAGER": "cat", "LC_ALL": "C",
}
VERIFIED_GIT_VERSIONS = frozenset({"git version 2.53.0.windows.1"})


@dataclass(frozen=True)
class GitCommand:
    argv: tuple[str, ...]
    cwd: str
    environment_profile: str
    max_output_bytes: int
    timeout_seconds: int


@dataclass(frozen=True)
class GitCommandResult:
    stdout: bytes
    stderr: bytes
    exit_code: int | None
    tree_stopped: bool
    writers_drained: bool
    truncated: bool = False


@dataclass(frozen=True)
class GitObservation:
    observation: str
    profile_version: int
    git_version: str
    output: str
    head: str | None
    truncated: bool
    index_before_sha256: str | None
    index_after_sha256: str | None


def _validate_config(content: bytes) -> None:
    if len(content) > 65536:
        raise WorkspaceError("GIT_PROFILE_UNSUPPORTED", "Repository config exceeds the profile limit.")
    parser = configparser.RawConfigParser(interpolation=None, strict=True, delimiters=("=",),
                                         inline_comment_prefixes=("#", ";"), empty_lines_in_values=False)
    try:
        parser.read_file(io.StringIO(content.decode("utf-8-sig", errors="strict")))
    except (ValueError, UnicodeError, configparser.Error) as exc:
        raise WorkspaceError("GIT_PROFILE_UNSUPPORTED", "Repository config syntax is unsupported.") from exc
    allowed = {
        "core": {"repositoryformatversion", "filemode", "bare", "logallrefupdates", "symlinks", "ignorecase", "autocrlf", "eol"},
        "user": {"name", "email"},
        "remote": {"url", "fetch"},
        "branch": {"remote", "merge"},
    }
    if parser.defaults():
        raise WorkspaceError("GIT_PROFILE_UNSUPPORTED", "Default configuration sections are unsupported.")
    for section in parser.sections():
        match = re.fullmatch(r'(core|user|remote|branch)(?: "[^"\r\n]+")?', section, re.I)
        if not match:
            raise WorkspaceError("GIT_PROFILE_UNSUPPORTED", "Repository config contains an unsupported section.")
        category = match.group(1).lower()
        for key, value in parser.items(section, raw=True):
            if key not in allowed[category] or "\n" in value or "\r" in value or "\\" in value:
                raise WorkspaceError("GIT_PROFILE_UNSUPPORTED", "Repository config contains unsupported settings.")
            if category == "core":
                constraints = {
                    "repositoryformatversion": {"0"}, "bare": {"false"},
                    "filemode": {"true", "false"}, "logallrefupdates": {"true", "false"},
                    "symlinks": {"true", "false"}, "ignorecase": {"true", "false"},
                    "autocrlf": {"true", "false", "input"}, "eol": {"lf", "crlf", "native"},
                }
                if value.lower() not in constraints[key]:
                    raise WorkspaceError("GIT_PROFILE_UNSUPPORTED", "Repository config value is unsupported.")


class GitObserver:
    """The runner must bind every fixed command to runtime admission and a Job.

    No default runner is supplied: this object cannot turn a string reservation
    into authority. Its environment profile must equal GIT_ENVIRONMENT plus the
    execution backend's minimal Windows system environment.
    """

    def __init__(self, workspace: WindowsWorkspace, *, executable: str,
                 executable_sha256: str, runner: Callable[[GitCommand], GitCommandResult],
                 environment_profile: str = "git_observation_v1") -> None:
        self.workspace = workspace
        self.executable = Path(executable)
        if not self.executable.is_absolute() or self.executable.is_relative_to(workspace.root):
            raise WorkspaceError("GIT_PROFILE_UNSUPPORTED", "Git must be a trusted absolute executable outside the workspace.")
        self.executable_sha256 = executable_sha256
        self.runner = runner
        self.environment_profile = environment_profile

    def _run(self, args: tuple[str, ...], limit: int) -> GitCommandResult:
        command = GitCommand((str(self.executable), "--no-pager", "--no-optional-locks", "--literal-pathspecs",
                              "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
                              "-c", "core.hooksPath=NUL", "-c", "maintenance.auto=false",
                              "-c", "gc.auto=0", "-c", "submodule.recurse=false",
                              "-c", "protocol.allow=never", *args),
                             str(self.workspace.root), self.environment_profile, limit, 30)
        result = self.runner(command)
        if not isinstance(result, GitCommandResult):
            raise WorkspaceError("GIT_OBSERVATION_FAILED", "Git runner returned an invalid observation.")
        if (result.tree_stopped is not True or result.writers_drained is not True
                or type(result.exit_code) is not int or not 0 <= result.exit_code <= 0xFFFFFFFF):
            raise WorkspaceError("GIT_STOP_UNVERIFIED", "Git process and output writers have not been verified stopped.")
        if type(result.stdout) is not bytes or type(result.stderr) is not bytes or type(result.truncated) is not bool:
            raise WorkspaceError("GIT_OBSERVATION_FAILED", "Git runner returned invalid output facts.")
        if len(result.stdout) + len(result.stderr) > limit:
            raise WorkspaceError("GIT_OUTPUT_LIMIT", "Runner violated the output limit.")
        return result

    def _index_hash(self) -> str | None:
        return self.workspace.inspect_file(".git/index").snapshot.sha256

    def _check_metadata(self) -> None:
        for name in (".git/config.worktree", ".git/commondir", ".git/shallow", ".git/objects/info/alternates",
                     ".git/objects/info/http-alternates", ".git/info/grafts"):
            # Missing ancestor directories are absent metadata, not a Git fallback.
            try:
                exists = self.workspace.inspect_file(name).snapshot.exists
            except FileNotFoundError:
                exists = False
            if exists:
                raise WorkspaceError("GIT_PROFILE_UNSUPPORTED", "Repository metadata requires an unsupported profile.")
        count = 0
        started = time.monotonic()
        pending = ["."]
        try:
            while pending:
                directory = pending.pop()
                with self.workspace.scandir(directory) as entries:
                    for name in entries:
                        count += 1
                        if count > 100000 or time.monotonic() - started > 5:
                            raise WorkspaceError("GIT_PROFILE_UNSUPPORTED", "Repository scan exceeds the profile limit.")
                        path = name if directory == "." else directory + "/" + name
                        attributes = entries.stat(name)
                        if (getattr(attributes, "st_file_attributes", 0) & 0x400
                                or stat.S_ISREG(attributes.st_mode) and attributes.st_nlink != 1):
                            raise WorkspaceError("GIT_PROFILE_UNSUPPORTED", "Repository metadata contains links.")
                        if path.startswith(".git/") and name.endswith(".promisor"):
                            raise WorkspaceError("GIT_PROFILE_UNSUPPORTED", "Partial clone metadata is unsupported.")
                        if stat.S_ISDIR(attributes.st_mode):
                            pending.append(path)
        except OSError as error:
            raise WorkspaceError("GIT_PROFILE_UNSUPPORTED", "Repository scan could not be completed.") from error

    def observe(self, observation: str, paths: tuple[str, ...] = (), *, max_output_bytes: int = 1048576) -> GitObservation:
        if observation not in {"status", "diff_worktree", "diff_index", "head"}:
            raise WorkspaceError("GIT_ARGUMENT_INVALID", "Unknown Git observation.")
        if type(max_output_bytes) is not int or not 1 <= max_output_bytes <= 1048576 or len(paths) > 100 or len(set(paths)) != len(paths):
            raise WorkspaceError("GIT_ARGUMENT_INVALID", "Invalid Git observation limits.")
        if observation == "head" and paths:
            raise WorkspaceError("GIT_ARGUMENT_INVALID", "Head observation cannot take paths.")
        for path in paths:
            validate_relative_path(path)
            # Any existing file in a path filter must pass the same identity policy.
            try:
                directory = stat.S_ISDIR(self.workspace.stat(path).st_mode)
            except FileNotFoundError:
                directory = False
            if directory:
                with self.workspace.directory(path):
                    pass
            else:
                self.workspace.inspect_file(path)
        if self.executable.stat().st_size > 64 * 1024 * 1024 or hashlib.sha256(self.executable.read_bytes()).hexdigest() != self.executable_sha256:
            raise WorkspaceError("GIT_PROFILE_UNSUPPORTED", "Trusted Git executable changed.")
        with self.workspace.directory(".git"):
            with self.workspace.locked_file(".git/config") as config:
                _validate_config(config)
                self._check_metadata()
                version_result = self._run(("--version",), 4096)
                version = version_result.stdout.decode("ascii", errors="strict").strip()
                if version_result.exit_code or version_result.truncated or version not in VERIFIED_GIT_VERSIONS:
                    raise WorkspaceError("GIT_PROFILE_UNSUPPORTED", "Git version has not passed this profile's acceptance tests.")
                before = self._index_hash()
                head_result = self._run(("rev-parse", "--verify", "--quiet", "HEAD"), 4096)
                head = head_result.stdout.decode("ascii", errors="strict").strip() or None
                if head_result.truncated or head_result.exit_code not in (0, 1) or (head is not None and not re.fullmatch(r"[0-9a-f]{40}", head)):
                    raise WorkspaceError("GIT_OBSERVATION_FAILED", "Git HEAD could not be verified.")
                if observation == "head":
                    result = head_result
                elif observation == "status":
                    result = self._run(("status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=all", "--", *paths), max_output_bytes)
                else:
                    args: tuple[str, ...] = ("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=all", "--no-color")
                    if observation == "diff_index":
                        args += ("--cached",)
                    result = self._run((*args, "--", *paths), max_output_bytes)
                after = self._index_hash()
                if before != after:
                    raise WorkspaceError("GIT_INDEX_CHANGED", "Index changed during observation.")
                if result.exit_code != 0 and not (observation == "head" and result.exit_code == 1):
                    raise WorkspaceError("GIT_OBSERVATION_FAILED", "Git observation did not complete successfully.")
                raw = result.stdout[:max_output_bytes]
                truncated = result.truncated or len(result.stdout) > max_output_bytes
                try:
                    output = raw.decode("utf-8", errors="strict")
                except UnicodeError as exc:
                    raise WorkspaceError("GIT_OUTPUT_ENCODING_UNSUPPORTED", "Git output is not valid UTF-8.") from exc
                return GitObservation(observation, 1, version, output, head, truncated,
                                      before, after)
