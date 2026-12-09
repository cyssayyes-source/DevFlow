"""Bounded internal successor facts; no artifact reads or business admission.

The registration hash covers A's larger immutable record and cannot be
recomputed from these values. Runtime must compare the original full binding.
"""

from dataclasses import fields
from typing import Any, cast

from contracts.validation import loads
from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.compaction_documents import compaction_request
from devflow.agent.logical_model import preparation
from devflow.context.documents import (
    MAX_DOCUMENT_BYTES, _bytes, decode_context_document,
)
from devflow.runtime.ports.agent import ModelRoleRequest, PreparedModelStep
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.compaction_boundary import COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION
from devflow.runtime.ports.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION
from devflow.runtime.ports.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.runtime.ports.compaction_link import (
    PreparedCompactionLink, SUCCESSOR_GRAPH_VERSION, SUCCESSOR_PROTOCOL, SUCCESSOR_STATE_VERSION,
)
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.compaction_successor import CompactionSuccessor
from devflow.runtime.ports.context import InputMeasurement, SourceGuard, SourceVersion
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.logical_model import PreparedLogicalModel


_VALUES = (CompactionSuccessor, PreparedCompactionLink)
_NESTED = (*_VALUES, CompactionRequest, GraphIdentity, ModelRoleRequest, PreparedModelStep,
           PreparedLogicalModel, ArtifactRef, SourceGuard, SourceVersion, InputMeasurement)
_REFS = ("candidate_ref", "history_ref", "evaluation_ref", "input_ref", "manifest_ref", "assembly_ref",
         "exposure_ref", "original_snapshot_ref")


class CompactionLinkDocumentError(ValueError):
    code = "COMPACTION_LINK_DOCUMENT_INVALID"

    def __init__(self) -> None:
        super().__init__("Compaction link document rejected")


def _require(condition: bool) -> None:
    if not condition:
        raise CompactionLinkDocumentError()


def _shape(value: Any, kind: type) -> dict[str, Any]:
    _require(type(value) is dict and set(value) == {field.name for field in fields(kind)})
    return cast(dict[str, Any], value)


def _plain(value: Any, depth: int, size: list[int]) -> Any:
    # Bound typed traversal before allocation; never call arbitrary asdict/deepcopy hooks.
    size[0] += 1
    _require(depth <= 64 and size[0] <= 100_000)
    if type(value) in _NESTED:
        return {field.name: _plain(getattr(value, field.name), depth + 1, size) for field in fields(value)}
    if type(value) is tuple:
        _require(len(value) <= 1024)
        return [_plain(child, depth + 1, size) for child in value]
    if type(value) is str:
        _require(len(value) <= MAX_DOCUMENT_BYTES)
        return value
    _require(value is None or type(value) in (bool, int))
    return value


def _hash(value: Any) -> None:
    _require(type(value) is str and len(value) == 64 and all(char in "0123456789abcdef" for char in value))


def _reference(value: Any) -> ArtifactRef:
    result = ArtifactRef(**_shape(value, ArtifactRef))
    _require(result.classification == "restricted_raw" and result.size_bytes > 0)
    return result


