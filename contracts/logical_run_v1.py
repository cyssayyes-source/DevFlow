"""Logical-loop creation requests, independent of frozen budget-mode requests."""

from __future__ import annotations

import json
from typing import Any, cast

from .validation import ContractError, loads, validate


CONTRACT_VERSION = "logical-run.v1"
SCHEMA_URI = "https://schemas.devflow.invalid/logical-run/v1/run.schema.json"
MAX_REQUEST_BYTES = 128 * 1024
_ERROR = "Invalid logical Run request"
_CODE = "LOGICAL_RUN_REQUEST_INVALID"


def encode_logical_request(value: Any) -> bytes:
    """Validate the original selection and exact logical limit, with no defaults."""
    try:
        validate(SCHEMA_URI, value, "CreateLogicalRunRequest")
        if type(value["execution_limits"]["max_loops"]) is not int:
            raise ValueError(_ERROR)
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(encoded) > MAX_REQUEST_BYTES:
            raise ValueError(_ERROR)
    except (ValueError, TypeError, KeyError, RecursionError):
        pass
    else:
        return encoded
    raise ContractError(_ERROR, _CODE)


def decode_logical_request(content: bytes) -> dict[str, Any]:
    if type(content) is not bytes or not 0 < len(content) <= MAX_REQUEST_BYTES:
        raise ContractError(_ERROR, _CODE)
    try:
        value = loads(content.decode("utf-8", errors="strict"))
        encode_logical_request(value)
    except (ValueError, TypeError, RecursionError):
        pass
    else:
        return cast(dict[str, Any], value)
    raise ContractError(_ERROR, _CODE)
