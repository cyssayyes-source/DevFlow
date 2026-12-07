"""Loaded compaction exchange facts, without business acceptance or publication."""

from dataclasses import dataclass

from .compaction_input import ParsedCompactionInput
from .compaction_response import ParsedCompactionResponse


@dataclass(frozen=True, slots=True)
class ParsedCompactionExchange:
    """Original input and output checked using the same selected material.

    This is not a PreparedSummary or ready/adopted receipt. Runtime must still
    prove authorized selection, actual dispatch, current sources and adoption.
    """

    input: ParsedCompactionInput
    response: ParsedCompactionResponse
    sha256: str
