"""Explicit logical generation exchange; old authorization documents are reused."""

from __future__ import annotations

import json
from typing import Any

from .desktop_generation_v1 import KINDS, MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES, _bindings, _exact_numbers
from .validation import ContractError, loads, validate


CONTRACT_VERSION = "desktop-generation.v2"
SCHEMA_URI = "https://schemas.devflow.invalid/desktop-generation/v2/generation.schema.json"
_ERROR = "Invalid logical generation document"
_CODE = "LOGICAL_GENERATION_DOCUMENT_INVALID"


def _limit(kind: str) -> int:
    if type(kind) is not str or kind not in KINDS:
        raise ContractError(_ERROR, _CODE)
    return MAX_RESPONSE_BYTES if kind in {"PreparedGeneration", "GenerationStatus"} else MAX_REQUEST_BYTES


def _generation_to_json(kind: str, value: Any, *, schema_uri: str, automatic_history: bool = False) -> bytes:
    limit = _limit(kind)
    try:
        validate(schema_uri, value, kind)
        _exact_numbers(value)
        _bindings(kind, value, automatic_history=automatic_history)
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(encoded) > limit:
            raise ValueError(_ERROR)
    except (ValueError, TypeError, RecursionError):
        pass
    else:
        return encoded
    raise ContractError(_ERROR, _CODE)


def generation_to_json(kind: str, value: Any) -> bytes:
    return _generation_to_json(kind, value, schema_uri=SCHEMA_URI)


def validate_generation(kind: str, value: Any) -> None:
    generation_to_json(kind, value)


def _generation_from_json(kind: str, document: bytes, *, schema_uri: str, automatic_history: bool = False) -> Any:
    if type(document) is not bytes or len(document) > _limit(kind):
        raise ContractError(_ERROR, _CODE)
    try:
        value = loads(document.decode("utf-8", errors="strict"))
        _generation_to_json(kind, value, schema_uri=schema_uri, automatic_history=automatic_history)
    except (ValueError, TypeError, RecursionError):
        pass
    else:
        return value
    raise ContractError(_ERROR, _CODE)


def generation_from_json(kind: str, document: bytes) -> Any:
    return _generation_from_json(kind, document, schema_uri=SCHEMA_URI)
