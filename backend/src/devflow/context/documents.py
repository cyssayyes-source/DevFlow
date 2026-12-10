"""Bounded offline context documents; current facts still come from runtime.

The public schema is the only structural source. These checks bind its digests
and selections; they do not read artifacts or prove freshness or authorization.
"""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import fields, is_dataclass
from functools import lru_cache
from hashlib import sha256
import json
from typing import Any

from contracts.modules_v2 import validate_model_input
from contracts.tools_v2 import validate_tool_fact
from contracts.validation import ContractError, loads, validate
from devflow.runtime.ports.context import (
    CapacityPolicy, InputMeasurement, PreparedContext, SourceGuard, SourceVersion,
)


SCHEMA_URI = "https://schemas.devflow.invalid/context/v1/context.schema.json"
MAX_DOCUMENT_BYTES = 1_048_576
_MAX_CACHED_BYTES = 65_536
_CACHED_KINDS = frozenset({"SourceGuard", "ModelToolExposure", "ContextManifest"})
_TYPES = {
    "SourceVersion": SourceVersion, "SourceGuard": SourceGuard,
    "CapacityPolicy": CapacityPolicy, "InputMeasurement": InputMeasurement,
}
_KINDS = frozenset((*_TYPES, "ModelToolExposure", "ContextAssembly", "ContextManifest", "ManifestUnit"))


class ContextDocumentError(ValueError):
    code = "CONTEXT_DOCUMENT_INVALID"

    def __init__(self) -> None:
        super().__init__("Context document rejected")


def _require(condition: bool) -> None:
    if not condition:
        raise ContextDocumentError()


def _bytes(value: Any) -> bytes:
    # Bound traversal before JSON encoding, including cyclic or wide containers.
    pending = [(value, 0)]
    nodes = 0
    minimum_bytes = 0
    while pending:
        item, depth = pending.pop()
        nodes += 1
        _require(nodes <= 100_000 and depth <= 64)
        if type(item) is dict:
            _require(len(item) <= 10_000 and all(type(key) is str for key in item))
            pending.extend((key, depth + 1) for key in item)
            pending.extend((child, depth + 1) for child in item.values())
            minimum_bytes += 2 + len(item)
        elif type(item) is list:
            _require(len(item) <= 10_000)
            pending.extend((child, depth + 1) for child in item)
            minimum_bytes += 2 + len(item)
        elif type(item) is str:
            minimum_bytes += len(item) + 2
        else:
            _require(item is None or type(item) in (bool, int, float))
            minimum_bytes += 1
        _require(minimum_bytes <= MAX_DOCUMENT_BYTES)
    result = bytearray()
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    for chunk in encoder.iterencode(value):
        part = chunk.encode("utf-8")
        _require(len(result) + len(part) <= MAX_DOCUMENT_BYTES)
        result.extend(part)
    return bytes(result)


def _digest(value: Any) -> str:
    return sha256(_bytes(value)).hexdigest()


def _integers(value: dict[str, Any], *names: str) -> None:
    _require(all(type(value[name]) is int for name in names))


def _sources(values: list[dict[str, Any]], *, active: bool = True) -> None:
    ids = [value["source_id"] for value in values]
    _require(ids == sorted(set(ids)))
    _require(len({value["workspace_id"] for value in values}) <= 1)
    for value in values:
        _integers(value, "version", "validity_version")
        _require(not active or value["status"] == "active")


def _capacity(value: dict[str, Any]) -> int:
    _integers(value, *value)
    budget = min(value["input_limit_tokens"], value["context_tokens"] - value["max_output_tokens"] - value["margin_tokens"])
    _require(budget > 0)
    return int(budget)


