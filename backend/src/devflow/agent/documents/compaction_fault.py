"""Bounded state13 data bindings; serialized failure facts grant no fallback."""

from typing import Any

from contracts.validation import loads
from devflow.agent.documents.agent import encode_agent_document
from devflow.agent.documents.compaction import compaction_request, compaction_retry
from devflow.agent.documents._fallback_shape import plain, position_for_node, shape
from devflow.agent.logical_model import preparation
from devflow.context.documents import MAX_DOCUMENT_BYTES as MAX_DOCUMENT_BYTES, _bytes
from devflow.agent.ports import ModelOutcome
from devflow.application.common.artifacts import ArtifactRef
from devflow.agent.state.compaction_boundary import StoppedCompactionResult
from devflow.agent.state.compaction_fallback import CompactionFallback, PreparedCompactionFallback
from devflow.agent.state.compaction_fault import FAULT_GRAPH_VERSION, FAULT_PROTOCOL, FAULT_STATE_VERSION
from devflow.agent.state.logical_model import PreparedLogicalModel


_VALUES = (CompactionFallback, PreparedCompactionFallback)


class CompactionFaultDocumentError(ValueError):
    code = "COMPACTION_FAULT_DOCUMENT_INVALID"

    def __init__(self) -> None:
        super().__init__("Compaction fault document rejected")


def _require(condition: bool) -> None:
    if not condition:
        raise CompactionFaultDocumentError()


def _result(value: Any) -> StoppedCompactionResult:
    document = shape(value, StoppedCompactionResult)
    outcome = ModelOutcome(**shape(document["outcome"], ModelOutcome))
    encode_agent_document(outcome)
    _require(outcome.kind in {"accepted", "fault"} and outcome.attempt_id is not None)
    if outcome.kind == "fault":
        _require(outcome.error_code == "MODEL_RESPONSE_INVALID")
    position = position_for_node(document["position"], "compaction_ready" if outcome.kind == "accepted" else "compaction_result")
    origin = position_for_node(document["origin"], "compactor")
    request = compaction_request(document["request"])
    prepared = preparation(document["preparation"])
    retry = compaction_retry(document["retry_resolution"])
    identity = request.identity
    _require((identity.graph_version, identity.state_schema_version) == (FAULT_GRAPH_VERSION, FAULT_STATE_VERSION))
    _require(position.identity == origin.identity == identity and position.checkpoint_id != origin.checkpoint_id)
    if type(prepared) is not PreparedLogicalModel:
        raise CompactionFaultDocumentError()
    _require(prepared.identity == identity and prepared.request == request.summary_request
             and (prepared.step.input_ref, prepared.step.input_sha256)
             == (request.context_ref.artifact_id, request.context_ref.sha256)
             and request.context_ref.size_bytes > 0 and outcome.model_step_id == prepared.step.model_step_id)
    if retry is not None:
        _require(retry.identity == identity and retry.step == prepared.step and retry.disposition == "ready"
                 and retry.original_outcome.attempt_id != outcome.attempt_id)
    return StoppedCompactionResult(position, origin, request, prepared, outcome, retry)


def _fallback(value: Any) -> CompactionFallback:
    document = shape(value, CompactionFallback)
    result = _result(document["result"])
    original = ArtifactRef(**shape(document["original_input_ref"], ArtifactRef))
    _require(original.classification == "restricted_raw" and original.size_bytes > 0
             and original.artifact_id != result.request.context_ref.artifact_id)
    decision = document["decision_ref"]
    prefix = "compaction_fallback_"
    _require(type(decision) is str and decision.startswith(prefix) and len(decision) == len(prefix) + 64
             and all(char in "0123456789abcdef" for char in decision[len(prefix):]))
    return CompactionFallback(result, original, decision)


def _prepared(value: Any) -> PreparedCompactionFallback:
    document = shape(value, PreparedCompactionFallback)
    fallback = _fallback(document["fallback"])
    prepared = preparation(document["preparation"])
    summary = fallback.result.preparation
    if type(prepared) is not PreparedLogicalModel or type(summary) is not PreparedLogicalModel:
        raise CompactionFaultDocumentError()
    _require(prepared.identity == fallback.result.request.identity
             and prepared.request == fallback.result.request.original_request
             and (prepared.step.input_ref, prepared.step.input_sha256)
             == (fallback.original_input_ref.artifact_id, fallback.original_input_ref.sha256)
             and prepared.step.model_step_id != summary.step.model_step_id
             and prepared.limits_ref == summary.limits_ref and prepared.max_loops == summary.max_loops
             and prepared.ordinal > summary.ordinal)
    return PreparedCompactionFallback(fallback, prepared)


def decode_compaction_fault_document(
    content: bytes, *, expected_type: type[CompactionFallback] | type[PreparedCompactionFallback] | None = None,
) -> CompactionFallback | PreparedCompactionFallback:
    """Validate state13 accepted/fault data, not current eligibility or a receipt.

    The fault shape is restricted to A121/A122's MODEL_RESPONSE_INVALID policy.
    Only original business evidence establishes retirement and capacity. A null
    response in that evidence needs no invented reference in these graph facts.
    State12 documents remain governed by their unchanged accepted-only codec.
    """
    try:
        _require(type(content) is bytes and 0 < len(content) <= MAX_DOCUMENT_BYTES)
        document = loads(content)
        _bytes(document)
        _require(type(document) is dict and set(document) == {"schema_version", "protocol", "type", "value"})
        _require(type(document["schema_version"]) is int and document["schema_version"] == 1
                 and document["protocol"] == FAULT_PROTOCOL)
        kind = document["type"]
        _require(type(kind) is str and kind in {value.__name__ for value in _VALUES})
        _require(expected_type is None or expected_type in _VALUES and expected_type.__name__ == kind)
        return _fallback(document["value"]) if kind == "CompactionFallback" else _prepared(document["value"])
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, UnicodeError):
        raise CompactionFaultDocumentError() from None


def encode_compaction_fault_document(value: CompactionFallback | PreparedCompactionFallback) -> bytes:
    """Encode under the same exact shape, lineage and size validation."""
    try:
        _require(type(value) in _VALUES)
        content = _bytes({"schema_version": 1, "protocol": FAULT_PROTOCOL,
                          "type": type(value).__name__, "value": plain(value, 0, [0])})
        decode_compaction_fault_document(content, expected_type=type(value))
        return content
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, UnicodeError):
        raise CompactionFaultDocumentError() from None
