"""Independent terminal-tool proposals; frozen six-tool contracts are unchanged."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from jsonschema import Draft202012Validator

from contracts.tools import validate_tool_arguments
from contracts.validation import ContractError
from devflow.infrastructure.workspace.windows import validate_relative_path
from devflow.tools.validation import canonical_bytes


def _object(properties: dict[str, Any], required: tuple[str, ...] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "additionalProperties": False,
            "required": list(properties) if required is None else list(required)}


_PATH = {"type": "string", "minLength": 1, "maxLength": 1024}
_PATHS = {"type": "array", "maxItems": 100, "items": _PATH}
_BYTES = {"type": "integer", "minimum": 1, "maximum": 1048576}
_COMMAND = _object({
    "mode": {"type": "string", "maxLength": 6, "enum": ["direct", "shell"]},
    "executable": _PATH,
    "argv": {"type": "array", "maxItems": 128,
             "items": {"type": "string", "maxLength": 8192}},
    "interpreter": {"type": "string", "maxLength": 10, "enum": ["powershell", "pwsh"]},
    "interpreter_version": {"type": "string", "minLength": 1, "maxLength": 64},
    "command_text": {"type": "string", "minLength": 1, "maxLength": 65536},
}, ("mode",))

_INPUTS: dict[str, dict[str, Any]] = {
    "execute_shell": _object({"command": _COMMAND, "cwd": _PATH,
        "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 60},
        "max_output_bytes": _BYTES}),
    "git_status": _object({"paths": _PATHS,
        "max_entries": {"type": "integer", "minimum": 1, "maximum": 1000},
        "max_output_bytes": _BYTES}),
    "git_diff": _object({"comparison": {"type": "string", "maxLength": 8, "enum": ["worktree", "index"]},
        "paths": {**_PATHS, "minItems": 1}, "max_output_bytes": _BYTES}),
}
_HASH = {"type": "string", "minLength": 64, "maxLength": 64}
_REFERENCE = _object({"artifact_id": {"type": "string", "minLength": 1, "maxLength": 128},
    "sha256": _HASH, "size_bytes": {"type": "integer", "minimum": 0, "maximum": 1048576},
    "classification": {"type": "string", "maxLength": 14, "const": "restricted_raw"}})
_NULL_HASH = {**_HASH, "type": ["string", "null"]}
_NULL_HEAD = {"type": ["string", "null"], "minLength": 40, "maxLength": 40}
_STATUS_ENTRY = _object({"path": _PATH, "original_path": {**_PATH, "type": ["string", "null"]},
    "index_status": {"type": "string", "minLength": 1, "maxLength": 1},
    "worktree_status": {"type": "string", "minLength": 1, "maxLength": 1},
    "staged": {"type": "boolean"}, "unstaged": {"type": "boolean"}, "untracked": {"type": "boolean"}})
_DATA: dict[str, dict[str, Any]] = {
    "execute_shell": _object({"exit_code": {"type": "integer"},
        "tree_stopped": {"type": "boolean", "const": True},
        "writers_drained": {"type": "boolean", "const": True},
        "disposed": {"type": "boolean", "const": True},
        "stdout_ref": _REFERENCE, "stderr_ref": _REFERENCE, "spec_digest": _HASH, "environment_digest": _HASH}),
    "git_status": _object({"entries": {"type": "array", "maxItems": 1000, "items": _STATUS_ENTRY},
        "head": _NULL_HEAD, "coverage": _object({"complete": {"type": "boolean"},
            "excluded_entries": {"type": "integer", "minimum": 0, "maximum": 10000},
            "omitted_entries": {"type": "integer", "minimum": 0, "maximum": 10000}})}),
    "git_diff": _object({"comparison": {"type": "string", "maxLength": 8, "enum": ["worktree", "index"]},
        "paths": {**_PATHS, "minItems": 1}, "diff_ref": _REFERENCE, "head": _NULL_HEAD,
        "base_kind": {"type": "string", "maxLength": 5, "enum": ["index", "head"]},
        "index_sha256": _NULL_HASH}),
}
for _name, _schema in _INPUTS.items():
    _schema["$id"] = f"https://schemas.devflow.invalid/terminal-tools/v1/{_name}/input"
    _schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"


def terminal_input_schema(tool: str) -> dict[str, Any]:
    if tool not in _INPUTS:
        raise ContractError("Unknown terminal tool", "UNKNOWN_TOOL_VERSION")
    return deepcopy(_INPUTS[tool])


def terminal_output_schema(tool: str) -> dict[str, Any]:
    """Gateway data envelope after restricted artifacts and evidence are saved.

    Unknown process outcomes use AdapterResult.unknown, never this envelope.
    Runtime must validate exit/disposal facts and same-Run artifact ownership.
    """
    if tool not in _DATA:
        raise ContractError("Unknown terminal tool", "UNKNOWN_TOOL_VERSION")
    output = _object({"data": {**deepcopy(_DATA[tool]), "type": ["object", "null"]},
        "error_code": {"type": ["string", "null"], "minLength": 1, "maxLength": 128}})
    output["$id"] = f"https://schemas.devflow.invalid/terminal-tools/v1/{tool}/output"
    output["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    return output


def validate_terminal_arguments(tool: str, arguments: dict[str, Any]) -> None:
    canonical_bytes(arguments, 65536)
    schema = terminal_input_schema(tool)
    if next(Draft202012Validator(schema).iter_errors(arguments), None) is not None:
        raise ContractError("Invalid terminal arguments", "TOOL_SCHEMA_VALIDATION_FAILED")
    if any(type(arguments[key]) is not int for key in ("timeout_seconds", "max_output_bytes", "max_entries")
           if key in arguments):
        raise ContractError("Terminal bounds must be integers", "TOOL_SCHEMA_VALIDATION_FAILED")
    if tool == "execute_shell":
        # The original validator enforces mutually exclusive direct/shell fields.
        validate_tool_arguments("execute_process", 1, arguments)
        validate_relative_path(arguments["cwd"], directory=True)
    else:
        paths = arguments["paths"]
        for path in paths:
            validate_relative_path(path)
        if len(set(path.casefold() for path in paths)) != len(paths):
            raise ContractError("Duplicate Git path aliases", "GIT_ARGUMENT_INVALID")
