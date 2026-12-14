"""Versioned text-write preflight for the runtime-owned single-file journal."""

from __future__ import annotations

from copy import deepcopy
import hashlib
from typing import Any, Literal

from jsonschema import Draft202012Validator
from referencing import Registry

from contracts.validation import ContractError, loads
from devflow.infrastructure.workspace.windows import decode_text
from devflow.workspaces.policy import validate_relative_path
from devflow.runtime.ports.workspace import FileObservation, FileWritePlan, WorkspaceError, WorkspacePort

from .native_types import Checkpoint, FileAccessGuard
from .patch import PreparedFilePatch, PreparedPatch
from .validation import canonical_bytes


TEXT_WRITE_VERSION = 1
_MAX_ARGUMENT_BYTES = 1048576
_MAX_TEXT = 262144
_MAX_MATCHES = 1000
TextWriteOperation = Literal["write_file", "edit_file"]


def _object(properties: dict[str, Any], *, optional: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False, "properties": properties,
            "required": [name for name in properties if name not in optional]}


def _schemas() -> dict[str, dict[str, Any]]:
    path = {"type": "string", "minLength": 1, "maxLength": 1024}
    text = {"type": "string", "maxLength": _MAX_TEXT}
    sha256 = {"type": "string", "minLength": 64, "maxLength": 64}
    write = _object({
        "path": path, "mode": {"type": "string", "maxLength": 7, "enum": ["create", "replace"]},
        "content": text,
        "before": _object({"exists": {"type": "boolean"},
                           "sha256": {"type": ["string", "null"], "minLength": 64, "maxLength": 64}}),
        "encoding": {"type": "string", "maxLength": 10,
                     "enum": ["preserve", "utf-8", "utf-8-sig", "utf-16-le", "utf-16-be"]},
        "newline": {"type": "string", "maxLength": 8, "enum": ["preserve", "lf", "crlf"]},
    })
    edit = _object({
        "path": path, "old_text": {"type": "string", "minLength": 1, "maxLength": _MAX_TEXT},
        "new_text": text, "expected_sha256": sha256,
        "expected_matches": {"type": "integer", "minimum": 1, "maximum": _MAX_MATCHES},
    }, optional=("expected_matches",))
    result = {"write_file": write, "edit_file": edit}
    for operation, schema in result.items():
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["$id"] = f"https://schemas.devflow.invalid/text-write/v1/{operation}/input"
    return result


_SCHEMAS = _schemas()
_VALIDATORS = {name: Draft202012Validator(schema, registry=Registry()) for name, schema in _SCHEMAS.items()}


def text_write_schema(operation: TextWriteOperation, version: int = TEXT_WRITE_VERSION) -> dict[str, Any]:
    """Return an independent proposal schema, not a frozen-contract replacement."""
    if type(version) is not int or version != TEXT_WRITE_VERSION:
        raise ContractError("Unsupported text-write contract version", "UNSUPPORTED_CONTRACT_VERSION")
    if operation not in _SCHEMAS:
        raise ContractError("Unknown text-write operation", "UNKNOWN_TOOL")
    return deepcopy(_SCHEMAS[operation])


def _hash(value: Any) -> bool:
    return type(value) is str and len(value) == 64 and all(character in "0123456789abcdef" for character in value)


def _arguments(operation: TextWriteOperation, arguments: dict[str, Any]) -> dict[str, Any]:
    snapshot: dict[str, Any] = loads(canonical_bytes(arguments, _MAX_ARGUMENT_BYTES))
    if next(_VALIDATORS[operation].iter_errors(snapshot), None) is not None:
        raise ContractError("Invalid text-write arguments", "TOOL_SCHEMA_VALIDATION_FAILED")
    if operation == "write_file":
        before = snapshot["before"]
        creating = snapshot["mode"] == "create"
        if (before["exists"] is creating or (creating and before["sha256"] is not None)
                or (not creating and not _hash(before["sha256"]))):
            raise ContractError("Write mode and before-image must agree", "FILE_PRECONDITION_INVALID")
        if ((creating and (snapshot["encoding"] == "preserve" or snapshot["newline"] == "preserve"))
                or (not creating and (snapshot["encoding"] != "preserve" or snapshot["newline"] != "preserve"))):
            raise ContractError("Write encoding and newline policies must match the mode", "FILE_TEXT_POLICY_INVALID")
    else:
        if not _hash(snapshot["expected_sha256"]):
            raise ContractError("An exact lowercase SHA-256 is required", "FILE_PRECONDITION_INVALID")
        if type(snapshot.get("expected_matches", 1)) is not int:
            raise ContractError("Match count must be a bounded integer", "TOOL_SCHEMA_VALIDATION_FAILED")
    return snapshot


def _newline(text: str) -> Literal["lf", "crlf"] | None:
    without_crlf = text.replace("\r\n", "")
    if "\r" in without_crlf or ("\r\n" in text and "\n" in without_crlf):
        raise WorkspaceError("ENCODING_UNSUPPORTED", "Mixed or unsupported line endings are not editable.")
    return "crlf" if "\r\n" in text else "lf" if "\n" in text else None


def _encode(text: str, encoding: str) -> bytes:
    try:
        encoded = text.encode(encoding, errors="strict")
    except UnicodeError as exc:
        raise WorkspaceError("ENCODING_UNSUPPORTED", "Text cannot be encoded without loss.") from exc
    if encoding == "utf-16-le":
        encoded = b"\xff\xfe" + encoded
    elif encoding == "utf-16-be":
        encoded = b"\xfe\xff" + encoded
    decoded, actual = decode_text(encoded)
    if decoded != text or actual != encoding:
        raise WorkspaceError("ENCODING_UNSUPPORTED", "Encoded text does not round-trip exactly.")
    return encoded


