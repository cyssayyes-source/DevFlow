"""Strict bounded documents for the native generation exchange."""

from __future__ import annotations

import json
from typing import Any

from .validation import ContractError, loads, validate, validate_run_invariants


SCHEMA_URI = "https://schemas.devflow.invalid/desktop-generation/v1/generation.schema.json"
MAX_REQUEST_BYTES = 16384
MAX_RESPONSE_BYTES = 262144
KINDS = frozenset({
    "IntentReference", "PrepareRequest", "PreparedGeneration", "ConfirmRequest",
    "ResolveRequest", "RevokeRequest", "GenerationStatus", "Error",
})
_RESPONSE_KINDS = frozenset({"PreparedGeneration", "GenerationStatus"})
_ERROR = "Invalid generation document"


def _limit(kind: str) -> int:
    if type(kind) is not str or kind not in KINDS:
        raise ContractError(_ERROR)
    return MAX_RESPONSE_BYTES if kind in _RESPONSE_KINDS else MAX_REQUEST_BYTES


def _exact_numbers(value: Any) -> None:
    # These documents have integer counters only; boolean fields remain booleans.
    if type(value) is float:
        raise ContractError(_ERROR)
    if type(value) is dict:
        for child in value.values():
            _exact_numbers(child)
    elif type(value) is list:
        for child in value:
            _exact_numbers(child)


def _status(value: Any) -> None:
    if value["run"] is not None:
        validate_run_invariants(value["run"], version=2)


def _bindings(kind: str, value: Any) -> None:
    if kind == "GenerationStatus":
        _status(value)
    if kind == "PreparedGeneration":
        _status(value["status"])
        binding, profile, selection = value["provider_binding"], value["model_profile"], value["request"]["model"]
        if (
            any(binding[key] != profile[key] for key in ("provider_id", "api_profile", "config_version"))
            or any(selection[key] != profile[key] for key in ("provider_id", "api_profile", "model_id"))
            or ("configuration_ref" in selection and selection["configuration_ref"] != binding["config_id"])
            or value["execution_mode"] != value["request"]["execution_mode"]
            or value["instance_id"] != value["status"]["instance_id"]
            or value["intent"] != value["status"]["intent"]
            or (value["request"].get("history_selection") != "automatic.v1"
                and [source["id"] for source in value["sources"]] != value["request"].get("source_message_ids", []))
        ):
            raise ContractError(_ERROR)


def _encode(kind: str, value: Any) -> bytes:
    limit = _limit(kind)
    try:
        validate(SCHEMA_URI, value, kind)
        _exact_numbers(value)
        _bindings(kind, value)
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(encoded) > limit:
            raise ContractError(_ERROR)
    except (ContractError, UnicodeError, TypeError, ValueError, RecursionError):
        pass
    else:
        return encoded
    # Keep parse and validation exceptions out of the public error chain.
    raise ContractError(_ERROR)


def validate_generation(kind: str, value: Any) -> None:
    _encode(kind, value)


def generation_to_json(kind: str, value: Any) -> bytes:
    return _encode(kind, value)


def generation_from_json(kind: str, document: bytes) -> Any:
    if type(document) is not bytes or len(document) > _limit(kind):
        raise ContractError(_ERROR)
    try:
        value = loads(document.decode("utf-8", errors="strict"))
    except (ContractError, UnicodeError, ValueError, RecursionError):
        pass
    else:
        validate_generation(kind, value)
        return value
    raise ContractError(_ERROR)
