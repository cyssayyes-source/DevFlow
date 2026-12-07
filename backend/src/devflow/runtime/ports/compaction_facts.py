"""Loaded factual summary candidates; no source, publication or action authority."""

from dataclasses import dataclass
from typing import Literal

from .compaction_summary import CompactionFactReference, ParsedCompactionSummary


FactDocumentKind = Literal["ToolSummary", "ChangeSummary", "ValidationRecord", "CurrentValidation"]


@dataclass(frozen=True, slots=True)
class LoadedCompactionFact:
    """One complete original v2 API DTO supplied by its trusted source owner.

    content is the source's full UTF-8 body, not an arbitrary derived projection.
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
