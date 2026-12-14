"""Context-owned historical compaction value contract."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PreparedCompactionHistory:
    """Bounded historical bytes pending runtime selection and adoption."""

    content: bytes
    sha256: str
    context_sha256: str
    material_sha256: str
    factual_summary_sha256: str


__all__ = ["PreparedCompactionHistory"]
