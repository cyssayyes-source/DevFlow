"""Tool boundary checks. These checks do not grant execution permission."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from .validation import ContractError, read_json, validate

_RESERVED_WINDOWS_NAME = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?$", re.I)


@lru_cache(maxsize=1)
def _definitions() -> dict[tuple[str, int], dict[str, Any]]:
    registry = read_json(Path(__file__).with_name("tools.json"))
    validate("tools.schema.json", registry)
    definitions = {(tool["name"], tool["version"]): tool for tool in registry["tools"]}
    if len(definitions) != len(registry["tools"]):
        raise ContractError("Duplicate tool definition")
    return definitions


def _definition(name: str, version: int) -> dict[str, Any]:
    if type(name) is not str or type(version) is not int:
        raise ContractError("Invalid tool identity", "UNKNOWN_TOOL_VERSION")
    try:
        return _definitions()[(name, version)]
    except KeyError as exc:
        raise ContractError("Unknown tool name or version", "UNKNOWN_TOOL_VERSION") from exc


def _check_size(value: Any, maximum: int) -> None:
    size = len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))
    if size > maximum:
        raise ContractError("Tool payload exceeds byte limit", "TOOL_PAYLOAD_TOO_LARGE")


def _check_path(path: str, *, allow_root: bool = False) -> None:
    if path == "." and allow_root:
        return
    components = path.split("/")
    if any(
        component in ("", ".", "..")
        or component.endswith((".", " "))
        or _RESERVED_WINDOWS_NAME.fullmatch(component)
        or any(character in component for character in '<>"|?*')
        for component in components
    ):
        raise ContractError("Noncanonical workspace path", "INVALID_TOOL_PATH")


def validate_tool_arguments(name: str, version: int, arguments: Any) -> None:
    """Validate untrusted model arguments before normalization or hashing."""
    definition = _definition(name, version)
    validate(definition["arguments_schema"], arguments)
    _check_size(arguments, definition["limits"]["max_argument_bytes"])
    if name in {"list_files", "read_file", "search_text"}:
        _check_path(arguments["path"], allow_root=name != "read_file")
    elif name == "execute_process":
        _check_path(arguments["cwd"], allow_root=True)
    elif name == "git_observe":
        for path in arguments["paths"]:
            _check_path(path)
    elif name == "apply_patch":
        paths: set[str] = set()
        for operation in arguments["operations"]:
            _check_path(operation["path"])
            key = operation["path"].casefold()
            if key in paths:
                raise ContractError("Duplicate patch target", "DUPLICATE_PATCH_TARGET")
            paths.add(key)


def validate_tool_result(
    name: str,
    version: int,
    result: Any,
    *,
    call_id: str,
    arguments: Any | None = None,
) -> None:
    """Validate adapter results against the registered tool and original call."""
    definition = _definition(name, version)
    validate(definition["result_schema"], result)
    _check_size(result, definition["limits"]["max_result_bytes"])
    if result["call_id"] != call_id or result["tool_version"] != version:
        raise ContractError("Tool result identity mismatch", "TOOL_RESULT_MISMATCH")
    data = result["data"]
    if data is not None:
        validate(definition["data_schema"], data)
    if result["outcome"] == "unknown" and not result["evidence"]:
        raise ContractError("Unknown outcome requires uncertainty evidence")
    if arguments is not None:
        validate_tool_arguments(name, version, arguments)
    if data is None:
        if name == "execute_process":
            raise ContractError("Process result requires an explicit execution observation")
        return
    if name == "execute_process":
        observation = data["observation"]
        if result["outcome"] == "succeeded" and (
            observation["state"] != "stopped" or observation["exit_code"] != 0
        ):
            raise ContractError("Successful process requires stopped, zero-exit evidence")
        if result["outcome"] in {"failed", "cancelled"} and observation["state"] not in {"stopped", "not_started"}:
            raise ContractError("Unconfirmed process stop requires unknown outcome")
        if observation["state"] == "running":
            raise ContractError("Running process is not a final tool result")
    elif name == "apply_patch":
        statuses = [item["status"] for item in data["files"]]
        expected_status = (
            "unknown" if "unknown" in statuses else
            "applied" if all(status == "applied" for status in statuses) else
            "partial" if "applied" in statuses else "failed"
        )
        if data["status"] != expected_status:
            raise ContractError("Patch summary disagrees with per-file evidence")
        if (data["status"] == "applied") != (result["outcome"] == "succeeded"):
            raise ContractError("Patch outcome disagrees with change set")
        if (data["status"] == "unknown") != (result["outcome"] == "unknown"):
            raise ContractError("Unknown patch state requires unknown outcome")
        paths = [item["path"] for item in data["files"]]
        if len({path.casefold() for path in paths}) != len(paths):
            raise ContractError("Duplicate file result")
        if arguments is not None and paths != [item["path"] for item in arguments["operations"]]:
            raise ContractError("Patch result targets differ from the original plan")
        if arguments is not None:
            for operation, file_result in zip(arguments["operations"], data["files"], strict=True):
                if file_result["status"] == "applied" and file_result["observed_after"]["exists"] != (operation["operation"] != "delete"):
                    raise ContractError("Applied patch result contradicts the planned file operation")
    elif name == "read_file" and arguments is not None:
        if data["path"] != arguments["path"] or data["start_line"] != arguments["start_line"]:
            raise ContractError("Read result does not match requested file range")
        if len(data["lines"]) > arguments["max_lines"]:
            raise ContractError("Read result exceeds requested line limit")
        if "expected_sha256" in arguments and result["outcome"] == "succeeded" and data["sha256"] != arguments["expected_sha256"]:
            raise ContractError("Read result violates the requested byte precondition")
    elif name == "list_files" and arguments is not None:
        if len(data["entries"]) > arguments["max_entries"]:
            raise ContractError("File result exceeds requested entry limit")
    elif name == "search_text" and arguments is not None:
        if len(data["matches"]) > arguments["max_matches"]:
            raise ContractError("Search result exceeds requested match limit")
    elif name == "git_observe" and arguments is not None:
        if data["observation"] != arguments["observation"]:
            raise ContractError("Git result does not match requested observation")
