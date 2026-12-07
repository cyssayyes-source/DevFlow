"""Versioned non-secret registration and mixed historical profile observations."""

from __future__ import annotations

import json
from typing import Any

from .desktop_profiles_v1 import KINDS, MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES, _exact_numbers, _invariants, _limit
from .validation import ContractError, loads, validate


CONTRACT_VERSION = "desktop-profiles.v2"
SCHEMA_URI = "https://schemas.devflow.invalid/desktop-profiles/v2/profiles.schema.json"
_ERROR = "Invalid logical desktop profile document"


def _policies(kind: str, value: Any) -> None:
    if kind == "ProfileRecord":
        records = [value]
    elif kind in {"MutationResult", "RecordResult"}:
        records = [] if value["record"] is None else [value["record"]]
    elif kind in {"ProfilePage", "ProfileHistory"}:
        records = value["items"]
    else:
        return
    for record in records:
        if record["model_profile"]["capability_version"] != record["policy"]["policy_id"]:
            raise ContractError(_ERROR)


def profiles_to_json(kind: str, value: Any) -> bytes:
    limit = _limit(kind)
    try:
        validate(SCHEMA_URI, value, kind)
        _exact_numbers(value)
        _invariants(kind, value)
        _policies(kind, value)
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(encoded) > limit:
            raise ValueError(_ERROR)
    except (ValueError, TypeError, RecursionError):
        pass
    else:
        return encoded
    raise ContractError(_ERROR)


def validate_profiles(kind: str, value: Any) -> None:
    profiles_to_json(kind, value)


def profiles_from_json(kind: str, document: bytes) -> Any:
    if type(document) is not bytes or len(document) > _limit(kind):
        raise ContractError(_ERROR)
    try:
        value = loads(document.decode("utf-8", errors="strict"))
        validate_profiles(kind, value)
    except (ValueError, TypeError, RecursionError):
        pass
    else:
        return value
    raise ContractError(_ERROR)
