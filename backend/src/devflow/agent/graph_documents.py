"""Versioned, offline candidate graph documents for runtime integration.

The schema is embedded so installed distributions use the same validation as
source checkouts. A can publish GRAPH_DOCUMENT_SCHEMA after consumer review;
this candidate codec does not alter the frozen public v1/v2 contracts.
"""

from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry

from contracts.validation import ContractError, loads
from devflow.runtime.ports import graph as ports


MAX_DOCUMENT_BYTES = 262_144
_ID = {"type": "string", "minLength": 1, "maxLength": 256, "pattern": r"\S"}
_NAMESPACE = {"type": "string", "maxLength": 4096}
_COUNT = {"type": "integer", "minimum": 0, "maximum": 9_007_199_254_740_991}
_VERSION = {**_COUNT, "minimum": 1}
_HASH = {"type": "string", "pattern": "^[0-9a-f]{64}$"}


def _object(**properties: Any) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False,
            "required": list(properties), "properties": properties}


def _ref(name: str) -> dict[str, str]:
    return {"$ref": f"#/$defs/{name}"}


def _nullable(value: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [value, {"type": "null"}]}


_DEFINITIONS = {
    "GraphIdentity": _object(
        run_id=_ID, graph_thread_id=_ID, execution_epoch=_VERSION,
        graph_version=_ID, state_schema_version=_VERSION,
    ),
    "WaitBinding": _object(
        kind={"enum": ["approval", "question"]}, wait_id=_ID, revision=_VERSION,
    ),
    "WaitPosition": _object(
        binding=_ref("WaitBinding"), interrupt_id=_ID, checkpoint_id=_ID,
        checkpoint_namespace=_NAMESPACE, task_id=_ID,
    ),
    "TaskPosition": _object(
        task_id=_ID, node=_ID, checkpoint_namespace=_NAMESPACE, checkpoint_id=_ID,
    ),
    "GraphPosition": _object(
        identity=_ref("GraphIdentity"), checkpoint_id=_ID,
        next_nodes={"type": "array", "items": _ID, "minItems": 1, "maxItems": 1},
        tasks={"type": "array", "items": _ref("TaskPosition"), "maxItems": 32},
        waits={"type": "array", "items": _ref("WaitPosition"), "maxItems": 1},
        kind={"enum": ["boundary", "human_wait", "completion_candidate"]},
    ),
    "ResumeIntent": _object(
        intent_id=_ID, target=_ref("WaitPosition"),
        kind={"enum": ["decision", "answer", "refresh", "withdraw"]}, payload_ref=_ID,
    ),
    "InputBatch": _object(
        batch_id=_ID, execution_epoch=_VERSION, expected_applied_input_seq=_COUNT,
        from_seq=_VERSION, to_seq=_VERSION, previous_context_revision=_COUNT,
        context_revision=_VERSION,
        input_ids={"type": "array", "items": _ID, "minItems": 1,
                   "maxItems": 4096, "uniqueItems": True},
        input_ids_hash=_HASH, inputs_ref=_ID,
    ),
    "AppliedInputs": _object(
        batch=_ref("InputBatch"), position=_ref("GraphPosition"),
        checkpoint_saved={"const": True},
    ),
    "DrainEvidence": _object(
        identity=_ref("GraphIdentity"), driver_stopped={"type": "boolean"},
        writers_stopped={"type": "boolean"}, pending_writes=_COUNT,
        write_failures=_COUNT, checkpoint_id=_nullable(_ID),
    ),
    "WaitEvidence": _object(
        binding=_ref("WaitBinding"),
        status={"enum": ["entered", "not_entered", "consumed", "unverified"]},
        position=_nullable(_ref("GraphPosition")),
        target=_nullable(_ref("WaitPosition")), intent_id=_nullable(_ID),
    ),
}

GRAPH_DOCUMENT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://schemas.devflow.invalid/candidate/graph-v1.schema.json",
    "$defs": _DEFINITIONS,
    "oneOf": [
        _object(schema_version={"const": 1}, type={"const": name}, value=_ref(name))
        for name in _DEFINITIONS
    ],
}
Draft202012Validator.check_schema(GRAPH_DOCUMENT_SCHEMA)
_VALIDATOR = Draft202012Validator(GRAPH_DOCUMENT_SCHEMA, registry=Registry())
_TYPES = {name: getattr(ports, name) for name in _DEFINITIONS}
_CHILDREN = {
    "WaitPosition": {"binding": "WaitBinding"},
    "GraphPosition": {"identity": "GraphIdentity", "tasks": "TaskPosition", "waits": "WaitPosition"},
    "ResumeIntent": {"target": "WaitPosition"},
    "AppliedInputs": {"batch": "InputBatch", "position": "GraphPosition"},
    "DrainEvidence": {"identity": "GraphIdentity"},
    "WaitEvidence": {"binding": "WaitBinding", "position": "GraphPosition", "target": "WaitPosition"},
}


