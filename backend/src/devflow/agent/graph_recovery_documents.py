"""Bounded offline recovery facts; runtime retains all retirement authority."""

from __future__ import annotations

from dataclasses import asdict
import json
from typing import Any

from jsonschema import Draft202012Validator
from contracts.validation import ContractError, SCHEMA_ROOT, loads, read_json, registry
from devflow.agent.agent_documents import decode_agent_document
from devflow.agent.graph_documents import decode_graph_document
from devflow.runtime.ports.agent import WaitEntry
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition, TaskPosition
from devflow.runtime.ports.graph_recovery import UnenteredWaitProof


MAX_DOCUMENT_BYTES = 262_144
RECOVERY_SCHEMA_URI = "https://schemas.devflow.invalid/graph-recovery/v1/recovery.schema.json"
RECOVERY_DOCUMENT_SCHEMA = read_json(SCHEMA_ROOT / "graph-recovery-v1" / "recovery.schema.json")
if RECOVERY_DOCUMENT_SCHEMA["$id"] != RECOVERY_SCHEMA_URI:
    raise RuntimeError("Unexpected graph recovery schema identity")
Draft202012Validator.check_schema(RECOVERY_DOCUMENT_SCHEMA)
_VALIDATOR = Draft202012Validator(
    RECOVERY_DOCUMENT_SCHEMA,
    registry=registry(),
)


class GraphRecoveryDocumentError(ValueError):
    code = "GRAPH_RECOVERY_DOCUMENT_INVALID"

    def __init__(self) -> None:
        super().__init__("Graph recovery document rejected")


def _require(condition: bool) -> None:
    if not condition:
        raise GraphRecoveryDocumentError()


def _nested(kind: type, value: Any) -> Any:
    content = json.dumps({"schema_version": 1, "type": kind.__name__, "value": value}, allow_nan=False).encode("utf-8")
    decoder = decode_agent_document if kind is WaitEntry else decode_graph_document
    return decoder(content, expected_type=kind)


def _semantics(value: UnenteredWaitProof) -> None:
    origin, position, awaiting = value.origin, value.position, value.awaiting_task
    _require(value.entry.outcome == "enter")
    _require(origin.identity == position.identity)
    _require(origin.checkpoint_id == position.checkpoint_id and origin.next_nodes == position.next_nodes)
    _require(origin.kind == position.kind == "boundary" and not origin.waits and not position.waits)
    _require(len(origin.tasks) >= 2 and len(origin.tasks) == len(position.tasks))
    _require(origin.tasks[:-1] == position.tasks[:-1] and position.tasks[-1] == awaiting)
    original = origin.tasks[-1]
    _require(original.node == "recheck_wait_entry" and awaiting.node == "await_human")
    _require(bool(original.checkpoint_namespace) and original.checkpoint_namespace == awaiting.checkpoint_namespace)
    _require(original.task_id != awaiting.task_id and original.checkpoint_id != awaiting.checkpoint_id)
    _require(value.parent_checkpoint_id == original.checkpoint_id)
    _require(origin.tasks[0].checkpoint_namespace == "")
    for parent, child in zip(origin.tasks, origin.tasks[1:]):
        prefix = parent.checkpoint_namespace + "|" if parent.checkpoint_namespace else ""
        _require(child.checkpoint_namespace == prefix + parent.node + ":" + parent.task_id)


def decode_graph_recovery_document(
    content: bytes, *, expected_identity: GraphIdentity | None = None,
) -> UnenteredWaitProof:
    if type(content) is not bytes or not content or len(content) > MAX_DOCUMENT_BYTES:
        raise GraphRecoveryDocumentError()
    try:
        document = loads(content)
        _require(type(document["schema_version"]) is int)
        _require(next(_VALIDATOR.iter_errors(document), None) is None)
        raw = document["value"]
        value = UnenteredWaitProof(
            raw["kind"], raw["marker"], _nested(WaitEntry, raw["entry"]),
            _nested(GraphPosition, raw["origin"]), _nested(GraphPosition, raw["position"]),
            _nested(TaskPosition, raw["awaiting_task"]), raw["parent_checkpoint_id"],
        )
        _semantics(value)
        _require(expected_identity is None or value.position.identity == expected_identity)
        return value
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise GraphRecoveryDocumentError() from None


def encode_graph_recovery_document(value: UnenteredWaitProof) -> bytes:
    _require(type(value) is UnenteredWaitProof)
    try:
        content = json.dumps(
            {"schema_version": 1, "type": "UnenteredWaitProof", "value": asdict(value)},
            ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
        decode_graph_recovery_document(content)
        return content
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise GraphRecoveryDocumentError() from None
