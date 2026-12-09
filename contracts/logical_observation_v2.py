"""Strict logical observations for exact catalog identities and named approvals."""

from __future__ import annotations

from typing import Any, cast

from .api import _validate_response_facts, _validate_snapshot_facts, validate_http_response
from .logical_observation_v1 import (
    MAX_EVENT_BYTES as MAX_EVENT_BYTES, MAX_SNAPSHOT_BYTES as MAX_SNAPSHOT_BYTES,
    _encode, decode_event as decode_event, encode_event as encode_event,
    validate_sse_event as validate_sse_event,
)
from .run_accounting_v1 import encode_accounting
from .validation import ContractError, loads, validate


CONTRACT_VERSION = "logical-observation.v2"
SCHEMA_URI = "https://schemas.devflow.invalid/logical-observation/v2/observation.schema.json"
_ERROR = "Invalid catalog-bound logical Run observation"
_CODE = "LOGICAL_OBSERVATION_INVALID"


def tool_identity_matches(tool: dict[str, Any], review: dict[str, Any]) -> bool:
    """Only the original native journal aliases use a distinct display identity."""
    name, version = tool["tool_name"], tool["tool_version"]
    if name == review["tool_name"] and version == review["tool_version"]:
        return True
    if name in {"native.apply_patch", "native.execute_process"}:
        return bool(review["tool_name"] == name.removeprefix("native.") and review["tool_version"] == 1)
    return bool(name in {"native.write_file", "native.edit_file"}
                and review["tool_name"] == name.removeprefix("native.") and review["tool_version"] == version)


def _approval_counters(approval: dict[str, Any] | None) -> None:
    if approval is not None:
        if (any(type(approval[key]) is not int for key in (
                "approval_revision", "version", "context_revision", "based_input_seq"))
                or type(approval["review"]["tool_version"]) is not int):
            raise ValueError(_ERROR)


def encode_snapshot(value: Any) -> bytes:
    try:
        validate(SCHEMA_URI, value, "RunSnapshot")
        _approval_counters(value["approval"])
        if any(type(tool[key]) is not int for tool in value["tools"]
               for key in ("tool_version", "context_revision", "based_input_seq")):
            raise ValueError(_ERROR)
        if len({tool["call_id"] for tool in value["tools"]}) != len(value["tools"]):
            raise ValueError(_ERROR)
        approval = value["approval"]
        if approval is not None:
            for tool in value["tools"]:
                if tool["call_id"] == approval["call_id"] and any(
                        tool[key] != approval[key] for key in ("based_input_seq", "context_revision")):
                    raise ValueError(_ERROR)
        _validate_snapshot_facts(value, version=2, tool_identity_match=tool_identity_matches)
        encode_accounting(value["accounting"])
        if value["accounting"]["run_id"] != value["run"]["id"]:
            raise ValueError(_ERROR)
        return _encode(value, MAX_SNAPSHOT_BYTES)
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ContractError(_ERROR, _CODE) from None


def decode_snapshot(content: bytes) -> dict[str, Any]:
    if type(content) is not bytes or not 0 < len(content) <= MAX_SNAPSHOT_BYTES:
        raise ContractError(_ERROR, _CODE)
    try:
        value = loads(content.decode("utf-8", errors="strict"))
        encode_snapshot(value)
        return cast(dict[str, Any], value)
    except (ValueError, TypeError, RecursionError):
        raise ContractError(_ERROR, _CODE) from None


def validate_control_response(operation: str, status: int, value: Any) -> None:
    """The original decision route retains its request, receipt and Run facts."""
    if operation != "decideApproval" or status != 202:
        validate_http_response(operation, status, value, version=2)
        return
    try:
        if type(status) is not int:
            raise ValueError(_ERROR)
        validate(SCHEMA_URI, value, "ApprovalResponse")
        _approval_counters(value["approval"])
        _validate_response_facts(operation, value, version=2)
        _encode(value, MAX_SNAPSHOT_BYTES)
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ContractError(_ERROR, _CODE) from None
