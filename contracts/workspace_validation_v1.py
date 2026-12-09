"""Bounded workspace unittest settings; configuration never authorizes execution."""

from __future__ import annotations

from hashlib import sha256
import json
from typing import Any

from .validation import ContractError, loads, validate


CONTRACT_VERSION = "workspace-validation.v1"
SCHEMA_URI = "https://schemas.devflow.invalid/workspace-validation/v1/settings.schema.json"
MAX_REQUEST_BYTES = 1024 * 1024
MAX_RESPONSE_BYTES = MAX_REQUEST_BYTES + 8192
KINDS = frozenset({"GetRequest", "ConfigureRequest", "PolicyRecord", "SettingsResult", "Error"})


def _exact_numbers(value: Any) -> None:
    if type(value) is float:
        raise ContractError("Validation settings require exact integers")
    if type(value) is dict:
        for item in value.values():
            _exact_numbers(item)
    elif type(value) is list:
        for item in value:
            _exact_numbers(item)


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def workspace_validation_to_json(kind: str, value: Any) -> bytes:
    if kind not in KINDS:
        raise ContractError("Unknown workspace validation settings document")
    limit = MAX_REQUEST_BYTES if kind in {"GetRequest", "ConfigureRequest"} else MAX_RESPONSE_BYTES
    validate(SCHEMA_URI, value, kind)
    _exact_numbers(value)
    record = value if kind == "PolicyRecord" else value.get("record") if kind == "SettingsResult" else None
    scopes = record["scopes"] if record else value["scopes"] if kind == "ConfigureRequest" else None
    if scopes is not None:
        identifiers = [scope["selection"]["scope_id"] for scope in scopes]
        if len(set(identifiers)) != len(identifiers):
            raise ContractError("Required validation scope IDs must be unique")
    if record is not None:
        if identifiers != sorted(identifiers):
            raise ContractError("Stored validation scopes must have canonical order")
        policy = {"profile": "devflow.workspace-validation-policy.v1", "scopes": record["scopes"]}
        if sha256(_canonical(policy)).hexdigest() != record["sha256"]:
            raise ContractError("Validation policy digest mismatch")
        if kind == "SettingsResult" and record["workspace_id"] != value["workspace_id"]:
            raise ContractError("Validation policy workspace mismatch")
    raw = _canonical(value)
    if len(raw) > limit:
        raise ContractError("Workspace validation settings document exceeds its bound")
    return raw


def workspace_validation_from_json(kind: str, raw: bytes) -> Any:
    limit = MAX_REQUEST_BYTES if kind in {"GetRequest", "ConfigureRequest"} else MAX_RESPONSE_BYTES
    if type(raw) is not bytes or len(raw) > limit:
        raise ContractError("Invalid workspace validation settings document")
    value = loads(raw)
    workspace_validation_to_json(kind, value)
    return value
