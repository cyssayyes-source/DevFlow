"""Preserve a rejected candidate only after the original exchange is rechecked."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from devflow.context.compaction_candidate import CompactionCandidateError, prepare_compaction_candidate
from devflow.runtime.compaction_model import StoppedCompactionExchange
from devflow.runtime.compaction_ready import _Prepared
from devflow.runtime.ports.compaction_boundary import StoppedCompactionResult
from devflow.runtime.ports.compaction_selection import PreparedCompactionSelection


@dataclass(frozen=True, slots=True)
class RejectedCompactionCandidate:
    request: dict[str, Any]
    result: dict[str, Any]
    input_bytes: bytes
    response_bytes: bytes
    material: PreparedCompactionSelection
    error_code: str


def inspect_candidate_or_rejection(
    inspector: StoppedCompactionExchange,
    proof: StoppedCompactionResult,
) -> _Prepared | RejectedCompactionCandidate:
    """Run the original inspector's complete pre/post checks around parsing.

    Only the candidate parser's explicit rejection is captured. Source,
    contract, retirement, storage and owner errors retain their original result.
    """

    def prepare(
        request: dict[str, Any],
        result: dict[str, Any],
        content: bytes,
        response: bytes,
        material: PreparedCompactionSelection,
    ) -> _Prepared | RejectedCompactionCandidate:
        try:
            candidate = prepare_compaction_candidate(
                protocol="model-attempt.v1",
                request=request,
                result=result,
                input_bytes=content,
                response_bytes=response,
                material=material.material,
                facts=material.facts,
            )
        except CompactionCandidateError:
            return RejectedCompactionCandidate(
                request, result, content, response, material, "COMPACTION_CANDIDATE_INVALID"
            )
        return _Prepared(candidate, material, request, result)

    return inspector._inspect_with(proof, prepare)
