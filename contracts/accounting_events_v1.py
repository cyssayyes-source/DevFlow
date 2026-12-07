"""Bounded accounting events; legacy event validation stays explicitly separate."""

from __future__ import annotations

import json
from typing import Any, cast

from .run_accounting_v1 import encode_accounting
from .validation import ContractError, loads, validate


SCHEMA_URI = "https://schemas.devflow.invalid/accounting-events/v1/events.schema.json"
EVENT_SCHEMA_VERSION = 3
EVENT_TYPE = "accounting.updated"
MAX_EVENT_BYTES = 32 * 1024
MAX_APPEND_BYTES = 256 * 1024
_ERROR = "Invalid accounting event document"
_CODE = "ACCOUNTING_EVENT_INVALID"


def _bounded(value: Any, maximum: int) -> bytes:
    content = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(content) > maximum:
        raise ValueError(_ERROR)
    return content


def encode_accounting_event(event: Any) -> bytes:
    try:
        validate(SCHEMA_URI, event, "AccountingEvent")
        if any(type(event[key]) is not int for key in ("schema_version", "seq", "run_version")):
            raise ValueError(_ERROR)
        encode_accounting(event["payload"])
        if event["run_id"] != event["payload"]["run_id"]:
            raise ValueError(_ERROR)
        return _bounded(event, MAX_EVENT_BYTES)
    except (ValueError, TypeError, KeyError, RecursionError):
        pass
    raise ContractError(_ERROR, _CODE)


def decode_accounting_event(content: bytes) -> dict[str, Any]:
    if type(content) is not bytes or not 0 < len(content) <= MAX_EVENT_BYTES:
        raise ContractError(_ERROR, _CODE)
    try:
        event = loads(content.decode("utf-8", errors="strict"))
        encode_accounting_event(event)
        return cast(dict[str, Any], event)
    except (ValueError, TypeError, RecursionError):
        pass
    raise ContractError(_ERROR, _CODE)


def validate_accounting_append(request: Any) -> None:
    """Validate one Run's contiguous batch, without granting a transaction."""
    try:
        validate(SCHEMA_URI, request, "AppendAccountingEvents")
        expected = request["expected_run_version"]
        if type(expected) is not int:
            raise ValueError(_ERROR)
        previous = None
        version = request["events"][0]["run_version"]
        for event in request["events"]:
            encode_accounting_event(event)
            if (event["run_id"] != request["run_id"] or event["run_version"] != version
                    or version not in (expected, expected + 1)
                    or previous is not None and event["seq"] != previous + 1):
                raise ValueError(_ERROR)
            previous = event["seq"]
        _bounded(request, MAX_APPEND_BYTES)
    except (ValueError, TypeError, KeyError, IndexError, RecursionError):
        pass
    else:
        return
    raise ContractError(_ERROR, _CODE)