class GraphDocumentError(ValueError):
    code = "GRAPH_DOCUMENT_INVALID"

    def __init__(self) -> None:
        super().__init__("Graph document rejected")


def _require(condition: bool) -> None:
    if not condition:
        raise GraphDocumentError()


def _construct(name: str, document: dict[str, Any]) -> Any:
    fields = dict(document)
    for key, schema in _DEFINITIONS[name]["properties"].items():
        if schema.get("type") == "integer":
            _require(type(fields[key]) is int)
    for key, child_type in _CHILDREN.get(name, {}).items():
        value = fields[key]
        if isinstance(value, list):
            fields[key] = tuple(_construct(child_type, item) for item in value)
        elif value is not None:
            fields[key] = _construct(child_type, value)
    for key in ("input_ids", "next_nodes"):
        if key in fields:
            fields[key] = tuple(fields[key])
    value = _TYPES[name](**fields)
    if isinstance(value, ports.GraphPosition):
        _require(bool(value.waits) == (value.kind == "human_wait"))
        _require(value.kind != "completion_candidate" or value.next_nodes == ("completion_gate",))
        task_keys = {(task.checkpoint_namespace, task.task_id) for task in value.tasks}
        _require(len(task_keys) == len(value.tasks))
        _require(len({task.checkpoint_namespace for task in value.tasks}) == len(value.tasks))
        for task in value.tasks:
            if task.checkpoint_namespace == "":
                _require(task.checkpoint_id == value.checkpoint_id and task.node in value.next_nodes)
        for wait in value.waits:
            _require(any(
                task.task_id == wait.task_id
                and task.checkpoint_namespace == wait.checkpoint_namespace
                and task.checkpoint_id == wait.checkpoint_id
                for task in value.tasks
            ))
    elif isinstance(value, ports.InputBatch):
        encoded = json.dumps(list(value.input_ids), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        _require(value.from_seq == value.expected_applied_input_seq + 1)
        _require(value.to_seq - value.from_seq + 1 == len(value.input_ids))
        _require(value.context_revision == value.previous_context_revision + 1)
        _require(hashlib.sha256(encoded).hexdigest() == value.input_ids_hash)
    elif isinstance(value, ports.AppliedInputs):
        _require(value.batch.execution_epoch == value.position.identity.execution_epoch)
        _require(not value.position.waits)
    elif isinstance(value, ports.DrainEvidence):
        _require(not value.writers_stopped or (value.driver_stopped and value.pending_writes == 0))
    elif isinstance(value, ports.WaitEvidence):
        if value.status == "entered":
            _require(value.position is not None and value.target is not None)
            _require(value.target.binding == value.binding and value.target in value.position.waits)
            _require(value.intent_id is None)
        elif value.status == "consumed":
            _require(value.position is not None and value.intent_id is not None)
            _require(value.target is None and all(wait.binding != value.binding for wait in value.position.waits))
        else:
            _require(value.target is None and value.intent_id is None)
            _require(value.status != "not_entered" or value.position is not None)
            _require(value.position is None or all(wait.binding != value.binding for wait in value.position.waits))
    return value


def _document_identity(value: Any) -> ports.GraphIdentity | None:
    if isinstance(value, ports.GraphIdentity):
        return value
    if isinstance(value, (ports.GraphPosition, ports.DrainEvidence)):
        return value.identity
    if isinstance(value, (ports.AppliedInputs, ports.WaitEvidence)) and value.position is not None:
        return value.position.identity
    return None


def decode_graph_document(
    content: bytes, *, expected_type: type | None = None,
    expected_identity: ports.GraphIdentity | None = None,
) -> Any:
    """Reject invalid evidence and optionally require its exact execution scope.

    Scope-free documents cannot satisfy expected_identity. Validation establishes
    consistency only; ledger ownership and stop evidence still require runtime
    verification before this document can authorize any business transition.
    """
    if type(content) is not bytes or not content or len(content) > MAX_DOCUMENT_BYTES:
        raise GraphDocumentError()
    try:
        document = loads(content)
        if next(_VALIDATOR.iter_errors(document), None) is not None:
            raise GraphDocumentError()
        _require(type(document["schema_version"]) is int)
        name = document["type"]
        _require(expected_type is None or _TYPES[name] is expected_type)
        value = _construct(name, document["value"])
        if expected_identity is not None:
            _require(isinstance(expected_identity, ports.GraphIdentity))
            _require(_document_identity(value) == expected_identity)
        return value
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise GraphDocumentError() from None


def encode_graph_document(value: Any) -> bytes:
    """Validate both structure and semantics before handing evidence to runtime."""
    name = type(value).__name__
    if _TYPES.get(name) is not type(value):
        raise GraphDocumentError()
    try:
        content = json.dumps(
            {"schema_version": 1, "type": name, "value": asdict(value)},
            ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
    except (ValueError, TypeError, RecursionError, UnicodeError):
        raise GraphDocumentError() from None
    decode_graph_document(content, expected_type=type(value))
    return content
