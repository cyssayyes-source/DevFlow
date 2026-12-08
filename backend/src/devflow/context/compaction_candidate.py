"""Prepare one bound summary candidate from the complete original exchange."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from hashlib import sha256
from typing import Any

from contracts.validation import ContractError, loads
from devflow.runtime.ports.compaction_candidate import PreparedCompactionCandidate
from devflow.runtime.ports.compaction_facts import LoadedCompactionFact
from devflow.runtime.ports.compaction_response import CompactionAttemptProtocol
from devflow.runtime.ports.compaction_sources import PreparedCompactionSources

from .builder import canonical_bytes
from .compaction_exchange import parse_compaction_exchange
from .compaction_history import prepare_compaction_history


class CompactionCandidateError(ValueError):
    code = "COMPACTION_CANDIDATE_INVALID"

    def __init__(self) -> None:
        super().__init__("Compaction candidate rejected")


def prepare_compaction_candidate(
    *, protocol: CompactionAttemptProtocol, request: Mapping[str, Any], result: Mapping[str, Any],
    input_bytes: bytes, response_bytes: bytes, material: PreparedCompactionSources,
    facts: tuple[LoadedCompactionFact, ...],
) -> PreparedCompactionCandidate:
    """Recheck the exchange and derive history only from its original output.

    No independently supplied body, parsed object or prebuilt history can be
    substituted. All existing input, complete-output, fact/quote and whole-message
    bounds apply. The canonical manifest binds exact input/output references and
    rendered bytes; it does not prove runtime acceptance or useful compression.
    Instruction trust and current source applicability remain runtime checks.
    This function performs no I/O, publication, source selection or graph change.
    """
    try:
        exchange = parse_compaction_exchange(protocol=protocol, request=request, result=result,
            input_bytes=input_bytes, response_bytes=response_bytes, material=material, facts=facts)
        # Both immutable byte strings have passed their original-reference checks.
        context = loads(input_bytes)["context"]
        body = loads(response_bytes)["message"]["message"]["content"].encode("utf-8", errors="strict")
        history = prepare_compaction_history(body=body, material=material, context=context, facts=facts)
        if (history.context_sha256 != exchange.input.data.context_sha256
                or history.material_sha256 != exchange.input.data.material_sha256
                or history.factual_summary_sha256 != exchange.response.summary.sha256):
            raise CompactionCandidateError()
        content = canonical_bytes({
            "format": "devflow.compaction-candidate.v1",
            "protocol": exchange.input.protocol,
            "request_sha256": exchange.input.request_sha256,
            "result_sha256": exchange.response.result_sha256,
            "input_ref": asdict(exchange.input.input_ref),
            "response_ref": asdict(exchange.response.response_ref),
            "exchange_sha256": exchange.sha256,
            "history_sha256": history.sha256,
            "history_size_bytes": len(history.content),
        })
        return PreparedCompactionCandidate(exchange, history, content, sha256(content).hexdigest())
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise CompactionCandidateError() from None
