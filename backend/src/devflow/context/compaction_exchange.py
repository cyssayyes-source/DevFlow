"""Compose exact original compactor input/output checks with no I/O or adoption."""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
from typing import Any

from contracts.model_attempt_v1 import encode_attempt_document
from contracts.validation import ContractError, loads
from devflow.infrastructure.models.documents_v2 import encode_model_document
from devflow.runtime.ports.compaction_exchange import ParsedCompactionExchange
from devflow.runtime.ports.compaction_facts import LoadedCompactionFact
from devflow.runtime.ports.compaction_response import CompactionAttemptProtocol
from devflow.runtime.ports.compaction_sources import PreparedCompactionSources

from .builder import canonical_bytes
from .compaction_input import parse_compaction_input
from .compaction_response import parse_compaction_response


class CompactionExchangeError(ValueError):
    code = "COMPACTION_EXCHANGE_INVALID"

    def __init__(self) -> None:
        super().__init__("Compaction model exchange rejected")


def parse_compaction_exchange(
    *, protocol: CompactionAttemptProtocol, request: Mapping[str, Any], result: Mapping[str, Any],
    input_bytes: bytes, response_bytes: bytes, material: PreparedCompactionSources,
    facts: tuple[LoadedCompactionFact, ...],
) -> ParsedCompactionExchange:
    """Validate loaded originals together, never trust caller-built parsed DTOs.

    A request hash alone does not bind an output's chosen source material.
    Both parsers must consume the same material and factual originals here.
    Instruction trust, source access/freshness, actual dispatch, retirement,
    business adoption and summary publication are separate runtime decisions.
    """
    try:
        if type(protocol) is not str or protocol not in ("model.v2", "model-attempt.v1"):
            raise CompactionExchangeError()
        encode = encode_attempt_document if protocol == "model-attempt.v1" else encode_model_document
        original = loads(encode("ModelAttemptRequest", dict(request)))
        parsed_input = parse_compaction_input(protocol=protocol, request=original,
            input_bytes=input_bytes, material=material, facts=facts)
        parsed_response = parse_compaction_response(protocol=protocol, request=original, result=result,
            response_bytes=response_bytes, material=material, facts=facts)
        if (parsed_input.request_sha256 != parsed_response.request_sha256
                or parsed_input.data.material_sha256 != parsed_response.summary.summary.material_sha256
                or parsed_input.data.context_sha256 != parsed_response.summary.context_sha256
                or parsed_response.summary.facts != facts):
            raise CompactionExchangeError()
        binding = canonical_bytes({
            "format": "devflow.compaction-exchange.candidate.v1",
            "input_sha256": parsed_input.sha256, "response_sha256": parsed_response.sha256,
        })
        return ParsedCompactionExchange(parsed_input, parsed_response, sha256(binding).hexdigest())
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise CompactionExchangeError() from None