def _semantics(kind: str, value: dict[str, Any]) -> None:
    if kind == "SourceVersion":
        _integers(value, "version", "validity_version")
    elif kind == "SourceGuard":
        _sources(value["sources"])
        _require(_digest(value["sources"]) == value["source_validity_digest"])
    elif kind == "CapacityPolicy":
        _capacity(value)
    elif kind == "InputMeasurement":
        _integers(value, "input_tokens", "request_bytes")
    elif kind == "ManifestUnit":
        _integers(value, "ordinal")
    elif kind == "ModelToolExposure":
        validate_tool_fact("ModelToolExposure", value)
        _integers(value["catalog"], "version")
        _integers(value["catalog"]["manifest_ref"], "size_bytes")
        for entry in value["entries"]:
            _integers(entry["tool"], "version")
            _integers(entry["tool"]["definition_ref"], "size_bytes")
            _integers(entry["provider_schema_ref"], "size_bytes")
    elif kind == "ContextAssembly":
        _integers(value, "schema_version")
        _integers(value["bundle"], "schema_version")
        _integers(value["bundle"]["context"], "execution_epoch", "context_revision", "based_input_seq")
        _integers(value["bundle"]["model_profile"], "config_version")
        validate_model_input(value["bundle"])
        _semantics("ModelToolExposure", value["tool_exposure"])
        _require(value["tool_exposure"]["profile_digest"] == _digest(value["bundle"]["model_profile"]))
    elif kind == "ContextManifest":
        _integers(value, "schema_version", "input_budget_tokens")
        _integers(value["context"], "execution_epoch", "context_revision", "based_input_seq")
        _sources(value["sources"])
        _sources(value["candidate_sources"])
        _require(all(source["workspace_id"] == value["context"]["workspace_id"] for source in value["candidate_sources"]))
        _require(value["source_validity_digest"] == _digest(value["sources"]))
        candidates = {source["source_id"]: source for source in value["candidate_sources"]}
        _require(all(candidates.get(source["source_id"]) == source for source in value["sources"]))
        units = value["units"]
        _require(len({unit["unit_id"] for unit in units}) == len(units))
        ordinals = [unit["ordinal"] for unit in units]
        _require(ordinals == sorted(set(ordinals)))
        selected_sources: set[str] = set()
        retained = {(unit["unit_sha256"], tuple(sorted(unit["source_ids"]))) for unit in units if unit["selected"]}
        _require(any(unit["selected"] and unit["mandatory"] for unit in units))
        for unit in units:
            _semantics("ManifestUnit", unit)
            _require(all(source_id in candidates for source_id in unit["source_ids"]))
            if unit["selected"]:
                selected_sources.update(unit["source_ids"])
            elif unit["reason"] == "duplicate":
                _require((unit["unit_sha256"], tuple(sorted(unit["source_ids"]))) in retained)
        _require(selected_sources == {source["source_id"] for source in value["sources"]})
        budget = _capacity(value["capacity"])
        _semantics("InputMeasurement", value["measurement"])
        _require(value["input_budget_tokens"] == budget)
        _require(value["measurement"]["profile_sha256"] == value["model_profile_sha256"])
        _require(value["measurement"]["input_tokens"] <= budget)
        _require(value["measurement"]["request_bytes"] <= value["capacity"]["max_request_bytes"])


def validate_context_document(kind: str, value: Any) -> None:
    """Validate raw JSON facts without granting current-source or artifact access."""
    try:
        _require(kind in _KINDS)
        _bytes(value)
        schema = ("https://schemas.devflow.invalid/agent/v3/context-entry.schema.json"
                  if kind == "ModelToolExposure" and isinstance(value, dict) and value.get("role") == "planner"
                  else SCHEMA_URI)
        validate(schema, value, kind)
        _semantics(kind, value)
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, RecursionError, UnicodeError):
        raise ContextDocumentError() from None


def encode_context_document(kind: str, value: Any) -> bytes:
    """Serialize a domain value or a raw document using canonical local JSON."""
    try:
        if kind in _TYPES and type(value) is _TYPES[kind]:
            if not is_dataclass(value) or isinstance(value, type):
                raise ContextDocumentError()
            value = {field.name: getattr(value, field.name) for field in fields(value)}
            if kind == "SourceGuard":
                _require(type(value["sources"]) is tuple and len(value["sources"]) <= 1024)
                _require(all(type(source) is SourceVersion for source in value["sources"]))
                value["sources"] = [
                    {field.name: getattr(source, field.name) for field in fields(source)}
                    for source in value["sources"]
                ]
        validate_context_document(kind, value)
        return _bytes(value)
    except (ContractError, ValueError, TypeError, RecursionError, UnicodeError):
        raise ContextDocumentError() from None


def _decode_document(kind: str, content: bytes) -> Any:
    """Read a bounded fact, constructing the four plain context DTOs when known."""
    try:
        _require(type(content) is bytes and 0 < len(content) <= MAX_DOCUMENT_BYTES)
        value = loads(content)
        validate_context_document(kind, value)
        if kind == "SourceGuard":
            value["sources"] = tuple(SourceVersion(**source) for source in value["sources"])
        if kind in _TYPES:
            return _TYPES[kind](**value)
        return value
    except (ContractError, ValueError, TypeError, KeyError, RecursionError, UnicodeError):
        raise ContextDocumentError() from None