def _successor(value: Any) -> CompactionSuccessor:
    document = _shape(value, CompactionSuccessor)
    original = compaction_request(document["compaction"])
    request = ModelRoleRequest(**_shape(document["request"], ModelRoleRequest))
    encode_agent_document(request)
    identity = original.identity
    _require((identity.graph_version, identity.state_schema_version) in {
        (COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION),
        (SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION),
        (ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION),
        (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION),
    })
    _require((request.role, request.purpose_ref) ==
             (original.original_request.role, original.original_request.purpose_ref))
    _require(request.request_id not in {
        original.original_request.request_id, original.summary_request.request_id,
    })
    references = {name: _reference(document[name]) for name in _REFS}
    guard = decode_context_document("SourceGuard", _bytes(document["source_guard"]))
    measurement = decode_context_document("InputMeasurement", _bytes(document["measurement"]))
    _require(type(guard) is SourceGuard and type(measurement) is InputMeasurement)
    _require(guard.assembly_id == request.request_id and
             guard.manifest_sha256 == references["manifest_ref"].sha256)
    snapshot = references["original_snapshot_ref"]
    _require(any(source.source_id == snapshot.artifact_id and source.sha256 == snapshot.sha256
                 for source in guard.sources))
    # Repeated artifact identities must never describe conflicting immutable bytes.
    by_id: dict[str, ArtifactRef] = {}
    for reference in (original.context_ref, *references.values()):
        _require(reference.size_bytes > 0)
        _require(reference.artifact_id not in by_id or by_id[reference.artifact_id] == reference)
        by_id[reference.artifact_id] = reference
    for name in ("dispatch_sha256", "binding_sha256"):
        _hash(document[name])
    ready_ref = document["ready_ref"]
    _require(type(ready_ref) is str and bool(ready_ref.strip()) and len(ready_ref) <= 512)
    _require(document["receipt_ref"] == "compaction_successor_" + document["binding_sha256"])
    return CompactionSuccessor(original, request, ready_ref, **references, source_guard=guard,
        measurement=measurement, dispatch_sha256=document["dispatch_sha256"],
        binding_sha256=document["binding_sha256"], receipt_ref=document["receipt_ref"])


def _link(value: Any) -> PreparedCompactionLink:
    document = _shape(value, PreparedCompactionLink)
    successor = _successor(document["successor"])
    prepared = preparation(document["preparation"])
    _require(type(prepared) is PreparedLogicalModel)
    if not isinstance(prepared, PreparedLogicalModel):
        raise CompactionLinkDocumentError()
    identity = successor.compaction.identity
    _require((identity.graph_version, identity.state_schema_version) in {
        (SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION),
        (ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION),
        (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION),
    })
    _require(prepared.identity == identity and prepared.request == successor.request)
    _require((prepared.step.input_ref, prepared.step.input_sha256) ==
             (successor.input_ref.artifact_id, successor.input_ref.sha256))
    return PreparedCompactionLink(successor, prepared)


def decode_compaction_link_document(
    content: bytes, *, expected_type: type[CompactionSuccessor] | type[PreparedCompactionLink] | None = None,
) -> CompactionSuccessor | PreparedCompactionLink:
    """Read pending or prepared facts, without proving bytes, adoption or freshness.

    Pending state9 registrations remain readable as data. A prepared link must
    already belong to state10, state11 or state12; this decoder never changes its identity.
    Stopped proof DTOs deliberately have no serialized authority here.
    """
    try:
        _require(type(content) is bytes and 0 < len(content) <= MAX_DOCUMENT_BYTES)
        document = loads(content)
        _bytes(document)
        _require(type(document) is dict and set(document) == {"schema_version", "protocol", "type", "value"})
        _require(type(document["schema_version"]) is int and document["schema_version"] == 1)
        _require(document["protocol"] == SUCCESSOR_PROTOCOL)
        kind = document["type"]
        _require(type(kind) is str and kind in {item.__name__ for item in _VALUES})
        _require(expected_type is None or expected_type in _VALUES and expected_type.__name__ == kind)
        return _successor(document["value"]) if kind == "CompactionSuccessor" else _link(document["value"])
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, UnicodeError):
        raise CompactionLinkDocumentError() from None


def encode_compaction_link_document(value: CompactionSuccessor | PreparedCompactionLink) -> bytes:
    """Encode only complete immutable DTOs and check the same decoding rules."""
    try:
        _require(type(value) in _VALUES)
        result = _bytes({"schema_version": 1, "protocol": SUCCESSOR_PROTOCOL,
                         "type": type(value).__name__, "value": _plain(value, 0, [0])})
        decode_compaction_link_document(result, expected_type=type(value))
        return result
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, UnicodeError):
        raise CompactionLinkDocumentError() from None
