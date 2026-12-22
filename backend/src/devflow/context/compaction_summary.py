"""Pure candidate summary-body parsing; the compactor remains disabled.

Only narrative text and references are model supplied. All selected quotes and
fact references must survive exactly; facts are not loaded or interpreted here.
This is not the complete-stop/request/result validator or a publication codec.
"""

from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
from typing import Any

from jsonschema import Draft202012Validator

from contracts.validation import ContractError, loads
from devflow.context.compaction_source_ports import (
    PreparedCompactionSources, PreparedExcerpt, PreparedQuotation,
)
from devflow.context.compaction_summary_port import CompactionFactReference, ParsedCompactionSummary
from devflow.context.ports import SourceGuard, SourceVersion

from .builder import canonical_bytes
from .compaction_sources import (
    MAX_EXCERPTS, MAX_EXCERPT_BYTES, MAX_ORIGINAL_BYTES, MAX_QUOTATIONS,
    MAX_QUOTATION_BYTES, MAX_SOURCES, _material_bytes,
)
from .documents import encode_context_document


MAX_BODY_BYTES = 64 * 1024
MAX_CONTENT_BYTES = 1024 * 1024
MAX_FACTS = 256
MAX_ITEMS = 256
MAX_REFERENCES = 4096
_SECTIONS = ("goals", "constraints", "decisions", "unresolved_work", "risks", "omissions")
_KINDS = frozenset({"message", "input", "tool_result", "file", "validation", "formal_result", "historical_user", "applied_input"})
_ID_SCHEMA = {"type": "string", "minLength": 1, "maxLength": 256}
_IDS_SCHEMA = {"type": "array", "maxItems": 256, "uniqueItems": True, "items": _ID_SCHEMA}
_ITEM_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["text", "excerpt_ids"],
    "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 4096},
                   "excerpt_ids": {**_IDS_SCHEMA, "minItems": 1, "maxItems": 32}},
}
# Unpublished local shape; no released schema or role dispatcher consumes it.
_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": [*_SECTIONS, "execution_observations", "validation_observations", "quote_ids"],
    "properties": {
        **{name: {"type": "array", "maxItems": MAX_ITEMS, "items": _ITEM_SCHEMA} for name in _SECTIONS},
        "execution_observations": _IDS_SCHEMA, "validation_observations": _IDS_SCHEMA,
        "quote_ids": _IDS_SCHEMA,
    },
}
_VALIDATOR = Draft202012Validator(_SCHEMA)


def compaction_summary_schema() -> bytes:
    """Return the local parser's exact shape, not a published role contract.

    Citation coverage, original fact/quote order and aggregate limits are
    semantic checks in this module and are not established by this schema.
    """
    return canonical_bytes(_VALIDATOR.schema)


class CompactionSummaryError(ValueError):
    code = "COMPACTION_SUMMARY_INVALID"

    def __init__(self) -> None:
        super().__init__("Compaction summary body rejected")


def _require(condition: bool) -> None:
    if not condition:
        raise CompactionSummaryError()


def _identifier(value: str) -> None:
    _require(type(value) is str and bool(value.strip()) and len(value) <= 256)
    value.encode("utf-8", errors="strict")


def _digest(value: str) -> None:
    _require(type(value) is str and len(value) == 64 and all(char in "0123456789abcdef" for char in value))


def _text(value: str, limit: int) -> bytes:
    _require(type(value) is str and 0 < len(value) <= limit)
    content = value.encode("utf-8", errors="strict")
    _require(len(content) <= limit)
    return content


