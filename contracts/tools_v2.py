"""Offline tool v2 facts and cross-object bindings; no execution authority."""

from __future__ import annotations

from functools import lru_cache
import hashlib
import json
from typing import Any

from .validation import ContractError, SCHEMA_ROOT, loads, read_json, validate


SCHEMA_URI = "https://schemas.devflow.invalid/tools/v2/tools.schema.json"


@lru_cache(maxsize=1)
def _definitions() -> frozenset[str]:
    return frozenset(read_json(SCHEMA_ROOT / "tools-v2" / "tools.schema.json")["$defs"])


def validate_tool_fact(kind: str, value: Any) -> None:
    if kind not in _definitions():
        raise ContractError("Unknown tool v2 fact", "UNKNOWN_TOOL_FACT")
    schema = ("https://schemas.devflow.invalid/agent/v3/context-entry.schema.json"
              if kind == "ModelToolExposure" and isinstance(value, dict) and value.get("role") == "planner"
              else SCHEMA_URI)
    validate(schema, value, kind)
    _bindings(value)


def _bindings(value: Any) -> None:
    if isinstance(value, list):
        for item in value:
            _bindings(item)
    elif isinstance(value, dict):
        # Definition/catalog/argument hashes are canonical JSON hashes; their
        # artifact hashes cover raw bytes and may differ due to formatting.
        for digest, reference in (("sha256", "document_ref"),):
            if digest in value and reference in value and value[digest] != value[reference]["sha256"]:
                raise ContractError("Tool artifact digest binding mismatch", "TOOL_BINDING_MISMATCH")
        if "entries" in value and "profile_digest" in value:
            entries = value["entries"]
            names = [item["provider_name"] for item in entries]
            tools = [item["tool"]["tool_id"] for item in entries]
            if len(set(names)) != len(names) or len(set(tools)) != len(tools):
                raise ContractError("Ambiguous model tool exposure", "TOOL_EXPOSURE_COLLISION")
        if "tools" in value and "catalog_id" in value:
            identities = [item["tool_id"] for item in value["tools"]]
            if len(set(identities)) != len(identities):
                raise ContractError("Duplicate catalog identity", "TOOL_CATALOG_COLLISION")
        if value.get("kind") == "process_started" and value["process"]["launch_call_id"] != value["call_id"]:
            raise ContractError("Process launch call mismatch", "TOOL_BINDING_MISMATCH")
        for item in value.values():
            _bindings(item)


def validate_tool_result_binding(result: Any, invocation: Any, *, allow_background: bool = False) -> None:
    validate_tool_fact("ReservedInvocation", invocation)
    validate_tool_fact("AdapterResult", result)
    if result["call_id"] != invocation["call_id"] or result["tool"] != invocation["tool"]:
        raise ContractError("Result does not match the reserved invocation", "TOOL_BINDING_MISMATCH")
    if result["kind"] == "process_started":
        if not allow_background:
            raise ContractError("Background resource protocol is not enabled", "EXECUTION_CAPABILITY_UNAVAILABLE")
        if any(result["process"][key] != invocation[key] for key in ("run_id", "workspace_id", "execution_epoch")):
            raise ContractError("Process does not match the reserved invocation", "TOOL_BINDING_MISMATCH")


def validate_definition_binding(tool: Any, definition: Any) -> None:
    validate_tool_fact("ToolRef", tool)
    validate_tool_fact("ToolDefinition", definition)
    encoded = tool_fact_to_json("ToolDefinition", definition)
    if (any(tool[key] != definition[key] for key in ("tool_id", "version"))
            or tool["definition_digest"] != hashlib.sha256(encoded).hexdigest()):
        raise ContractError("Tool definition binding mismatch", "TOOL_BINDING_MISMATCH")


def tool_fact_to_json(kind: str, value: Any) -> bytes:
    validate_tool_fact(kind, value)
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(encoded) > 1048576:
        raise ContractError("Tool fact byte limit exceeded", "TOOL_PAYLOAD_TOO_LARGE")
    return encoded


def tool_fact_from_json(kind: str, document: bytes | str) -> Any:
    if type(document) not in (bytes, str) or len(document) > 1048576:
        raise ContractError("Tool fact byte limit exceeded", "TOOL_PAYLOAD_TOO_LARGE")
    value = loads(document)
    validate_tool_fact(kind, value)
    return value
