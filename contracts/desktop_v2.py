"""Explicit owner-watch handshake codec; HTTP remains frozen desktop-v1."""

from __future__ import annotations

import json
from typing import Any

from .desktop_v1 import _exact_numbers
from .validation import ContractError, loads, validate


SCHEMA_URI = "https://schemas.devflow.invalid/desktop/v2/desktop.schema.json"
MAX_DOCUMENT_BYTES = 16384
KINDS = frozenset({"StartupRequest", "Listening", "OwnerWatchRequirement", "OwnerWatchEvidence"})


def validate_desktop(kind: str, value: Any) -> None:
    if kind not in KINDS:
        raise ContractError("Unknown desktop owner-watch document")
    _exact_numbers(value)
    validate(SCHEMA_URI, value, kind)


def desktop_to_json(kind: str, value: Any) -> bytes:
    validate_desktop(kind, value)
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_DOCUMENT_BYTES:
        raise ContractError("Desktop owner-watch document exceeds byte limit")
    return encoded


def desktop_from_json(kind: str, document: bytes) -> Any:
    if type(document) is not bytes or len(document) > MAX_DOCUMENT_BYTES:
        raise ContractError("Desktop owner-watch document exceeds byte limit")
    try:
        text = document.decode("utf-8", errors="strict")
    except UnicodeError:
        raise ContractError("Desktop owner-watch document must be UTF-8") from None
    value = loads(text)
    validate_desktop(kind, value)
    return value
