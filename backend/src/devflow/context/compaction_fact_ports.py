"""Loaded factual summary candidates; no source, publication or action authority."""

from dataclasses import dataclass
from typing import Literal

from devflow.context.compaction_summary_port import CompactionFactReference, ParsedCompactionSummary


FactDocumentKind = Literal["ToolSummary", "ChangeSummary", "ValidationRecord", "CurrentValidation", "FormalResultMetadata"]


@dataclass(frozen=True, slots=True)
class LoadedCompactionFact:
    """One complete factual document supplied by its trusted source owner.

    For v2 API DTOs content is the source's full UTF-8 body. The explicit
    FormalResultMetadata candidate instead binds the original terminal Run and
    message metadata to a complete formal_result leaf, without duplicating its
    narrative. It cannot be substituted for an execution/validation API DTO.
    Runtime owns source membership, current applicability and required selection.
    """

    reference: CompactionFactReference
    source_id: str
    kind: FactDocumentKind
    content: bytes


@dataclass(frozen=True, slots=True)
class ParsedFactualCompactionSummary:
    """Narrative plus exact loaded facts, still not a ready or adopted summary.

    sha256 binds the parsed summary, original context and ordered factual catalog.
    Fact documents preserve historical observations, never fresh execution rights.
    """

    summary: ParsedCompactionSummary
    context_sha256: str
    facts: tuple[LoadedCompactionFact, ...]
    sha256: str
