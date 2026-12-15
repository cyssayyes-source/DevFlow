"""Stable JSON encoding shared by API and persistence adapters."""

from __future__ import annotations

import json
from typing import Any

from contracts.validation import loads


def canonical_json(value: Any) -> str:
    """Encode a JSON value deterministically and reject non-JSON values."""
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if loads(encoded) != value:
        raise ValueError("Value is outside the JSON data model")
    return encoded