def _material(material: PreparedCompactionSources) -> dict[str, PreparedExcerpt]:
    _require(type(material) is PreparedCompactionSources and type(material.source_guard) is SourceGuard)
    guard = material.source_guard
    _identifier(guard.assembly_id)
    for digest in (guard.context_sha256, guard.source_validity_digest, guard.manifest_sha256, material.material_sha256):
        _digest(digest)
    _require(type(guard.sources) is tuple and 0 < len(guard.sources) <= MAX_SOURCES)
    for source in guard.sources:
        _require(type(source) is SourceVersion)
        _identifier(source.source_id)
        _identifier(source.workspace_id)
        _digest(source.sha256)
        _require(type(source.version) is int and type(source.validity_version) is int and source.status == "active")
        _require(source.expires_at is None or (type(source.expires_at) is str and len(source.expires_at) <= 256))
    encode_context_document("SourceGuard", guard)
    sources = {source.source_id: source for source in guard.sources}
    _require(type(material.excerpts) is tuple and 0 < len(material.excerpts) <= MAX_EXCERPTS)
    excerpts: dict[str, PreparedExcerpt] = {}
    sizes: dict[str, int] = {}
    kinds: dict[str, str] = {}
    spans: dict[str, list[tuple[int, int]]] = {}
    total = 0
    for excerpt in material.excerpts:
        _require(type(excerpt) is PreparedExcerpt and type(excerpt.source) is SourceVersion)
        _identifier(excerpt.excerpt_id)
        _identifier(excerpt.source.source_id)
        _require(excerpt.excerpt_id not in excerpts and excerpt.source == sources.get(excerpt.source.source_id))
        _require(type(excerpt.kind) is str and excerpt.kind in _KINDS)
        _require(type(excerpt.source_size_bytes) is int and 0 < excerpt.source_size_bytes <= MAX_ORIGINAL_BYTES)
        _require(type(excerpt.start_byte) is int and type(excerpt.end_byte) is int
                 and 0 <= excerpt.start_byte < excerpt.end_byte <= excerpt.source_size_bytes)
        raw = _text(excerpt.text, MAX_EXCERPT_BYTES)
        total += len(raw)
        _require(total <= MAX_EXCERPT_BYTES and len(raw) == excerpt.end_byte - excerpt.start_byte)
        _require(sha256(raw).hexdigest() == excerpt.sha256)
        if excerpt.start_byte == 0 and excerpt.end_byte == excerpt.source_size_bytes:
            _require(excerpt.sha256 == excerpt.source.sha256)
        source_id = excerpt.source.source_id
        _require(sizes.setdefault(source_id, excerpt.source_size_bytes) == excerpt.source_size_bytes)
        _require(kinds.setdefault(source_id, excerpt.kind) == excerpt.kind)
        spans.setdefault(source_id, []).append((excerpt.start_byte, excerpt.end_byte))
        excerpts[excerpt.excerpt_id] = excerpt
    _require(sizes.keys() == sources.keys() and sum(sizes.values()) <= MAX_ORIGINAL_BYTES)
    for ranges in spans.values():
        ordered = sorted(ranges)
        _require(all(left[1] <= right[0] for left, right in zip(ordered, ordered[1:])))

    _require(type(material.quotations) is tuple and len(material.quotations) <= MAX_QUOTATIONS)
    quote_ids: set[str] = set()
    quote_spans: set[tuple[str, int, int]] = set()
    total = 0
    for quote in material.quotations:
        _require(type(quote) is PreparedQuotation)
        _identifier(quote.quote_id)
        _identifier(quote.excerpt_id)
        _require(quote.quote_id not in quote_ids and quote.excerpt_id in excerpts)
        excerpt = excerpts[quote.excerpt_id]
        _require(type(quote.start_byte) is int and type(quote.end_byte) is int
                 and excerpt.start_byte <= quote.start_byte < quote.end_byte <= excerpt.end_byte)
        raw = _text(quote.text, MAX_QUOTATION_BYTES)
        total += len(raw)
        _require(total <= MAX_QUOTATION_BYTES and sha256(raw).hexdigest() == quote.sha256)
        _require(raw == excerpt.text.encode("utf-8")[quote.start_byte - excerpt.start_byte:quote.end_byte - excerpt.start_byte])
        span = (excerpt.source.source_id, quote.start_byte, quote.end_byte)
        _require(span not in quote_spans)
        quote_ids.add(quote.quote_id)
        quote_spans.add(span)
    _require(sha256(_material_bytes(guard, material.excerpts, material.quotations)).hexdigest() == material.material_sha256)
    return excerpts


def _references(values: tuple[str, ...], excerpts: dict[str, PreparedExcerpt]) -> None:
    _require(type(values) is tuple and 0 < len(values) <= 32)
    for value in values:
        _identifier(value)
    _require(len(set(values)) == len(values) and set(values) <= excerpts.keys())


