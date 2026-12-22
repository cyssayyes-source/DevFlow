"""Internal candidate values for loaded compaction sources, without publication.

Runtime supplies source kind and authorized originals from their owning ledgers.
These values are not checkpoint state, public wire documents or access grants.
"""

from dataclasses import dataclass
from typing import Literal

from devflow.context.ports import SourceGuard, SourceVersion


LeafKind = Literal["message", "input", "tool_result", "file", "validation", "formal_result", "historical_user", "applied_input"]


@dataclass(frozen=True, slots=True)
class CompactionLeafSource:
    source_id: str
    kind: LeafKind
    original: bytes


@dataclass(frozen=True, slots=True)
class SourceExcerpt:
    excerpt_id: str
    source_id: str
    start_byte: int
    end_byte: int


@dataclass(frozen=True, slots=True)
class SourceQuotation:
    quote_id: str
    excerpt_id: str
    start_byte: int
    end_byte: int


@dataclass(frozen=True, slots=True)
class PreparedExcerpt:
    excerpt_id: str
    source: SourceVersion
    kind: LeafKind
    source_size_bytes: int
    start_byte: int
    end_byte: int
    text: str
    sha256: str


@dataclass(frozen=True, slots=True)
class PreparedQuotation:
    quote_id: str
    excerpt_id: str
    start_byte: int
    end_byte: int
    text: str
    sha256: str


@dataclass(frozen=True, slots=True)
class PreparedCompactionSources:
    source_guard: SourceGuard
    excerpts: tuple[PreparedExcerpt, ...]
    quotations: tuple[PreparedQuotation, ...]
    material_sha256: str
