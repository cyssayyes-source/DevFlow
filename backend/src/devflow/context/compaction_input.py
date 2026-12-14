"""Deterministic compaction data and exact original-input binding, without I/O.

This unpublished candidate does not generate instructions, select history,
dispatch a compactor, prove source freshness or publish/adopt a summary.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from hashlib import sha256
from typing import Any

from contracts.model_attempt_v1 import encode_attempt_document
from contracts.validation import ContractError, loads
from devflow.infrastructure.models.documents import MAX_DOCUMENT_BYTES
from devflow.infrastructure.models.documents_v2 import (
    decode_model_document, encode_model_document, validate_model_input,
)
from devflow.application.common.artifacts import ArtifactRef
from devflow.runtime.ports.compaction_facts import LoadedCompactionFact
from devflow.runtime.ports.compaction_input import ParsedCompactionInput, PreparedCompactionData
from devflow.runtime.ports.compaction_response import CompactionAttemptProtocol
from devflow.runtime.ports.compaction_sources import PreparedCompactionSources

from .builder import canonical_bytes
from .compaction_facts import _verify_facts
from .compaction_sources import _material_bytes


# One whole user data message also fits the frozen model.v2 character bound.
MAX_DATA_BYTES = 64 * 1024
_DATA_PROVENANCE = {
    "source_model_step_id": None, "source_attempt_id": None,
    "source_input_entry_id": None, "based_input_seq": None,
    "context_revision": None, "usage_class": "process", "superseded_reason": None,
}


class CompactionInputError(ValueError):
    code = "COMPACTION_INPUT_INVALID"

    def __init__(self) -> None:
        super().__init__("Compaction input material rejected")


def _require(condition: bool) -> None:
    if not condition:
        raise CompactionInputError()


def _prepare(
    material: PreparedCompactionSources, context: Mapping[str, Any],
    facts: tuple[LoadedCompactionFact, ...],
) -> PreparedCompactionData:
    context_hash = _verify_facts(material, context, facts)
    factual = [{"reference": asdict(fact.reference), "source_id": fact.source_id,
                "kind": fact.kind, "content": fact.content.decode("utf-8", errors="strict")} for fact in facts]
    content = canonical_bytes({
        "format": "devflow.compaction-data.candidate.v1", "context_sha256": context_hash,
        "material": loads(_material_bytes(material.source_guard, material.excerpts, material.quotations)),
        "facts": factual,
    })
    _require(0 < len(content) <= MAX_DATA_BYTES)
    return PreparedCompactionData(content, sha256(content).hexdigest(), context_hash,
                                  material.material_sha256, sha256(canonical_bytes(factual)).hexdigest())


def prepare_compaction_data(
    *, material: PreparedCompactionSources, context: Mapping[str, Any],
    facts: tuple[LoadedCompactionFact, ...],
) -> PreparedCompactionData:
    """Keep every selected excerpt, quote and full factual original in one unit.

    Oversized selections are rejected whole, never clipped or split. This is
    data, not a system prompt; approved selection and scope come from runtime.
    """
    try:
        return _prepare(material, context, facts)
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise CompactionInputError() from None


def _parse(
    protocol: CompactionAttemptProtocol, request: Mapping[str, Any], input_bytes: bytes,
    material: PreparedCompactionSources, facts: tuple[LoadedCompactionFact, ...],
) -> ParsedCompactionInput:
    _require(type(protocol) is str and protocol in ("model.v2", "model-attempt.v1"))
    _require(type(input_bytes) is bytes and 0 < len(input_bytes) <= MAX_DOCUMENT_BYTES)
    encode = encode_attempt_document if protocol == "model-attempt.v1" else encode_model_document
    request_bytes = encode("ModelAttemptRequest", dict(request))
    original = loads(request_bytes)
    step = original["step"]
    _require(step["role"] == "compactor")
    reference = ArtifactRef(**step["input_ref"])
    _require(reference.classification == "restricted_raw" and reference.size_bytes == len(input_bytes)
             and reference.sha256 == sha256(input_bytes).hexdigest())
    bundle = decode_model_document("ModelInputBundle", input_bytes)
    validate_model_input(bundle, request=step)
    data = _prepare(material, step["context"], facts)
    messages = bundle["messages"]
    users = [index for index, value in enumerate(messages) if value["message"]["role"] == "user"]
    _require(len(users) == 1)
    index = users[0]
    for offset, wrapper in enumerate(messages):
        message = wrapper["message"]
        _require(message["role"] == ("user" if offset == index else "system"))
        _require(not message["tool_calls"] and message["tool_call_id"] is None
                 and message["tool_outcome"] is None and wrapper["continuation_ref"] is None)
    selected = messages[index]
    _require(selected["provenance"] == _DATA_PROVENANCE)
    _require(selected["message"]["content"].encode("utf-8", errors="strict") == data.content)
    request_hash = sha256(request_bytes).hexdigest()
    binding = canonical_bytes({
        "format": "devflow.compaction-input.candidate.v1", "protocol": protocol,
        "request_sha256": request_hash, "input_ref": asdict(reference),
        "data_sha256": data.sha256, "message_index": index,
    })
    return ParsedCompactionInput(protocol, request_hash, reference, data, index, sha256(binding).hexdigest())


def parse_compaction_input(
    *, protocol: CompactionAttemptProtocol, request: Mapping[str, Any], input_bytes: bytes,
    material: PreparedCompactionSources, facts: tuple[LoadedCompactionFact, ...],
) -> ParsedCompactionInput:
    """Bind one exact candidate data unit to the complete original input bytes.

    Explicit protocol selection preserves the real attempt number. Other input
    messages may only be system instructions, whose trust/semantics this parser
    does not establish. There is no assistant replay, fake user input identity,
    artifact access, tool exposure verification, admission or adoption proof.
    """
    try:
        return _parse(protocol, request, input_bytes, material, facts)
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise CompactionInputError() from None
