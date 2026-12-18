"""Stable JSON encoding shared by API and persistence adapters."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from contracts.validation import loads


def canonical_json(value: Any) -> str:
    """Encode a JSON value deterministically and reject non-JSON values."""
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if loads(encoded) != value:
        raise ValueError("Value is outside the JSON data model")
    return encoded


def canonical_digest(value: Any) -> str:
    """Hash any value in the canonical JSON data model."""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def request_digest(request: Any) -> str:
    """Hash a parsed JSON request including its command and resource scope."""
    return canonical_digest(request)
