"""Pure bounded leaf/excerpt/quotation checks for a future compaction contract.

This verifies loaded bytes against runtime-supplied source facts. It does not
prove a replay boundary is removable, select history, parse summary output,
publish memory, or enable the compactor role. No artifact or workspace I/O.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
from typing import Any, NoReturn

from contracts.validation import ContractError
from devflow.context.compaction_source_ports import (
    CompactionLeafSource, PreparedCompactionSources, PreparedExcerpt, PreparedQuotation,
    SourceExcerpt, SourceQuotation,
)
from devflow.context.ports import SourceGuard, SourceVersion

from .builder import ContextError, canonical_bytes, verify_source_guard


MAX_SOURCES = 1024
MAX_EXCERPTS = 256
MAX_QUOTATIONS = 256
MAX_ORIGINAL_BYTES = 8 * 1024 * 1024
MAX_EXCERPT_BYTES = 512 * 1024
MAX_QUOTATION_BYTES = 64 * 1024
MAX_MATERIAL_BYTES = 1024 * 1024
_KINDS = frozenset({"message", "input", "tool_result", "file", "validation", "formal_result", "historical_user", "applied_input"})


class CompactionSourceError(ValueError):
    code = "COMPACTION_SOURCE_INVALID"

    def __init__(self) -> None:
        super().__init__("Compaction source material rejected")


def _reject() -> NoReturn:
    raise CompactionSourceError()


def _require(condition: bool) -> None:
    if not condition:
        _reject()


def _identifier(value: str) -> None:
    _require(type(value) is str and bool(value.strip()) and len(value) <= 256)
    value.encode("utf-8", errors="strict")


def _span(start: int, end: int, *, lower: int, upper: int) -> None:
    _require(type(start) is int and type(end) is int and lower <= start < end <= upper)


def _material_bytes(
    source_guard: SourceGuard, excerpts: tuple[PreparedExcerpt, ...],
    quotations: tuple[PreparedQuotation, ...],
) -> bytes:
    document = {"format": "devflow.compaction-sources.candidate.v1", "source_guard": asdict(source_guard),
                "excerpts": [asdict(value) for value in excerpts],
                "quotations": [asdict(value) for value in quotations]}
    content = canonical_bytes(document)
    _require(len(content) <= MAX_MATERIAL_BYTES)
    return content


def _prepare(
    *, source_guard: SourceGuard, context: Mapping[str, Any],
    current_sources: tuple[SourceVersion, ...], originals: tuple[CompactionLeafSource, ...],
    excerpts: tuple[SourceExcerpt, ...], quotations: tuple[SourceQuotation, ...],
    server_now: datetime,
) -> PreparedCompactionSources:
    _require(type(source_guard) is SourceGuard and type(source_guard.sources) is tuple)
    _require(type(current_sources) is tuple and type(originals) is tuple
             and type(excerpts) is tuple and type(quotations) is tuple)
    _require(0 < len(originals) <= MAX_SOURCES and 0 < len(excerpts) <= MAX_EXCERPTS
             and len(quotations) <= MAX_QUOTATIONS)
    _require(all(type(source) is SourceVersion for source in source_guard.sources))
    verify_source_guard(source_guard, context=context, current_sources=current_sources, server_now=server_now)
    sources = {source.source_id: source for source in source_guard.sources}
    leaves: dict[str, CompactionLeafSource] = {}
    original_bytes = 0
    for leaf in originals:
        _require(type(leaf) is CompactionLeafSource)
        _identifier(leaf.source_id)
        _require(type(leaf.kind) is str and leaf.kind in _KINDS and type(leaf.original) is bytes)
        original_bytes += len(leaf.original)
        _require(bool(leaf.original) and original_bytes <= MAX_ORIGINAL_BYTES)
        _require(leaf.source_id in sources and leaf.source_id not in leaves)
        _require(sha256(leaf.original).hexdigest() == sources[leaf.source_id].sha256)
        # Validate the complete original, not only a selected decodable prefix.
        leaf.original.decode("utf-8", errors="strict")
        leaves[leaf.source_id] = leaf
    _require(leaves.keys() == sources.keys())

    prepared: dict[str, PreparedExcerpt] = {}
    spans: dict[str, list[tuple[int, int]]] = {}
    excerpt_bytes = 0
    for excerpt in excerpts:
        _require(type(excerpt) is SourceExcerpt)
        _identifier(excerpt.excerpt_id)
        _identifier(excerpt.source_id)
        _require(excerpt.excerpt_id not in prepared and excerpt.source_id in leaves)
        leaf = leaves[excerpt.source_id]
        _span(excerpt.start_byte, excerpt.end_byte, lower=0, upper=len(leaf.original))
        excerpt_bytes += excerpt.end_byte - excerpt.start_byte
        _require(excerpt_bytes <= MAX_EXCERPT_BYTES)
        content = leaf.original[excerpt.start_byte:excerpt.end_byte]
        text = content.decode("utf-8", errors="strict")
        prepared[excerpt.excerpt_id] = PreparedExcerpt(
            excerpt.excerpt_id, sources[excerpt.source_id], leaf.kind, len(leaf.original),
            excerpt.start_byte, excerpt.end_byte, text, sha256(content).hexdigest(),
        )
        spans.setdefault(excerpt.source_id, []).append((excerpt.start_byte, excerpt.end_byte))
    _require(spans.keys() == leaves.keys())
    for ranges in spans.values():
        ordered = sorted(ranges)
        _require(all(left[1] <= right[0] for left, right in zip(ordered, ordered[1:])))

    quote_ids: set[str] = set()
    quote_spans: set[tuple[str, int, int]] = set()
    prepared_quotes = []
    quotation_bytes = 0
    for quote in quotations:
        _require(type(quote) is SourceQuotation)
        _identifier(quote.quote_id)
        _identifier(quote.excerpt_id)
        _require(quote.quote_id not in quote_ids and quote.excerpt_id in prepared)
        excerpt_value = prepared[quote.excerpt_id]
        _span(quote.start_byte, quote.end_byte, lower=excerpt_value.start_byte, upper=excerpt_value.end_byte)
        quotation_bytes += quote.end_byte - quote.start_byte
        _require(quotation_bytes <= MAX_QUOTATION_BYTES)
        quote_span = (excerpt_value.source.source_id, quote.start_byte, quote.end_byte)
        _require(quote_span not in quote_spans)
        content = leaves[excerpt_value.source.source_id].original[quote.start_byte:quote.end_byte]
        prepared_quotes.append(PreparedQuotation(quote.quote_id, quote.excerpt_id,
            quote.start_byte, quote.end_byte, content.decode("utf-8", errors="strict"), sha256(content).hexdigest()))
        quote_ids.add(quote.quote_id)
        quote_spans.add(quote_span)

    # Caller order is the authorized semantic order; never sort it by source ID.
    selected = tuple(prepared.values())
    quoted = tuple(prepared_quotes)
    content = _material_bytes(source_guard, selected, quoted)
    return PreparedCompactionSources(source_guard, selected, quoted, sha256(content).hexdigest())


def prepare_compaction_sources(
    *, source_guard: SourceGuard, context: Mapping[str, Any],
    current_sources: tuple[SourceVersion, ...], originals: tuple[CompactionLeafSource, ...],
    excerpts: tuple[SourceExcerpt, ...], quotations: tuple[SourceQuotation, ...] = (),
    server_now: datetime,
) -> PreparedCompactionSources:
    """Verify one complete selected leaf set and exact UTF-8 byte quotations.

    Runtime must supply authorized current source versions and classify each
    leaf. Summary/opaque-continuation leaves are not accepted. The returned
    process-local data is neither an adopted summary nor a published contract.
    """
    try:
        return _prepare(source_guard=source_guard, context=context, current_sources=current_sources,
            originals=originals, excerpts=excerpts, quotations=quotations, server_now=server_now)
    except (ContextError, ContractError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise CompactionSourceError() from None
