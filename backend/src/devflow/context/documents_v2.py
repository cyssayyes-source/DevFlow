"""Bounded context.v2 evidence bound to the distinct generic model protocol."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import fields
from functools import lru_cache
from hashlib import sha256
from typing import Any, cast

from contracts.validation import ContractError, loads, validate
from devflow.infrastructure.models.documents_v2 import validate_model_input
from devflow.runtime.ports.context import PreparedContext
from devflow.runtime.ports.context import SourceVersion
from devflow.runtime.ports.context_v2 import HistoricalRunResult

from . import documents as common


SCHEMA_URI = "https://schemas.devflow.invalid/context/v2/context.schema.json"
_KINDS = frozenset({"ContextAssembly", "ContextManifest", "HistoricalRunResult"})
_BINDING_FIELDS = ("role", "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")


def _exposure_binding(value: dict[str, Any], exposure: dict[str, Any] | None = None) -> None:
    reference = value["tool_exposure_ref"]
    common._integers(reference, "size_bytes")
    common._integers(value["tool_catalog"], "version")
    common._integers(value["tool_catalog"]["manifest_ref"], "size_bytes")
    common._require(0 < reference["size_bytes"] <= 262_144)
    common._require(value["tool_exposure_digest"] == reference["sha256"])
    if exposure is not None:
        common.validate_context_document("ModelToolExposure", exposure)
        content = common._bytes(exposure)
        common._require(reference["size_bytes"] == len(content))
        common._require(reference["sha256"] == sha256(content).hexdigest())
        common._require(value["role"] == exposure["role"])
        common._require(common._bytes(value["tool_catalog"]) == common._bytes(exposure["catalog"]))
        common._require(common._digest(value["model_profile"]) == exposure["profile_digest"])


def validate_context_document(kind: str, value: Any) -> None:
    """Validate the explicit v2 envelope and its immutable scope, without I/O."""
    try:
        common._require(kind in _KINDS)
        common._bytes(value)
        schema = ("https://schemas.devflow.invalid/agent/v3/context-entry.schema.json"
                  if kind == "ContextAssembly" and isinstance(value, dict)
                  and value.get("tool_exposure", {}).get("role") == "planner" else SCHEMA_URI)
        validate(schema, value, kind)
        if kind == "HistoricalRunResult":
            common._integers(value, "message_version")
            common._sources([value["source"]])
            common._require(value["formal_result_message_id"] == value["message_id"])
            common._require(value["source"]["source_id"] == value["message_id"])
            common._require(value["source"]["workspace_id"] == value["workspace_id"])
            common._require(value["source"]["version"] == value["message_version"])
            common._require(value["source"]["sha256"] == value["message_sha256"])
            common._require(sha256(value["content"].encode("utf-8")).hexdigest() == value["message_sha256"])
        elif kind == "ContextAssembly":
            common._integers(value, "schema_version")
            validate_model_input(value["bundle"])
            _exposure_binding(value["bundle"], value["tool_exposure"])
        else:
            common._integers(value, "schema_version")
            common._semantics("ContextManifest", value)
            _exposure_binding(value)
            common._require(value["tool_exposure_sha256"] == value["tool_exposure_digest"])
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, RecursionError, UnicodeError):
        raise common.ContextDocumentError() from None


def encode_context_document(kind: str, value: Any) -> bytes:
    if kind == "HistoricalRunResult" and type(value) is HistoricalRunResult:
        value = {field.name: getattr(value, field.name) for field in fields(value)}
        common._require(type(value["source"]) is SourceVersion)
        value["source"] = {field.name: getattr(value["source"], field.name) for field in fields(value["source"])}
    validate_context_document(kind, value)
    return common._bytes(value)


def _decode_document(kind: str, content: bytes) -> dict[str, Any]:
    try:
        common._require(type(content) is bytes and 0 < len(content) <= common.MAX_DOCUMENT_BYTES)
        value = loads(content)
        validate_context_document(kind, value)
        return cast(dict[str, Any], value)
    except (ContractError, ValueError, TypeError, KeyError, RecursionError, UnicodeError):
        raise common.ContextDocumentError() from None


@lru_cache(maxsize=128)
def _decoded_manifest(content: bytes) -> dict[str, Any]:
    return _decode_document("ContextManifest", content)


def decode_context_document(kind: str, content: bytes) -> dict[str, Any]:
    """Keep v2 metadata separate from frozen v1 facts and mutable caller objects."""
    if (type(kind) is str and kind == "ContextManifest" and type(content) is bytes
            and 0 < len(content) <= common._MAX_CACHED_BYTES):
        return deepcopy(_decoded_manifest(content))
    return _decode_document(kind, content)


def decode_historical_result(content: bytes) -> HistoricalRunResult:
    value = decode_context_document("HistoricalRunResult", content)
    value["source"] = SourceVersion(**value["source"])
    return HistoricalRunResult(**value)


def validate_prepared_context(prepared: PreparedContext) -> None:
    """Check all loaded generic documents; runtime still owns freshness and ACLs."""
    assembly, manifest = common._validate_prepared_context(
        prepared, decode_document=decode_context_document, validate_input=validate_model_input,
    )
    for field in _BINDING_FIELDS:
        common._require(common._bytes(manifest[field]) == common._bytes(assembly["bundle"][field]))
