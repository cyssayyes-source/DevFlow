"""Bounded state12 fallback facts; no ledger reads, live proof or admission."""

from dataclasses import fields
from typing import Any, cast

from contracts.validation import loads
from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.compaction_documents import compaction_request, compaction_retry
from devflow.agent.graph_documents import decode_graph_document
from devflow.agent.logical_model import preparation
from devflow.context.documents import MAX_DOCUMENT_BYTES, _bytes
from devflow.runtime.ports.agent import ModelOutcome, ModelRoleRequest, PreparedModelStep
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.compaction_boundary import StoppedCompactionResult
from devflow.runtime.ports.compaction_fallback import (
    FALLBACK_GRAPH_VERSION, FALLBACK_PROTOCOL, FALLBACK_STATE_VERSION,
    CompactionFallback, PreparedCompactionFallback,
)
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition, TaskPosition
from devflow.runtime.ports.logical_model import PreparedLogicalModel
from devflow.runtime.ports.model_retry_resolution import ModelRetryResolution


_VALUES = (CompactionFallback, PreparedCompactionFallback)
_NESTED = (*_VALUES, StoppedCompactionResult, GraphIdentity, GraphPosition, TaskPosition,
           CompactionRequest, ModelRoleRequest, PreparedModelStep, PreparedLogicalModel,
           ModelOutcome, ModelRetryResolution, ArtifactRef)


class CompactionFallbackDocumentError(ValueError):
    code = "COMPACTION_FALLBACK_DOCUMENT_INVALID"

    def __init__(self) -> None:
        super().__init__("Compaction fallback document rejected")


def _require(condition: bool) -> None:
    if not condition:
        raise CompactionFallbackDocumentError()


def _shape(value: Any, kind: type) -> dict[str, Any]:
    _require(type(value) is dict and set(value) == {field.name for field in fields(kind)})
    return cast(dict[str, Any], value)


def _plain(value: Any, depth: int, count: list[int]) -> Any:
    count[0] += 1
    _require(depth <= 64 and count[0] <= 100_000)
    if type(value) in _NESTED:
        return {field.name: _plain(getattr(value, field.name), depth + 1, count) for field in fields(value)}
    if type(value) is tuple:
        _require(len(value) <= 1024)
        return [_plain(item, depth + 1, count) for item in value]
    if type(value) is str:
        _require(len(value) <= MAX_DOCUMENT_BYTES)
        return value
    _require(value is None or type(value) in (bool, int))
    return value


def _position(value: Any, node: str) -> GraphPosition:
    result = decode_graph_document(_bytes({"schema_version": 1, "type": "GraphPosition", "value": value}),
                                   expected_type=GraphPosition)
    _require(type(result) is GraphPosition)
    position = cast(GraphPosition, result)
    _require(position.kind == "boundary" and not position.waits and position.next_nodes == (node,)
             and len(position.tasks) == 1 and position.tasks[0].node == node
             and position.tasks[0].checkpoint_namespace == "")
    return position


def _result(value: Any) -> StoppedCompactionResult:
    document = _shape(value, StoppedCompactionResult)
    position = _position(document["position"], "compaction_ready")
    origin = _position(document["origin"], "compactor")
    request = compaction_request(document["request"])
    prepared = preparation(document["preparation"])
    outcome = ModelOutcome(**_shape(document["outcome"], ModelOutcome))
    encode_agent_document(outcome)
    retry = compaction_retry(document["retry_resolution"])
    identity = request.identity
    _require((identity.graph_version, identity.state_schema_version) == (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION))
    _require(position.identity == origin.identity == identity and position.checkpoint_id != origin.checkpoint_id)
    if type(prepared) is not PreparedLogicalModel:
        raise CompactionFallbackDocumentError()
    _require(prepared.identity == identity and prepared.request == request.summary_request
             and (prepared.step.input_ref, prepared.step.input_sha256)
             == (request.context_ref.artifact_id, request.context_ref.sha256)
             and request.context_ref.size_bytes > 0)
    _require(outcome.kind == "accepted" and outcome.model_step_id == prepared.step.model_step_id)
    if retry is not None:
        _require(retry.identity == identity and retry.step == prepared.step and retry.disposition == "ready"
                 and retry.original_outcome.attempt_id != outcome.attempt_id)
    return StoppedCompactionResult(position, origin, request, prepared, outcome, retry)


def _fallback(value: Any) -> CompactionFallback:
    document = _shape(value, CompactionFallback)
    result = _result(document["result"])
    original = ArtifactRef(**_shape(document["original_input_ref"], ArtifactRef))
    _require(original.classification == "restricted_raw" and original.size_bytes > 0
             and original.artifact_id != result.request.context_ref.artifact_id)
    decision = document["decision_ref"]
    prefix = "compaction_fallback_"
    _require(type(decision) is str and decision.startswith(prefix) and len(decision) == len(prefix) + 64
             and all(char in "0123456789abcdef" for char in decision[len(prefix):]))
    return CompactionFallback(result, original, decision)


def _prepared(value: Any) -> PreparedCompactionFallback:
    document = _shape(value, PreparedCompactionFallback)
    fallback = _fallback(document["fallback"])
    prepared = preparation(document["preparation"])
    summary = fallback.result.preparation
    if type(prepared) is not PreparedLogicalModel or type(summary) is not PreparedLogicalModel:
        raise CompactionFallbackDocumentError()
    _require(prepared.identity == fallback.result.request.identity
             and prepared.request == fallback.result.request.original_request
             and (prepared.step.input_ref, prepared.step.input_sha256)
             == (fallback.original_input_ref.artifact_id, fallback.original_input_ref.sha256)
             and prepared.step.model_step_id != summary.step.model_step_id
             and prepared.limits_ref == summary.limits_ref and prepared.max_loops == summary.max_loops
             and prepared.ordinal > summary.ordinal)
    return PreparedCompactionFallback(fallback, prepared)


def decode_compaction_fallback_document(
    content: bytes, *, expected_type: type[CompactionFallback] | type[PreparedCompactionFallback] | None = None,
) -> CompactionFallback | PreparedCompactionFallback:
    """Check complete data consistency only; serialized positions are not live proof.

    Only state12 accepted-summary fallbacks are represented. Old identities,
    unavailable outcomes and typed limits are not upgraded. Runtime must prove
    the eligible evaluation, original decision and current sources separately.
    """
    try:
        _require(type(content) is bytes and 0 < len(content) <= MAX_DOCUMENT_BYTES)
        document = loads(content)
        _bytes(document)
        _require(type(document) is dict and set(document) == {"schema_version", "protocol", "type", "value"})
        _require(type(document["schema_version"]) is int and document["schema_version"] == 1
                 and document["protocol"] == FALLBACK_PROTOCOL)
        kind = document["type"]
        _require(type(kind) is str and kind in {value.__name__ for value in _VALUES})
        _require(expected_type is None or expected_type in _VALUES and expected_type.__name__ == kind)
        return _fallback(document["value"]) if kind == "CompactionFallback" else _prepared(document["value"])
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, UnicodeError):
        raise CompactionFallbackDocumentError() from None


def encode_compaction_fallback_document(value: CompactionFallback | PreparedCompactionFallback) -> bytes:
    """Encode bounded immutable facts under the same strict decode rules."""
    try:
        _require(type(value) in _VALUES)
        content = _bytes({"schema_version": 1, "protocol": FALLBACK_PROTOCOL,
                          "type": type(value).__name__, "value": _plain(value, 0, [0])})
        decode_compaction_fallback_document(content, expected_type=type(value))
        return content
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, UnicodeError):
        raise CompactionFallbackDocumentError() from None
