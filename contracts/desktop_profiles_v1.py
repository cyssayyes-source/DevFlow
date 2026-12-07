"""Strict bounded non-secret desktop profile registration documents."""

from __future__ import annotations

import ipaddress
import json
import re
from typing import Any
from urllib.parse import urlsplit

from .validation import ContractError, loads, validate


SCHEMA_URI = "https://schemas.devflow.invalid/desktop-profiles/v1/profiles.schema.json"
MAX_REQUEST_BYTES = 16384
MAX_RESPONSE_BYTES = 262144
KINDS = frozenset({
    "Proposal", "RegisterRequest", "RevokeRequest", "GetRequest", "ListRequest", "HistoryRequest",
    "ProfileRecord", "MutationReceipt", "MutationResult", "RecordResult", "ProfilePage", "ProfileHistory", "Error",
})
_RESPONSE_KINDS = frozenset({
    "ProfileRecord", "MutationReceipt", "MutationResult", "RecordResult", "ProfilePage", "ProfileHistory",
})
_ERROR = "Invalid desktop profile document"


def _limit(kind: str) -> int:
    if type(kind) is not str or kind not in KINDS:
        raise ContractError(_ERROR)
    return MAX_RESPONSE_BYTES if kind in _RESPONSE_KINDS else MAX_REQUEST_BYTES


def _exact_numbers(value: Any) -> None:
    if type(value) is float:
        raise ContractError(_ERROR)
    if type(value) is dict:
        for child in value.values():
            _exact_numbers(child)
    elif type(value) is list:
        for child in value:
            _exact_numbers(child)


def _endpoint(value: str) -> None:
    # Parse the HTTPS base without DNS or importing the runtime credential layer.
    parsed = urlsplit(value)
    host, port = parsed.hostname, parsed.port
    if (parsed.scheme != "https" or not host or parsed.username is not None or parsed.password is not None
            or parsed.netloc.endswith(":") or port == 0):
        raise ContractError(_ERROR)
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
        labels = host.split(".")
        if (len(host) > 253 or any(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) is None
                for label in labels) or all(re.fullmatch(r"[0-9]+", label) for label in labels)
                or re.fullmatch(r"0x[0-9a-f]+", host)):
            raise ContractError(_ERROR)
    authority = r"\[[0-9a-fA-F:.]+\](?::[0-9]+)?" if address is not None and address.version == 6 else r"[A-Za-z0-9.-]+(?::[0-9]+)?"
    if (re.fullmatch(authority, parsed.netloc) is None
            or re.fullmatch(r"(?:/[A-Za-z0-9._~-]+)*/?", parsed.path) is None
            or any(part in (".", "..") for part in parsed.path.split("/"))):
        raise ContractError(_ERROR)


def _record(value: Any) -> None:
    proposal, binding, model = value["proposal"], value["provider_binding"], value["model_profile"]
    _endpoint(proposal["endpoint"])
    if (
        any(proposal[key] != binding[key] for key in ("config_id", "provider_id", "endpoint", "credential_ref"))
        or any(binding[key] != model[key] for key in ("provider_id", "api_profile", "config_version"))
        or proposal["model_id"] != model["model_id"]
        or value["profile_version"] != binding["config_version"]
        or binding["config_version"] != (proposal["expected_version"] or 0) + 1
    ):
        raise ContractError(_ERROR)


def _invariants(kind: str, value: Any) -> None:
    if kind == "Proposal":
        _endpoint(value["endpoint"])
    elif kind == "RegisterRequest":
        _endpoint(value["proposal"]["endpoint"])
    elif kind == "ProfileRecord":
        _record(value)
    elif kind in ("RecordResult", "MutationResult"):
        record = value["record"]
        if record is not None:
            _record(record)
        if kind == "MutationResult":
            receipt = value["receipt"]
            if (receipt is None) != (record is None):
                raise ContractError(_ERROR)
            if receipt is not None and (
                receipt["config_id"] != record["proposal"]["config_id"]
                or receipt["config_version"] != record["profile_version"]
                or receipt["profile_sha256"] != record["profile_sha256"]
            ):
                raise ContractError(_ERROR)
    elif kind in ("ProfilePage", "ProfileHistory"):
        items = value["items"]
        for item in items:
            _record(item)
        if kind == "ProfilePage":
            keys = [item["proposal"]["config_id"] for item in items]
            cursor = value["next_after"]
            if any(item["status"] == "historical" for item in items):
                raise ContractError(_ERROR)
        else:
            keys = [item["profile_version"] for item in items]
            cursor = value["next_after_version"]
            if any(item["proposal"]["config_id"] != value["config_id"] for item in items):
                raise ContractError(_ERROR)
        if (any(left >= right for left, right in zip(keys, keys[1:]))
                or (cursor is not None and (not keys or cursor != keys[-1]))):
            raise ContractError(_ERROR)


def _encode(kind: str, value: Any) -> bytes:
    limit = _limit(kind)
    try:
        validate(SCHEMA_URI, value, kind)
        _exact_numbers(value)
        _invariants(kind, value)
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(encoded) > limit:
            raise ContractError(_ERROR)
    except (ContractError, UnicodeError, TypeError, ValueError, RecursionError):
        pass
    else:
        return encoded
    raise ContractError(_ERROR)


def validate_profiles(kind: str, value: Any) -> None:
    _encode(kind, value)


def profiles_to_json(kind: str, value: Any) -> bytes:
    return _encode(kind, value)


def profiles_from_json(kind: str, document: bytes) -> Any:
    if type(document) is not bytes or len(document) > _limit(kind):
        raise ContractError(_ERROR)
    try:
        value = loads(document.decode("utf-8", errors="strict"))
    except (ContractError, UnicodeError, ValueError, RecursionError):
        pass
    else:
        validate_profiles(kind, value)
        return value
    raise ContractError(_ERROR)
