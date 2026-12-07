"""Loaded historical data candidate, without selection or adoption authority."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PreparedCompactionHistory:
    """Complete bounded data bytes for a future approved historical unit.

    This is not a ContextUnit, an artifact, a ready/adopted receipt or a source
    grant. Runtime must bind the original accepted exchange, source selection
    and current applicability before measuring and conditionally publishing it.
    """

    content: bytes
    sha256: str
    context_sha256: str
    material_sha256: str
    factual_summary_sha256: str