class TextWritePreflight:
    """Create fixed images only; admission, approval, artifacts and writes stay in runtime.

    Content and replacement fragments are exact decoded text, with no newline
    normalization. Replacements retain existing encoding/BOM and newline style.
    Files without line endings use LF when the new content introduces lines.
    """

    def __init__(self, workspace: WorkspacePort, access_guard: FileAccessGuard,
                 checkpoint: Checkpoint, *, max_file_bytes: int = 8 * 1024 * 1024,
                 max_total_image_bytes: int = 16 * 1024 * 1024) -> None:
        if not callable(access_guard) or not callable(checkpoint):
            raise TypeError("A per-invocation access guard and checkpoint are required.")
        if (type(max_file_bytes) is not int or not 1 <= max_file_bytes <= 64 * 1024 * 1024
                or type(max_total_image_bytes) is not int or not 1 <= max_total_image_bytes <= 128 * 1024 * 1024):
            raise ValueError("Text-write image limits must be positive bounded integers.")
        self._workspace = workspace
        self._guard = access_guard
        self._check = checkpoint
        self._max_file = max_file_bytes
        self._max_total = max_total_image_bytes

    def _before(self, path: str, exists: bool, sha256: str | None) -> tuple[FileObservation, str, str]:
        self._check()
        validate_relative_path(path)
        if self._guard(path, "read") is not True:
            raise WorkspaceError("FILE_ACCESS_DENIED", "Preflight requires authorized before-image reads.")
        before = self._workspace.inspect_file(path)
        self._check()
        snapshot = before.snapshot
        raw = before.content if before.content is not None else b""
        if (type(raw) is not bytes or snapshot.path != path or snapshot.exists != (before.content is not None)
                or snapshot.size != len(raw) or (snapshot.exists and hashlib.sha256(raw).hexdigest() != snapshot.sha256)
                or (snapshot.exists and snapshot.identity is None)
                or (not snapshot.exists and (snapshot.sha256 is not None or snapshot.identity is not None))):
            raise WorkspaceError("FILE_OBSERVATION_INVALID", "File observation is internally inconsistent.")
        if snapshot.exists != exists or snapshot.sha256 != sha256:
            raise WorkspaceError("FILE_PRECONDITION_CHANGED", "Current file bytes differ from the required before-image.")
        if len(raw) > self._max_file:
            raise WorkspaceError("FILE_TOO_LARGE", "Before-image exceeds the image limit.")
        text, encoding = decode_text(raw)
        _newline(text)
        return before, text, encoding

    def _prepared(self, before: FileObservation, after: bytes, *, creating: bool) -> PreparedPatch:
        self._check()
        if len(after) > self._max_file:
            raise WorkspaceError("FILE_TOO_LARGE", "After-image exceeds the image limit.")
        total = len(before.content or b"") + len(after)
        if total > self._max_total:
            raise WorkspaceError("TOOL_LIMIT_EXCEEDED", "Before and after images exceed the aggregate limit.")
        plan = FileWritePlan(before.snapshot, hashlib.sha256(after).hexdigest(), len(after))
        return PreparedPatch((PreparedFilePatch("create" if creating else "modify", before, after, plan),), total)

    def write_file(self, arguments: dict[str, Any]) -> PreparedPatch:
        args = _arguments("write_file", arguments)
        before, original, encoding = self._before(args["path"], args["before"]["exists"], args["before"]["sha256"])
        creating = args["mode"] == "create"
        expected_newline = args["newline"] if creating else (_newline(original) or "lf")
        newline = _newline(args["content"])
        if newline is not None and newline != expected_newline:
            raise WorkspaceError("FILE_TEXT_POLICY_INVALID", "Content must use the selected original newline convention.")
        after = _encode(args["content"], args["encoding"] if creating else encoding)
        return self._prepared(before, after, creating=creating)

    def edit_file(self, arguments: dict[str, Any]) -> PreparedPatch:
        args = _arguments("edit_file", arguments)
        before, original, encoding = self._before(args["path"], True, args["expected_sha256"])
        old, new = args["old_text"], args["new_text"]
        expected = args.get("expected_matches", 1)
        positions: list[int] = []
        position = 0
        # Find every exact occurrence, including overlaps, before bounded replace.
        while True:
            self._check()
            position = original.find(old, position)
            if position < 0:
                break
            if positions and position < positions[-1] + len(old):
                raise WorkspaceError("EDIT_MATCH_AMBIGUOUS", "Overlapping replacement targets are unsupported.")
            positions.append(position)
            if len(positions) > expected:
                raise WorkspaceError("EDIT_MATCH_COUNT_MISMATCH", "More matches exist than explicitly requested.")
            position += 1
        if len(positions) != expected:
            raise WorkspaceError("EDIT_MATCH_COUNT_MISMATCH", "Exact replacement match count differs from the request.")
        if old == new:
            raise WorkspaceError("EDIT_NO_CHANGE", "Replacement must change the current content.")
        codec = "utf-8" if encoding == "utf-8-sig" else encoding
        after_size = len(before.content or b"") + expected * (len(new.encode(codec)) - len(old.encode(codec)))
        if after_size > self._max_file:
            raise WorkspaceError("FILE_TOO_LARGE", "Replacement would exceed the image limit.")
        if len(before.content or b"") + after_size > self._max_total:
            raise WorkspaceError("TOOL_LIMIT_EXCEEDED", "Replacement would exceed the aggregate image limit.")
        after_text = original.replace(old, new, expected)
        style = _newline(after_text)
        if style is not None and style != (_newline(original) or "lf"):
            raise WorkspaceError("FILE_TEXT_POLICY_INVALID", "Replacement must retain the original newline convention.")
        return self._prepared(before, _encode(after_text, encoding), creating=False)