@lru_cache(maxsize=128)
def _decoded_metadata(kind: str, content: bytes) -> Any:
    return _decode_document(kind, content)


def decode_context_document(kind: str, content: bytes) -> Any:
    """Decode fixed-schema metadata, without retaining messages or authority."""
    if (type(kind) is str and kind in _CACHED_KINDS and type(content) is bytes
            and 0 < len(content) <= _MAX_CACHED_BYTES):
        return deepcopy(_decoded_metadata(kind, content))
    return _decode_document(kind, content)


def _verify_units(
    manifest: dict[str, Any], bundle: dict[str, Any], *,
    validate_input: Callable[[dict[str, Any]], None] = validate_model_input,
) -> None:
    messages = bundle["messages"]
    encoded = [_bytes(message) for message in messages]
    offset = 0
    for unit in manifest["units"]:
        if not unit["selected"]:
            continue
        start = offset
        digest = sha256(b"[")
        while offset < len(messages):
            if offset != start:
                digest.update(b",")
            digest.update(encoded[offset])
            offset += 1
            candidate = digest.copy()
            candidate.update(b"]")
            if candidate.hexdigest() == unit["unit_sha256"]:
                validate_input({**bundle, "messages": messages[start:offset]})
                break
        else:
            raise ContextDocumentError()
    _require(offset == len(messages))


def validate_prepared_context(prepared: PreparedContext) -> None:
    """Bind the complete already loaded artifact set before runtime publication.

    This checks canonical bytes and digest relationships. It does not verify
    request-meter accuracy, source freshness, catalog contents or artifact ACLs.
    """
    _validate_prepared_context(prepared, decode_document=decode_context_document, validate_input=validate_model_input)


def _validate_prepared_context(
    prepared: PreparedContext, *, decode_document: Callable[[str, bytes], Any],
    validate_input: Callable[[dict[str, Any]], None],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Bind shared context facts after the caller's explicit domain validation."""
    try:
        _require(type(prepared) is PreparedContext)
        assembly = decode_document("ContextAssembly", prepared.assembly_bytes)
        manifest = decode_document("ContextManifest", prepared.manifest_bytes)
        exposure = decode_context_document("ModelToolExposure", prepared.exposure.document_bytes)
        guard_bytes = encode_context_document("SourceGuard", prepared.source_guard)
        measurement_bytes = encode_context_document("InputMeasurement", prepared.measurement)
        for raw, expected in (
            (prepared.input_bytes, prepared.input_sha256), (prepared.assembly_bytes, prepared.assembly_sha256),
            (prepared.manifest_bytes, prepared.manifest_sha256), (prepared.exposure.document_bytes, prepared.exposure.sha256),
        ):
            _require(type(raw) is bytes and 0 < len(raw) <= MAX_DOCUMENT_BYTES)
            _require(sha256(raw).hexdigest() == expected and _bytes(loads(raw)) == raw)
        _require(_bytes(assembly["bundle"]) == prepared.input_bytes)
        _require(assembly["tool_exposure"] == exposure)
        _require(manifest["context"] == assembly["bundle"]["context"])
        _require(manifest["role"] == exposure["role"])
        _require(manifest["model_profile_sha256"] == exposure["profile_digest"])
        _require(manifest["input_sha256"] == prepared.input_sha256)
        _require(manifest["assembly_sha256"] == prepared.assembly_sha256)
        _require(manifest["tool_exposure_sha256"] == prepared.exposure.sha256)
        _require(measurement_bytes == _bytes(manifest["measurement"]))
        _require(guard_bytes == _bytes({
            "assembly_id": manifest["assembly_id"], "context_sha256": _digest(manifest["context"]),
            "source_validity_digest": manifest["source_validity_digest"],
            "manifest_sha256": prepared.manifest_sha256, "sources": manifest["sources"],
        }))
        _require(len(prepared.assembly_bytes) <= manifest["capacity"]["max_request_bytes"])
        _require(len(assembly["bundle"]["messages"]) <= manifest["capacity"]["max_messages"])
        _verify_units(manifest, assembly["bundle"], validate_input=validate_input)
        return assembly, manifest
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, RecursionError, UnicodeError):
        raise ContextDocumentError() from None
