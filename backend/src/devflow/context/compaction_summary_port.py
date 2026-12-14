"""Context-owned compaction summary value contracts."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class CompactionFactReference:
    fact_id: str
    category: Literal["execution", "validation"]
    excerpt_ids: tuple[str, ...]
    projection_sha256: str


@dataclass(frozen=True, slots=True)
class ParsedCompactionSummary:
    content: bytes
    sha256: str
    body_sha256: str
    material_sha256: str
    fact_references_sha256: str


__all__ = ["CompactionFactReference", "ParsedCompactionSummary"]
