"""Strict shared shapes for the state12 and state13 compaction fallback codecs."""

from dataclasses import fields
from typing import Any, cast

from devflow.agent.documents.graph import decode_graph_document
from devflow.agent.ports import ModelOutcome, ModelRoleRequest, PreparedModelStep
from devflow.agent.state.compaction_boundary import StoppedCompactionResult
from devflow.agent.state.compaction_fallback import CompactionFallback, PreparedCompactionFallback
from devflow.agent.state.compaction_request import CompactionRequest
from devflow.agent.state.logical_model import PreparedLogicalModel
from devflow.agent.state.ports import GraphIdentity, GraphPosition, TaskPosition
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.models.retry_resolution import ModelRetryResolution
from devflow.context.documents import MAX_DOCUMENT_BYTES, _bytes


_NESTED = (CompactionFallback, PreparedCompactionFallback, StoppedCompactionResult, GraphIdentity, GraphPosition, TaskPosition,
           CompactionRequest, ModelRoleRequest, PreparedModelStep, PreparedLogicalModel,
           ModelOutcome, ModelRetryResolution, ArtifactRef)


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("Invalid compaction fallback shape")


def shape(value: Any, kind: type) -> dict[str, Any]:
    _require(type(value) is dict and set(value) == {field.name for field in fields(kind)})
    return cast(dict[str, Any], value)


def plain(value: Any, depth: int, count: list[int]) -> Any:
    count[0] += 1
    _require(depth <= 64 and count[0] <= 100_000)
    if type(value) in _NESTED:
        return {field.name: plain(getattr(value, field.name), depth + 1, count) for field in fields(value)}
    if type(value) is tuple:
        _require(len(value) <= 1024)
        return [plain(item, depth + 1, count) for item in value]
    if type(value) is str:
        _require(len(value) <= MAX_DOCUMENT_BYTES)
        return value
    _require(value is None or type(value) in (bool, int))
    return value


def position_for_node(value: Any, node: str) -> GraphPosition:
    result = decode_graph_document(_bytes({"schema_version": 1, "type": "GraphPosition", "value": value}),
                                   expected_type=GraphPosition)
    _require(type(result) is GraphPosition)
    position = cast(GraphPosition, result)
    _require(position.kind == "boundary" and not position.waits and position.next_nodes == (node,)
             and len(position.tasks) == 1 and position.tasks[0].node == node
             and position.tasks[0].checkpoint_namespace == "")
    return position
