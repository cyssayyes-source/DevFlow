"""Compaction candidates that carry facts, without granting authority."""

from dataclasses import dataclass
from typing import Literal

from devflow.application.common.artifacts import ArtifactRef
from devflow.context.compaction_fact_ports import ParsedFactualCompactionSummary
from devflow.context.compaction_history_port import PreparedCompactionHistory


CompactionAttemptProtocol = Literal["model.v2", "model-attempt.v1"]


@dataclass(frozen=True, slots=True)
class PreparedCompactionData:
    """One bounded data message, never a trusted instruction or adopted memory."""

    content: bytes
    sha256: str
    context_sha256: str
    material_sha256: str
    facts_sha256: str


@dataclass(frozen=True, slots=True)
class ParsedCompactionInput:
    """Exact loaded data containment in an original request's input artifact.

    Runtime still owns selection, instructions, original artifact access and
    actual dispatch. A parsed input is not a prepared model or summary receipt.
    """

    protocol: CompactionAttemptProtocol
    request_sha256: str
    input_ref: ArtifactRef
    data: PreparedCompactionData
    message_index: int
    sha256: str


@dataclass(frozen=True, slots=True)
class ParsedCompactionResponse:
    """Pure candidate retaining complete envelope digests and original raw ref.

    Runtime must supply the original request/result, prove accepted retirement,
    and bind the selected material to the actual input. This value grants none
    of those facts and cannot be consumed as a ready/adopted summary.
    """

    protocol: CompactionAttemptProtocol
    request_sha256: str
    result_sha256: str
    response_ref: ArtifactRef
    summary: ParsedFactualCompactionSummary
    sha256: str


@dataclass(frozen=True, slots=True)
class ParsedCompactionExchange:
    """Original input and output checked using the same selected material.

    This is not a PreparedSummary or ready/adopted receipt. Runtime must still
    prove authorized selection, actual dispatch, current sources and adoption.
    """

    input: ParsedCompactionInput
    response: ParsedCompactionResponse
    sha256: str


@dataclass(frozen=True, slots=True)
class PreparedCompactionCandidate:
    """Loaded exchange and rendered history bound by canonical manifest bytes.

    content is the binding manifest; history.content is the historical data.
    Neither is a registered artifact, selected source or ready/adopted receipt.
    Runtime must establish actual acceptance, current applicability, replacement
    measurement and its original checkpoint link before any successor send.
    """

    exchange: ParsedCompactionExchange
    history: PreparedCompactionHistory
    content: bytes
    sha256: str
