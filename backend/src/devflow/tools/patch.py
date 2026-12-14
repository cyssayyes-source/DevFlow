"""Bounded unified-diff preflight; runtime owns journal ordering and each write."""

from dataclasses import dataclass
import hashlib
from io import StringIO
from typing import Any, NoReturn

from contracts.tools import validate_tool_arguments
from devflow.infrastructure.workspace.windows import decode_text
from devflow.workspaces.policy import validate_relative_path
from devflow.runtime.ports.workspace import FileObservation, FileWritePlan, WorkspaceError, WorkspacePort

from .native_types import Checkpoint, FileAccessGuard


@dataclass(frozen=True)
class PreparedFilePatch:
    operation: str
    before: FileObservation
    after: bytes | None
    plan: FileWritePlan


@dataclass(frozen=True)
class PreparedPatch:
    files: tuple[PreparedFilePatch, ...]
    total_image_bytes: int


def _fail(message: str) -> NoReturn:
    raise WorkspaceError("PATCH_INVALID", message)


def _parse(patch: str, path: str, operation: str) -> Any:
    try:
        from unidiff import PatchSet, UnidiffParseError
        from unidiff.constants import RE_HUNK_HEADER
    except ImportError as exc:
        raise WorkspaceError("EXECUTION_CAPABILITY_UNAVAILABLE", "unidiff 0.7.5 is required.") from exc
    try:
        parsed = PatchSet(StringIO(patch))
    except (UnidiffParseError, ValueError, UnboundLocalError, AttributeError) as exc:
        raise WorkspaceError("PATCH_INVALID", "Malformed unified diff.") from exc
    if len(parsed) != 1:
        _fail("Exactly one file is required per operation.")
    file = parsed[0]
    if file.is_binary_file or file.patch_info or not file:
        _fail("Only plain text unified diffs are supported.")
    source = "/dev/null" if operation == "create" else f"a/{path}"
    if file.source_file not in ({source} if operation == "create" else {source, path}):
        _fail("Patch source does not match the operation.")
    if file.target_file not in {f"b/{path}", path}:
        _fail("Patch target does not match the operation.")
    if file.source_timestamp or file.target_timestamp:
        _fail("Header timestamps are unsupported.")
    # unidiff accepts some trailing metadata. Account for every input byte so
    # ignored syntax, extra headers and mode/rename instructions cannot pass.
    lines = patch.splitlines(keepends=True)
    rebuilt = lines[:2]
    if len(lines) < 3 or not lines[0].startswith("--- ") or not lines[1].startswith("+++ "):
        _fail("Expected source and target headers.")
    for hunk in file:
        if not hunk:
            _fail("An empty hunk is unsupported.")
        if any(type(value) is not int or value < 0 for value in (
            hunk.source_start, hunk.target_start, hunk.source_length, hunk.target_length,
        )):
            _fail("Hunk positions and lengths must be explicit nonnegative integers.")
        first_line_number = hunk[0].diff_line_no
        if first_line_number is None or not 4 <= first_line_number <= len(lines):
            _fail("Hunk body position is missing or outside the diff.")
        header_index = first_line_number - 2
        header = lines[header_index]
        match = RE_HUNK_HEADER.match(header)
        if match is None or not header.endswith("\n"):
            _fail("Malformed hunk header.")
        rebuilt.append(header)
        rebuilt.extend(str(line) for line in hunk)
    if "".join(rebuilt) != patch:
        _fail("Diff contains unsupported or unparsed content.")
    return file


def _text_lines(text: str) -> list[str]:
    parts = text.split("\n")
    return [part + "\n" for part in parts[:-1]] + ([parts[-1]] if parts[-1] else [])


def _body(line: str) -> tuple[str, bool]:
    if line.endswith("\r\n"):
        return line[:-2], True
    if line.endswith("\n"):
        return line[:-1], True
    return line, False


