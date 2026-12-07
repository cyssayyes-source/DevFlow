"""Validate original factual DTO bytes without deriving outcomes from narrative.

This unpublished pure candidate composes the B106/B107 checks. It reads no
storage and does not select history, validate model adoption or enable B6.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from hashlib import sha256
from typing import Any

from contracts.api import validate_http_response
from contracts.modules_v2 import SCHEMA
from contracts.validation import ContractError, loads, validate
from devflow.runtime.ports.compaction_facts import LoadedCompactionFact, ParsedFactualCompactionSummary
from devflow.runtime.ports.compaction_sources import PreparedCompactionSources
from devflow.runtime.ports.compaction_summary import CompactionFactReference

from .builder import canonical_bytes
from .compaction_formal import _verify_formal_result_fact
from .compaction_summary import MAX_FACTS, _identifier, _material, _references, parse_compaction_summary


MAX_FACT_BYTES = 64 * 1024
MAX_TOTAL_FACT_BYTES = 512 * 1024
_KINDS = {
    "ToolSummary": ("execution", "tool_result"),
    "ChangeSummary": ("execution", "tool_result"),
    "ValidationRecord": ("validation", "validation"),
    "CurrentValidation": ("validation", "validation"),
    "FormalResultMetadata": ("execution", "formal_result"),
}


class CompactionFactError(ValueError):
    code = "COMPACTION_FACT_INVALID"

    def __init__(self) -> None:
        super().__init__("Compaction factual material rejected")


def _require(condition: bool) -> None:
    if not condition:
        raise CompactionFactError()


def _verify_facts(
    material: PreparedCompactionSources, context: Mapping[str, Any],
    facts: tuple[LoadedCompactionFact, ...],
) -> str:
    excerpts = _material(material)
    scope = dict(context)
    validate(SCHEMA, scope, "RunContext")
    context_hash = sha256(canonical_bytes(scope)).hexdigest()
    _require(context_hash == material.source_guard.context_sha256)
    _require(all(source.workspace_id == scope["workspace_id"] for source in material.source_guard.sources))
    _require(type(facts) is tuple and len(facts) <= MAX_FACTS)
    required = {excerpt.source.source_id for excerpt in excerpts.values()
                if excerpt.kind in ("tool_result", "validation", "formal_result")}
    supplied: set[str] = set()
    fact_ids: set[str] = set()
    total = 0
    for fact in facts:
        _require(type(fact) is LoadedCompactionFact and type(fact.reference) is CompactionFactReference)
        _identifier(fact.reference.fact_id)
        _require(fact.reference.fact_id not in fact_ids)
        _references(fact.reference.excerpt_ids, excerpts)
        fact_ids.add(fact.reference.fact_id)
        _require(type(fact.source_id) is str and fact.source_id in required and fact.source_id not in supplied)
        _require(type(fact.kind) is str and fact.kind in _KINDS)
        category, source_kind = _KINDS[fact.kind]
        _require(fact.reference.category == category)
        _require(type(fact.content) is bytes and 0 < len(fact.content) <= MAX_FACT_BYTES)
        total += len(fact.content)
        _require(total <= MAX_TOTAL_FACT_BYTES)
        original_hash = sha256(fact.content).hexdigest()
        _require(fact.reference.projection_sha256 == original_hash)
        selected = tuple(excerpt for excerpt in excerpts.values() if excerpt.source.source_id == fact.source_id)
        _require(fact.reference.excerpt_ids == tuple(excerpt.excerpt_id for excerpt in selected))
        if fact.kind == "FormalResultMetadata":
            _verify_formal_result_fact(fact, selected, scope)
            supplied.add(fact.source_id)
            continue
        for excerpt in selected:
            _require(excerpt.kind == source_kind and excerpt.source.sha256 == original_hash
                     and excerpt.source_size_bytes == len(fact.content))
            _require(excerpt.text.encode("utf-8") == fact.content[excerpt.start_byte:excerpt.end_byte])
        document = loads(fact.content.decode("utf-8", errors="strict"))
        validate("api.schema.json", document, fact.kind, version=2)
        if fact.kind in ("ValidationRecord", "CurrentValidation"):
            _require(document["run_id"] == scope["run_id"])
        if fact.kind == "CurrentValidation":
            validate_http_response("getCurrentValidation", 200, document, version=2)
            # A last page is not evidence that earlier pages were selected.
            _require(document["next_cursor"] is None)
        supplied.add(fact.source_id)
    _require(supplied == required)
    return context_hash


def _parse(
    body: bytes, material: PreparedCompactionSources, context: Mapping[str, Any],
    facts: tuple[LoadedCompactionFact, ...],
) -> ParsedFactualCompactionSummary:
    context_hash = _verify_facts(material, context, facts)
    summary = parse_compaction_summary(body=body, material=material,
                                       facts=tuple(fact.reference for fact in facts))
    binding = canonical_bytes({
        "format": "devflow.compaction-facts.candidate.v1", "summary_sha256": summary.sha256,
        "context_sha256": context_hash, "facts": [
            {"reference": asdict(fact.reference), "source_id": fact.source_id, "kind": fact.kind,
             "size_bytes": len(fact.content)} for fact in facts
        ],
    })
    return ParsedFactualCompactionSummary(summary, context_hash, facts, sha256(binding).hexdigest())


def parse_factual_compaction_summary(
    *, body: bytes, material: PreparedCompactionSources, context: Mapping[str, Any],
    facts: tuple[LoadedCompactionFact, ...],
) -> ParsedFactualCompactionSummary:
    """Keep every selected factual source as a complete, schema-checked original.

    Runtime must supply current authorized material and complete required facts.
    Tool/change DTOs do not contain Run IDs; their ownership is a runtime fact.
    Validation scope/environment, as_of and observed/current statuses are kept
    unchanged, not recalculated or promoted into current machine acceptance.
    Unknown DTO shapes fail closed; no generic JSON or partial-record fallback.
    """
    try:
        return _parse(body, material, context, facts)
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise CompactionFactError() from None
