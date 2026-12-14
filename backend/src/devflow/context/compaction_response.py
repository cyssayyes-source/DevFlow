"""Check loaded compactor output against one explicitly selected attempt protocol.

This unpublished candidate performs no model, artifact or ledger I/O. It does
not prove business adoption, current source validity or prompt containment.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from hashlib import sha256
from typing import Any

from contracts.model_attempt_v1 import encode_attempt_document
from contracts.validation import ContractError, loads
from devflow.infrastructure.models.attempt_documents import validate_attempt_output
from devflow.infrastructure.models.documents import MAX_DOCUMENT_BYTES
from devflow.infrastructure.models.documents_v2 import (
    decode_model_document, encode_model_document, validate_model_output,
)
from devflow.application.common.artifacts import ArtifactRef
from devflow.runtime.ports.compaction_facts import LoadedCompactionFact
from devflow.runtime.ports.compaction_response import CompactionAttemptProtocol, ParsedCompactionResponse
from devflow.runtime.ports.compaction_sources import PreparedCompactionSources

from .builder import canonical_bytes
from .compaction_facts import parse_factual_compaction_summary


class CompactionResponseError(ValueError):
    code = "COMPACTION_RESPONSE_INVALID"

    def __init__(self) -> None:
        super().__init__("Compaction model response rejected")


def _require(condition: bool) -> None:
    if not condition:
        raise CompactionResponseError()


def _parse(
    protocol: CompactionAttemptProtocol, request: Mapping[str, Any], result: Mapping[str, Any],
    response_bytes: bytes, material: PreparedCompactionSources, facts: tuple[LoadedCompactionFact, ...],
) -> ParsedCompactionResponse:
    _require(type(protocol) is str and protocol in ("model.v2", "model-attempt.v1"))
    _require(type(response_bytes) is bytes and 0 < len(response_bytes) <= MAX_DOCUMENT_BYTES)
    encode = encode_attempt_document if protocol == "model-attempt.v1" else encode_model_document
    # Canonical codec round trips detach the original envelopes from callers.
    request_bytes = encode("ModelAttemptRequest", dict(request))
    original = loads(request_bytes)
    result_bytes = encode("ModelAttemptResult", dict(result), request=original)
    outcome = loads(result_bytes)
    _require(original["step"]["role"] == "compactor")
    _require(outcome["status"] == "completed" and outcome["response_complete"] is True
             and outcome["finish_reason"] == "stop" and outcome["error_code"] is None)
    reference = ArtifactRef(**outcome["response_ref"])
    _require(reference.classification == "restricted_raw" and reference.size_bytes == len(response_bytes)
             and reference.sha256 == sha256(response_bytes).hexdigest())
    output = decode_model_document("ModelOutput", response_bytes)
    if protocol == "model-attempt.v1":
        validate_attempt_output(output, request=original)
    else:
        validate_model_output(output, request=original)
    _require(output["finish_reason"] == "stop" and not output["message"]["message"]["tool_calls"])
    _require(output["message"]["continuation_ref"] == outcome["continuation_ref"])
    body = output["message"]["message"]["content"].encode("utf-8", errors="strict")
    summary = parse_factual_compaction_summary(
        body=body, material=material, context=original["step"]["context"], facts=facts,
    )
    request_hash, result_hash = sha256(request_bytes).hexdigest(), sha256(result_bytes).hexdigest()
    binding = canonical_bytes({
        "format": "devflow.compaction-response.candidate.v1", "protocol": protocol,
        "request_sha256": request_hash, "result_sha256": result_hash,
        "response_ref": asdict(reference), "summary_sha256": summary.sha256,
    })
    return ParsedCompactionResponse(protocol, request_hash, result_hash, reference, summary,
                                    sha256(binding).hexdigest())


def parse_compaction_response(
    *, protocol: CompactionAttemptProtocol, request: Mapping[str, Any], result: Mapping[str, Any],
    response_bytes: bytes, material: PreparedCompactionSources, facts: tuple[LoadedCompactionFact, ...],
) -> ParsedCompactionResponse:
    """Bind a complete stop response without inferring protocol or authority.

    Caller supplies original runtime-owned envelopes and authorized raw bytes.
    Full request/result hashes retain fields absent from ModelOutput, including
    request/reservation identity and attempt number. local_finished_at is not a
    retirement proof. Context equality does not prove material was in the input;
    source selection, input/manifest binding and conditional publication remain
    runtime prerequisites. Opaque continuation metadata is compared, never
    rewritten, rendered or treated as summary source text.
    """
    try:
        return _parse(protocol, request, result, response_bytes, material, facts)
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise CompactionResponseError() from None
