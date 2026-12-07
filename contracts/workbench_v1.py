"""Bounded workspace discovery codec, separate from the frozen HTTP v2 API."""

from __future__ import annotations

import json
from typing import Any

from .validation import ContractError, loads, validate


SCHEMA_URI = "https://schemas.devflow.invalid/workbench/v1/workbench.schema.json"
MAX_DOCUMENT_BYTES = 4 * 1024 * 1024
KINDS = frozenset({"ListWorkspacesQuery", "WorkspacePage"})


def validate_workbench(kind: str, value: Any) -> None:
    if kind not in KINDS:
        raise ContractError("Unknown workbench document")
    validate(SCHEMA_URI, value, kind)
    # JSON Schema accepts integral floats; query limits require exact integers.
    if kind == "ListWorkspacesQuery" and "limit" in value and type(value["limit"]) is not int:
        raise ContractError("Workbench page limits require exact integers")


def workbench_to_json(kind: str, value: Any) -> bytes:
    validate_workbench(kind, value)
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_DOCUMENT_BYTES:
        raise ContractError("Workbench document exceeds byte limit")
    return encoded


def workbench_from_json(kind: str, document: bytes) -> Any:
    if type(document) is not bytes or len(document) > MAX_DOCUMENT_BYTES:
        raise ContractError("Workbench document exceeds byte limit")
    try:
        text = document.decode("utf-8", errors="strict")
    except UnicodeError:
        raise ContractError("Workbench document must be UTF-8") from None
    value = loads(text)
    validate_workbench(kind, value)
    return value
