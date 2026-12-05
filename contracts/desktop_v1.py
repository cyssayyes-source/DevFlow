"""Strict offline desktop protocol codecs and cross-field invariants."""

from __future__ import annotations

import json
from typing import Any

from .validation import ContractError, loads, validate


SCHEMA_URI = "https://schemas.devflow.invalid/desktop/v1/desktop.schema.json"
MAX_DOCUMENT_BYTES = 4 * 1024 * 1024
KINDS = frozenset({
    "Versions", "SupportedVersions", "Capabilities", "StartupRequest", "Listening",
    "Readiness", "ShutdownRequest", "ActiveRun", "DrainFacts", "ShutdownStatus",
    "ProjectionReadRequest", "ProjectionPage", "Error",
})


def _exact_numbers(value: Any) -> None:
    # Every numeric desktop field is an integer; JSON Schema alone accepts 1.0.
    if isinstance(value, float):
        raise ContractError("Desktop numeric fields require exact integers")
    if isinstance(value, dict):
        for child in value.values():
            _exact_numbers(child)
    elif isinstance(value, list):
        for child in value:
            _exact_numbers(child)


def validate_desktop(kind: str, value: Any) -> None:
    if kind not in KINDS:
        raise ContractError("Unknown desktop protocol document")
    _exact_numbers(value)
    validate(SCHEMA_URI, value, kind)
    if kind == "Readiness":
        ready = value["phase"] == "ready"
        if value["admission_open"] != ready or (ready and (
            value["health"] != "healthy" or not value["compatible"] or value["reason_code"] is not None
        )) or (not ready and value["reason_code"] is None):
            raise ContractError("Readiness facts are inconsistent")
    elif kind == "ShutdownStatus":
        safe = not value["active_runs"] and all(value["drain"].values()) and bool(value["evidence_refs"])
        ids = [item["run_id"] for item in value["active_runs"]]
        if len(set(ids)) != len(ids) or value["safe_to_exit"] != safe or (value["phase"] == "safe_to_exit") != safe:
            raise ContractError("Shutdown facts are inconsistent")
    elif kind == "ProjectionPage":
        end = value["offset"] + len(value["text"])
        total = value["total_code_points"]
        incomplete = end < total
        if (end > total or value["truncated"] != incomplete
                or value["next_offset"] != (end if incomplete else None)
                or (incomplete and not value["text"])):
            raise ContractError("Projection page offsets are inconsistent")


def desktop_to_json(kind: str, value: Any) -> bytes:
    validate_desktop(kind, value)
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_DOCUMENT_BYTES:
        raise ContractError("Desktop protocol document exceeds byte limit")
    return encoded


def desktop_from_json(kind: str, document: bytes) -> Any:
    if type(document) is not bytes or len(document) > MAX_DOCUMENT_BYTES:
        raise ContractError("Desktop protocol document exceeds byte limit")
    try:
        text = document.decode("utf-8", errors="strict")
    except UnicodeError:
        raise ContractError("Desktop protocol document must be UTF-8") from None
    value = loads(text)
    validate_desktop(kind, value)
    return value
