"""Process-local summary parsing values, without adoption or execution authority."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class CompactionFactReference:
    """A runtime-selected original projection, not a model-generated status.

    Runtime must verify the projection bytes, applicability and complete set of
    required facts. This reference neither reads nor validates those records.
    """

    fact_id: str
    category: Literal["execution", "validation"]
    excerpt_ids: tuple[str, ...]
    projection_sha256: str


@dataclass(frozen=True, slots=True)
class ParsedCompactionSummary:
    """Structurally checked narrative/references, not a ready summary.

    content binds the original body hash, material hash and exact fact-reference
    catalog. Model outcome/adoption, semantic fidelity and publication are not
    established here. content must not be used directly as a context unit.
    """

    content: bytes
    sha256: str
    body_sha256: str
    material_sha256: str
    fact_references_sha256: str
