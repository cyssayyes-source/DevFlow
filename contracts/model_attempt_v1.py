"""Bounded attempt envelopes; model.v2 steps and artifacts remain unchanged.

Validation preserves the original attempt number and checks metadata bindings.
It does not grant admission, verify artifact bytes or establish retirement.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any, cast

from .validation import ContractError, _check_json, loads, validate


CONTRACT_VERSION = "model-attempt.v1"
SCHEMA_URI = "https://schemas.devflow.invalid/model-attempt/v1/attempt.schema.json"
MAX_ATTEMPT_NUMBER = 9007199254740991
MAX_DOCUMENT_BYTES = 8 * 1024 * 1024
_MAX_CACHED_BYTES = 65_536
KINDS = frozenset({"ModelAttemptRequest", "ModelAttemptResult"})
_BINDING_FIELDS = ("role", "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")
_ERROR = "Invalid model attempt document"
_CODE = "MODEL_ATTEMPT_DOCUMENT_INVALID"


def _require(condition: bool) -> None:
    if not condition:
        raise ContractError(_ERROR, _CODE)


def _exact_numbers(value: Any) -> None:
    if type(value) is float:
        raise ContractError(_ERROR, _CODE)
    if type(value) is dict:
        for child in value.values():
            _exact_numbers(child)
    elif type(value) is list:
        for child in value:
            _exact_numbers(child)


def _scope(value: dict[str, Any]) -> None:
    _require(value["tool_exposure_digest"] == value["tool_exposure_ref"]["sha256"])


def _same(left: dict[str, Any], right: dict[str, Any], fields: tuple[str, ...]) -> None:
    _require(all(left[key] == right[key] for key in fields))


def _invariants(kind: str, value: dict[str, Any]) -> None:
    if kind == "ModelAttemptRequest":
        step = value["step"]
        _scope(step)
        _require(step["input_ref"]["sha256"] == step["input_hash"])
        _require(value["execution_epoch"] == step["context"]["execution_epoch"])
        return
    _scope(value)
    _require(value["execution_epoch"] == value["context"]["execution_epoch"])
    usage = value["usage"]
    if usage["cached_input_tokens"] is not None and usage["input_tokens"] is not None:
        _require(usage["cached_input_tokens"] <= usage["input_tokens"])
    if value["response_complete"]:
        _require(value["finish_reason"] in {"stop", "tool_calls"})
    if value["status"] == "cancelled":
        _require(value["finish_reason"] == "cancelled" and not value["response_complete"])
    continuation = value["continuation_ref"]
    if continuation is not None:
        _scope(continuation)
        _require(continuation["source_run_id"] == value["context"]["run_id"])
        _require(continuation["source_model_step_id"] == value["model_step_id"])
        _require(continuation["source_attempt_id"] == value["attempt_id"])
        _same(continuation, value, ("model_profile", *_BINDING_FIELDS))


def _validate_metadata(kind: str, value: Any) -> None:
    validate(SCHEMA_URI, value, kind)
    _exact_numbers(value)
    _invariants(kind, value)


@lru_cache(maxsize=128)
def _validated_metadata(kind: str, content: bytes) -> None:
    # Only fixed-schema envelope facts are retained, never admission or bodies.
    _validate_metadata(kind, loads(content))


def _encode(kind: str, value: Any) -> bytes:
    _require(type(kind) is str and kind in KINDS)
    try:
        # Reject Python-only values before JSON could normalize them into a hit.
        _check_json(value)
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        _require(len(encoded) <= MAX_DOCUMENT_BYTES)
        if len(encoded) <= _MAX_CACHED_BYTES:
            _validated_metadata(kind, encoded)
        else:
            _validate_metadata(kind, value)
    except (ContractError, UnicodeError, TypeError, ValueError, RecursionError):
        pass
    else:
        return encoded
    raise ContractError(_ERROR, _CODE)


def validate_attempt_request(request: Any) -> None:
    """Validate the explicit new envelope, including its exact original v2 step."""
    _encode("ModelAttemptRequest", request)


def validate_attempt_result(result: Any, *, request: Any = None) -> None:
    """Bind a result to the original new-protocol request without renumbering."""
    _encode("ModelAttemptResult", result)
    if request is not None:
        validate_attempt_request(request)
        _same(result, request["step"], ("context", "model_profile", "model_step_id", *_BINDING_FIELDS))
        _same(result, request, ("attempt_id", "attempt_no", "execution_epoch"))


def encode_attempt_document(kind: str, value: Any, *, request: Any = None) -> bytes:
    """Produce canonical bounded bytes; request is only accepted for a result."""
    encoded = _encode(kind, value)
    if request is not None:
        _require(kind == "ModelAttemptResult")
        validate_attempt_result(value, request=request)
    return encoded


def decode_attempt_document(kind: str, content: bytes, *, request: Any = None) -> dict[str, Any]:
    _require(type(content) is bytes and 0 < len(content) <= MAX_DOCUMENT_BYTES)
    try:
        value = loads(content.decode("utf-8", errors="strict"))
    except (ContractError, UnicodeError, ValueError, RecursionError):
        pass
    else:
        encode_attempt_document(kind, value, request=request)
        return cast(dict[str, Any], value)
    raise ContractError(_ERROR, _CODE)
