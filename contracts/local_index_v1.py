"""Bounded main-only model management; no path grants runtime execution."""

from __future__ import annotations

import json
from typing import Any

from .validation import ContractError, loads, validate


CONTRACT_VERSION = "local-index.v1"
SCHEMA_URI = "https://schemas.devflow.invalid/local-index/v1/management.schema.json"
MAX_REQUEST_BYTES = 16384
MAX_RESPONSE_BYTES = 32768
KINDS = frozenset({"StatusRequest", "SetEnabledRequest", "SelectModelRequest", "DownloadRequest",
    "CancelRequest", "StatusResult", "Error"})


def _numbers(value: Any) -> None:
    if type(value) is float:
        raise ContractError("Index counters must be exact integers")
    if type(value) is dict:
        for item in value.values():
            _numbers(item)
    elif type(value) is list:
        for item in value:
            _numbers(item)


def local_index_to_json(kind: str, value: Any) -> bytes:
    if kind not in KINDS:
        raise ContractError("Unknown local index management document")
    limit = MAX_RESPONSE_BYTES if kind in {"StatusResult", "Error"} else MAX_REQUEST_BYTES
    validate(SCHEMA_URI, value, kind)
    _numbers(value)
    if kind == "StatusResult":
        status = value["status"]
        if status["download"]["received_bytes"] > status["download"]["total_bytes"]:
            raise ContractError("Index download progress exceeds its pinned size")
        if status["model_ready"] and not status["enabled"]:
            raise ContractError("Disabled index cannot expose a ready model")
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(raw) > limit:
        raise ContractError("Local index management document exceeds its bound")
    return raw


def local_index_from_json(kind: str, raw: bytes) -> Any:
    limit = MAX_RESPONSE_BYTES if kind in {"StatusResult", "Error"} else MAX_REQUEST_BYTES
    if type(raw) is not bytes or len(raw) > limit:
        raise ContractError("Invalid local index management document")
    value = loads(raw)
    local_index_to_json(kind, value)
    return value
