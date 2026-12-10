"""Bounded, offline validation for versioned native and external tools."""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from copy import deepcopy
from threading import RLock
from typing import Any, Callable, cast

from jsonschema import Draft202012Validator
from referencing import Registry

from contracts.validation import ContractError, loads, validate
from contracts.tools_v2 import validate_tool_fact
from devflow.runtime.ports.tools import ArtifactRef, SchemaRef


ArtifactReader = Callable[[ArtifactRef, int], bytes]


def canonical_bytes(value: Any, maximum: int = 1048576) -> bytes:
    # Check before encoding so a hostile container cannot exhaust the encoder.
    pending = [(value, 0)]
    nodes = 0
    minimum_bytes = 0
    while pending:
        item, depth = pending.pop()
        nodes += 1
        if nodes > 20000 or depth > 32:
            raise ContractError("JSON complexity limit exceeded", "TOOL_PAYLOAD_TOO_LARGE")
        if type(item) is dict:
            if len(item) > 10000 or not all(type(key) is str for key in item):
                raise ContractError("Invalid JSON object")
            pending.extend((key, depth + 1) for key in item)
            pending.extend((child, depth + 1) for child in item.values())
            minimum_bytes += 2 + max(0, 2 * len(item) - 1)
        elif type(item) is list:
            if len(item) > 10000:
                raise ContractError("JSON collection limit exceeded", "TOOL_PAYLOAD_TOO_LARGE")
            pending.extend((child, depth + 1) for child in item)
            minimum_bytes += 2 + max(0, len(item) - 1)
        elif type(item) is str:
            minimum_bytes += len(item) + 2
        elif item is not None and type(item) not in (str, bool, int, float):
            raise ContractError("Value is outside the JSON data model")
        else:
            minimum_bytes += 1
        if minimum_bytes > maximum:
            raise ContractError("JSON byte limit exceeded", "TOOL_PAYLOAD_TOO_LARGE")
    encoded = bytearray()
    try:
        encoder = json.JSONEncoder(sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        for chunk in encoder.iterencode(value):
            part = chunk.encode("utf-8")
            if len(encoded) + len(part) > maximum:
                raise ContractError("JSON byte limit exceeded", "TOOL_PAYLOAD_TOO_LARGE")
            encoded.extend(part)
    except ContractError:
        raise
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise ContractError("Invalid canonical JSON") from exc
    data = bytes(encoded)
    loads(data)
    return data


def digest(value: Any, maximum: int = 1048576) -> str:
    return hashlib.sha256(canonical_bytes(value, maximum)).hexdigest()


def read_artifact(reader: ArtifactReader, reference: ArtifactRef, maximum: int) -> bytes:
    validate("tools.schema.json", reference, "ArtifactRef")
    if reference["size_bytes"] > maximum:
        raise ContractError("Artifact exceeds limit", "TOOL_PAYLOAD_TOO_LARGE")
    data = reader(reference.copy(), maximum)
    if type(data) is not bytes or len(data) != reference["size_bytes"] or len(data) > maximum:
        raise ContractError("Artifact length mismatch", "ARTIFACT_INTEGRITY_FAILED")
    if hashlib.sha256(data).hexdigest() != reference["sha256"]:
        raise ContractError("Artifact digest mismatch", "ARTIFACT_INTEGRITY_FAILED")
    return data


# No retrieval callback: unknown references fail without performing network IO.
_INLINE_REGISTRY = Registry()


def validate_harness(kind: str, value: Any) -> None:
    canonical_bytes(value)
    validate_tool_fact(kind, value)


class SchemaCatalog:
    """Conservative inline JSON Schema subset with bounded compilation cache.

    Unsupported features are rejected, including regex and all references. The
    frozen six-tool schemas continue to use contracts.tools, without rewriting.
    """

    _KEYS = frozenset({"$schema", "$id", "title", "description", "type", "properties", "required",
                       "additionalProperties", "items", "minItems", "maxItems", "minLength", "maxLength",
                       "minimum", "maximum", "enum", "const"})

    def __init__(self, reader: ArtifactReader, *, cache_size: int = 128) -> None:
        if not 1 <= cache_size <= 1024:
            raise ValueError("Invalid schema cache size")
        self._reader = reader
        self._cache_size = cache_size
        self._cache: OrderedDict[tuple[str, str], Draft202012Validator] = OrderedDict()
        self._lock = RLock()

    def compile(self, reference: SchemaRef) -> Draft202012Validator:
        """Return a detached validator for callers that may edit its schema."""
        return Draft202012Validator(self.document(reference), registry=_INLINE_REGISTRY)

    def document(self, reference: SchemaRef) -> dict[str, Any]:
        """Return a verified schema copy without exposing the cached validator."""
        return cast(dict[str, Any], deepcopy(self._compiled(reference).schema))

    def _compiled(self, reference: SchemaRef) -> Draft202012Validator:
        validate_harness("SchemaRef", reference)
        if reference["sha256"] != reference["document_ref"]["sha256"]:
            raise ContractError("Schema digest mismatch")
        data = read_artifact(self._reader, reference["document_ref"], 65536)
        key = (reference["schema_id"], reference["sha256"])
        # Read and hash before reuse: compilation is cached, artifact authority is not.
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
            schema = loads(data)
            if type(schema) is not dict or schema.get("$id") != reference["schema_id"]:
                raise ContractError("Schema identifier mismatch")
            self.check_document(schema)
            compiled = Draft202012Validator(schema, registry=_INLINE_REGISTRY)
            self._cache[key] = compiled
            if len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
            return compiled

    def check_document(self, schema: Any) -> None:
        """Validate unregistered discovery material with the same offline subset."""
        canonical_bytes(schema, 65536)
        self._check_subset(schema)
        try:
            Draft202012Validator.check_schema(schema)
        except Exception as exc:
            raise ContractError("Invalid tool schema", "TOOL_SCHEMA_UNSUPPORTED") from exc

    def _check_subset(self, schema: Any) -> None:
        pending = [(schema, 0)]
        nodes = 0
        while pending:
            node, depth = pending.pop()
            nodes += 1
            if nodes > 512 or depth > 16 or type(node) is not dict or set(node) - self._KEYS:
                raise ContractError("Unsupported tool schema", "TOOL_SCHEMA_UNSUPPORTED")
            # Schema keywords can be evaluated on invalid instances even when
            # their declared type differs, so inspect every supported location.
            if "properties" in node:
                properties = node["properties"]
                if type(properties) is not dict or len(properties) > 64:
                    raise ContractError("Tool properties must be bounded", "TOOL_SCHEMA_UNSUPPORTED")
                pending.extend((child, depth + 1) for child in properties.values())
            if "items" in node:
                pending.append((node["items"], depth + 1))
            if "additionalProperties" in node and node["additionalProperties"] is not False:
                raise ContractError("Tool objects must be closed", "TOOL_SCHEMA_UNSUPPORTED")
            kind = node.get("type")
            if type(kind) is list:
                if (len(kind) != 2 or not all(type(item) is str for item in kind)
                        or kind.count("null") != 1):
                    raise ContractError("Unsupported nullable tool schema", "TOOL_SCHEMA_UNSUPPORTED")
                kind = next(item for item in kind if item != "null")
            if kind == "object":
                if node.get("additionalProperties") is not False:
                    raise ContractError("Tool objects must be bounded and closed", "TOOL_SCHEMA_UNSUPPORTED")
            elif kind == "array":
                maximum = node.get("maxItems")
                if type(maximum) is not int or not 0 <= maximum <= 10000 or "items" not in node:
                    raise ContractError("Tool arrays require a limit", "TOOL_SCHEMA_UNSUPPORTED")
            elif kind == "string":
                maximum = node.get("maxLength")
                if type(maximum) is not int or not 0 <= maximum <= 1048576:
                    raise ContractError("Tool strings require a limit", "TOOL_SCHEMA_UNSUPPORTED")
            elif kind not in ("integer", "number", "boolean", "null"):
                raise ContractError("Unsupported tool schema type", "TOOL_SCHEMA_UNSUPPORTED")
            if "enum" in node and (type(node["enum"]) is not list or len(node["enum"]) > 128):
                raise ContractError("Tool enum limit exceeded", "TOOL_SCHEMA_UNSUPPORTED")

    def validate(self, reference: SchemaRef, value: Any, maximum: int) -> None:
        canonical_bytes(value, maximum)
        if next(self._compiled(reference).iter_errors(value), None) is not None:
            raise ContractError("Tool payload does not match schema", "TOOL_SCHEMA_VALIDATION_FAILED")