def _parse(
    body: bytes, material: PreparedCompactionSources, facts: tuple[CompactionFactReference, ...],
) -> ParsedCompactionSummary:
    _require(type(body) is bytes and 0 < len(body) <= MAX_BODY_BYTES)
    payload: dict[str, Any] = loads(body.decode("utf-8", errors="strict"))
    _require(next(_VALIDATOR.iter_errors(payload), None) is None)
    excerpts = _material(material)
    _require(type(facts) is tuple and len(facts) <= MAX_FACTS)
    fact_ids: set[str] = set()
    covered: set[str] = set()
    references = 0
    for fact in facts:
        _require(type(fact) is CompactionFactReference)
        _identifier(fact.fact_id)
        _require(fact.fact_id not in fact_ids and type(fact.category) is str and fact.category in ("execution", "validation"))
        _digest(fact.projection_sha256)
        _references(fact.excerpt_ids, excerpts)
        references += len(fact.excerpt_ids)
        _require(references <= MAX_REFERENCES)
        covered.update(fact.excerpt_ids)
        fact_ids.add(fact.fact_id)
    for category in ("execution", "validation"):
        _require(payload[category + "_observations"] == [fact.fact_id for fact in facts if fact.category == category])
    _require(payload["quote_ids"] == [quote.quote_id for quote in material.quotations])
    covered.update(quote.excerpt_id for quote in material.quotations)
    references += len(facts) + len(material.quotations)
    items = 0
    for section in _SECTIONS:
        items += len(payload[section])
        _require(items <= MAX_ITEMS)
        seen: set[bytes] = set()
        for item in payload[section]:
            _require(bool(item["text"].strip()))
            _references(tuple(item["excerpt_ids"]), excerpts)
            references += len(item["excerpt_ids"])
            _require(references <= MAX_REFERENCES)
            covered.update(item["excerpt_ids"])
            exact = canonical_bytes(item)
            _require(exact not in seen)
            seen.add(exact)
    _require(references <= MAX_REFERENCES and covered == excerpts.keys())
    fact_hash = sha256(canonical_bytes([asdict(fact) for fact in facts])).hexdigest()
    body_hash = sha256(body).hexdigest()
    content = canonical_bytes({
        "format": "devflow.compaction-summary.candidate.v1", "body_sha256": body_hash,
        "material_sha256": material.material_sha256, "fact_references_sha256": fact_hash,
        "narrative": {section: payload[section] for section in _SECTIONS},
        "fact_references": [asdict(fact) for fact in facts],
        "quotations": [asdict(quote) for quote in material.quotations],
    })
    _require(len(content) <= MAX_CONTENT_BYTES)
    return ParsedCompactionSummary(content, sha256(content).hexdigest(), body_hash, material.material_sha256, fact_hash)


def validate_turn_narrative(narrative: Any, *, allowed: set[str], required: set[str]) -> None:
    """Recheck a short view against the same schema and limits as the model output."""
    _require(type(narrative) is dict and set(narrative) == set(_SECTIONS))
    payload: dict[str, Any] = {"execution_observations": [], "validation_observations": [], "quote_ids": []}
    cited: set[str] = set()
    count = 0
    references = 0
    for section, claims in narrative.items():
        _require(type(claims) is list)
        count += len(claims)
        _require(count <= MAX_ITEMS)
        seen: set[bytes] = set()
        payload[section] = []
        for claim in claims:
            _require(type(claim) is dict and set(claim) == {"text", "refs"})
            _require(type(claim["text"]) is str and bool(claim["text"].strip()))
            _require(type(claim["refs"]) is list and set(claim["refs"]) <= allowed)
            references += len(claim["refs"])
            _require(references <= MAX_REFERENCES)
            encoded = canonical_bytes(claim)
            _require(encoded not in seen)
            seen.add(encoded)
            payload[section].append({"text": claim["text"], "excerpt_ids": claim["refs"]})
            cited.update(claim["refs"])
    _require(required <= cited and _VALIDATOR.is_valid(payload))


def parse_compaction_summary(
    *, body: bytes, material: PreparedCompactionSources,
    facts: tuple[CompactionFactReference, ...] = (),
) -> ParsedCompactionSummary:
    """Check a body and exact reference catalog without model, storage or artifact I/O.

    material must originate from prepare_compaction_sources. Its loaded spans
    and digest are rechecked; absent original bytes and current source validity
    are not re-proven. Runtime selects all required facts/quotes. Projection
    hashes are bindings, not verification of projection bytes, outcomes or scope.
    Text remains an untrusted model claim even when every citation is valid.
    """
    try:
        return _parse(body, material, facts)
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise CompactionSummaryError() from None