def _apply(file: Any, before: bytes, *, creating: bool, check: Checkpoint) -> bytes:
    text, encoding = decode_text(before)
    original = _text_lines(text)
    endings = {"\r\n" if line.endswith("\r\n") else "\n" for line in original if line.endswith("\n")}
    if len(endings) > 1 or any("\r" in _body(line)[0] for line in original):
        raise WorkspaceError("ENCODING_UNSUPPORTED", "Mixed or unsupported line endings require an explicit editor.")
    newline = next(iter(endings), "\n")
    output: list[str] = []
    position = 0
    for hunk in file:
        check()
        source_start = hunk.source_start - (1 if hunk.source_length else 0)
        target_start = hunk.target_start - (1 if hunk.target_length else 0)
        if source_start < position or source_start > len(original):
            _fail("Hunk source positions overlap or exceed the file.")
        output.extend(original[position:source_start])
        if target_start != len(output):
            _fail("Hunk target positions do not match the resulting file.")
        position = source_start
        operations: list[tuple[str, str, bool]] = []
        for line in hunk:
            if line.line_type == "\\":
                if line.value != " No newline at end of file\n" or not operations or not operations[-1][2]:
                    _fail("Invalid no-newline marker.")
                kind, value, _ = operations[-1]
                operations[-1] = kind, value, False
            elif line.line_type in {" ", "+", "-"}:
                value, ended = _body(line.value)
                if not ended or "\r" in value:
                    _fail("Diff body lines require an explicit newline marker.")
                operations.append((line.line_type, value, True))
            else:
                _fail("Unsupported hunk line.")
        for kind, value, ended in operations:
            check()
            if kind in {" ", "-"}:
                if position >= len(original) or _body(original[position]) != (value, ended):
                    raise WorkspaceError("PATCH_CONTEXT_MISMATCH", "Hunk does not match the exact current file.")
                if kind == " ":
                    output.append(original[position])
                position += 1
            else:
                output.append(value + (newline if ended else ""))
    output.extend(original[position:])
    if any(not line.endswith("\n") for line in output[:-1]):
        _fail("A missing newline is only valid at end of file.")
    if creating and any(hunk.source_length for hunk in file):
        _fail("Create operations cannot consume source lines.")
    result = "".join(output)
    if encoding == "utf-16-le":
        return b"\xff\xfe" + result.encode(encoding)
    if encoding == "utf-16-be":
        return b"\xfe\xff" + result.encode(encoding)
    return result.encode(encoding)


class PatchPreflight:
    def __init__(self, workspace: WorkspacePort, access_guard: FileAccessGuard,
                 checkpoint: Checkpoint, *, max_file_bytes: int = 8 * 1024 * 1024,
                 max_total_image_bytes: int = 32 * 1024 * 1024) -> None:
        if not 1 <= max_file_bytes <= 64 * 1024 * 1024 or not 1 <= max_total_image_bytes <= 128 * 1024 * 1024:
            raise ValueError("Invalid patch image limits")
        self._workspace = workspace
        self._guard = access_guard
        self._check = checkpoint
        self._max_file = max_file_bytes
        self._max_total = max_total_image_bytes

    def prepare(self, arguments: dict[str, Any]) -> PreparedPatch:
        validate_tool_arguments("apply_patch", 1, arguments)
        prepared: list[PreparedFilePatch] = []
        total = 0
        for operation in arguments["operations"]:
            self._check()
            path = operation["path"]
            validate_relative_path(path)
            if not self._guard(path, "read"):
                raise WorkspaceError("FILE_ACCESS_DENIED", "Patch preflight requires authorized before-image reads.")
            before = self._workspace.inspect_file(path)
            snapshot = before.snapshot
            expected = operation["before"]
            if snapshot.exists != expected["exists"] or snapshot.sha256 != expected["sha256"]:
                raise WorkspaceError("FILE_PRECONDITION_CHANGED", "Patch before-image no longer matches.")
            raw = before.content or b""
            if snapshot.path != path or snapshot.exists != (before.content is not None) or snapshot.size != len(raw) or (
                snapshot.exists and hashlib.sha256(raw).hexdigest() != snapshot.sha256
            ):
                raise WorkspaceError("FILE_OBSERVATION_INVALID", "File observation is internally inconsistent.")
            if len(raw) > self._max_file:
                raise WorkspaceError("FILE_TOO_LARGE", "Before-image exceeds limit.")
            decode_text(raw)
            kind = operation["operation"]
            after = None if kind == "delete" else _apply(
                _parse(operation["patch"], path, kind), raw, creating=kind == "create", check=self._check,
            )
            size = len(after) if after is not None else 0
            if size > self._max_file:
                raise WorkspaceError("FILE_TOO_LARGE", "After-image exceeds limit.")
            if after is not None:
                decode_text(after)
            total += len(raw) + size
            if total > self._max_total:
                raise WorkspaceError("TOOL_LIMIT_EXCEEDED", "Patch images exceed the aggregate limit.")
            plan = FileWritePlan(snapshot, hashlib.sha256(after).hexdigest() if after is not None else None, size)
            prepared.append(PreparedFilePatch(kind, before, after, plan))
        self._check()
        return PreparedPatch(tuple(prepared), total)
