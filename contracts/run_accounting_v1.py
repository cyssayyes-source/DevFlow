"""Persisted loop-only accounting, independent of legacy budgets and events."""

from __future__ import annotations

import json
from typing import Any, cast

from .validation import ContractError, loads, validate


CONTRACT_VERSION = "run-accounting.v1"
SCHEMA_URI = "https://schemas.devflow.invalid/run-accounting/v1/accounting.schema.json"
MAX_DOCUMENT_BYTES = 16 * 1024
_ERROR = "Invalid Run accounting document"
_CODE = "RUN_ACCOUNTING_DOCUMENT_INVALID"


def encode_accounting(value: Any) -> bytes:
    """Validate bounded canonical bytes without inventing budget or deadline."""
    try:
        validate(SCHEMA_URI, value, "RunAccounting")
        counters = (value["limits"]["max_loops"], value["reserved"]["tokens"],
                    *(value["consumed"][key] for key in
                      ("logical_steps", "model_attempts", "tokens", "graph_steps")))
        if any(type(counter) is not int for counter in counters):
            raise ValueError(_ERROR)
        if value["consumed"]["logical_steps"] > value["limits"]["max_loops"]:
            raise ValueError(_ERROR)
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(encoded) > MAX_DOCUMENT_BYTES:
            raise ValueError(_ERROR)
    except (ValueError, TypeError, KeyError, RecursionError):
        pass
    else:
        return encoded
    raise ContractError(_ERROR, _CODE)


def decode_accounting(content: bytes) -> dict[str, Any]:
    if type(content) is not bytes or not 0 < len(content) <= MAX_DOCUMENT_BYTES:
        raise ContractError(_ERROR, _CODE)
    try:
        value = loads(content.decode("utf-8", errors="strict"))
        encode_accounting(value)
    except (ValueError, TypeError, RecursionError):
        pass
    else:
        return cast(dict[str, Any], value)
    raise ContractError(_ERROR, _CODE)
