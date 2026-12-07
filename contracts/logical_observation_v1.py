"""Explicit loop-only snapshots and original mixed-version event envelopes."""

from __future__ import annotations

import json
from typing import Any, cast

from .accounting_events_v1 import encode_accounting_event
from .api import _validate_snapshot_facts
from .events import validate_event
from .run_accounting_v1 import encode_accounting
from .validation import ContractError, loads, validate


CONTRACT_VERSION = "logical-observation.v1"
SCHEMA_URI = "https://schemas.devflow.invalid/logical-observation/v1/observation.schema.json"
MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024
MAX_EVENT_BYTES = 256 * 1024 - 6
_ERROR = "Invalid logical Run observation"
_CODE = "LOGICAL_OBSERVATION_INVALID"


def _encode(value: Any, maximum: int) -> bytes:
    content = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(content) > maximum:
        raise ValueError(_ERROR)
    return content


def encode_snapshot(value: Any) -> bytes:
    try:
        validate(SCHEMA_URI, value, "RunSnapshot")
        _validate_snapshot_facts(value, version=2)
        encode_accounting(value["accounting"])
        if value["accounting"]["run_id"] != value["run"]["id"]:
            raise ValueError(_ERROR)
        return _encode(value, MAX_SNAPSHOT_BYTES)
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ContractError(_ERROR, _CODE) from None


def encode_event(value: Any) -> bytes:
    try:
        validate(SCHEMA_URI, value, "RunEvent")
        if any(type(value[key]) is not int for key in ("schema_version", "seq", "run_version")):
            raise ValueError(_ERROR)
        if value["schema_version"] == 3:
            encode_accounting_event(value)
        else:
            validate_event(value, version=2)
        return _encode(value, MAX_EVENT_BYTES)
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ContractError(_ERROR, _CODE) from None


def decode_snapshot(content: bytes) -> dict[str, Any]:
    return _decode(content, snapshot=True)


def decode_event(content: bytes) -> dict[str, Any]:
    return _decode(content, snapshot=False)


def _decode(content: bytes, *, snapshot: bool) -> dict[str, Any]:
    maximum = MAX_SNAPSHOT_BYTES if snapshot else MAX_EVENT_BYTES
    if type(content) is not bytes or not 0 < len(content) <= maximum:
        raise ContractError(_ERROR, _CODE)
    try:
        value = loads(content.decode("utf-8", errors="strict"))
        (encode_snapshot if snapshot else encode_event)(value)
        return cast(dict[str, Any], value)
    except (ValueError, TypeError, RecursionError):
        raise ContractError(_ERROR, _CODE) from None


def validate_sse_event(event_id: str, event_type: str, value: Any) -> None:
    encode_event(value)
    if event_id != f"{value['run_id']}:{value['seq']}" or event_type != value["type"]:
        raise ContractError(_ERROR, _CODE)
