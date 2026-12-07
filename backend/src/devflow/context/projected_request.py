"""Validate and count a projected wire body without retaining its JSON bytes."""

from __future__ import annotations

import json
from typing import Any

from devflow.context.builder import ContextError


def _shape(value: Any, depth: int = 0) -> None:
    if depth > 64:
        raise ContextError("CONTEXT_INVALID", "Projected request exceeds the JSON nesting limit")
    if type(value) is dict:
        for key, child in value.items():
            if type(key) is not str:
                raise ContextError("CONTEXT_INVALID", "Projected request has a non-string object key")
            _shape(key, depth + 1)
            _shape(child, depth + 1)
    elif type(value) is list:
        for child in value:
            _shape(child, depth + 1)
    elif value is not None and type(value) not in (str, int, float, bool):
        raise ContextError("CONTEXT_INVALID", "Projected request is outside the JSON data model")


def projected_request_bytes(body: dict[str, Any]) -> int:
    """Count with httpx's JSON options, checking even content after a size limit.

    A caller may classify overflow only after this returns. The complete body
    must remain valid so optional omission cannot conceal a malformed tail.
    Memory is bounded by one encoded scalar rather than the expanded request.
    """
    _shape(body)
    encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    try:
        return sum(len(chunk.encode("utf-8")) for chunk in encoder.iterencode(body))
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ContextError("CONTEXT_INVALID", "Projected request is not finite UTF-8 JSON") from None
