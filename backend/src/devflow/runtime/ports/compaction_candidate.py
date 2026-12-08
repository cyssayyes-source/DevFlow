"""Bound summary bytes, without a ready receipt or authority to replace history."""

from dataclasses import dataclass

from .compaction_exchange import ParsedCompactionExchange
from .compaction_history import PreparedCompactionHistory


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
