"""Bind historical formal-result metadata to complete loaded original text.

Runtime owns origin/status/session truth and source selection. This pure,
unpublished adapter preserves supplied facts, not execution or adoption rights.
"""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
from typing import Any

from contracts.modules_v2 import SCHEMA
from contracts.validation import ContractError, loads, validate
from devflow.context.compaction_fact_ports import LoadedCompactionFact
from devflow.context.compaction_source_ports import PreparedCompactionSources, PreparedExcerpt
from devflow.context.compaction_summary_port import CompactionFactReference
from devflow.context.historical import HistoricalRunResult

from .builder import canonical_bytes
from .compaction_summary import _material, _references
from .documents_v2 import decode_historical_result, encode_context_document


FORMAT = "devflow.compaction-formal-result.candidate.v1"
TURN_FORMAT = "devflow.compaction-formal-result.turn.v2"
VALIDATION_STATUSES = frozenset({"not_run", "passed", "failed", "inconclusive"})
MAX_METADATA_BYTES = 64 * 1024


class CompactionFormalResultError(ValueError):
    code = "COMPACTION_FORMAL_RESULT_INVALID"

    def __init__(self) -> None:
        super().__init__("Compaction formal result rejected")


def _require(condition: bool) -> None:
    if not condition:
        raise CompactionFormalResultError()


def _original(selected: tuple[PreparedExcerpt, ...]) -> bytes:
    _require(bool(selected) and all(item.kind == "formal_result" for item in selected))
    ordered = sorted(selected, key=lambda item: item.start_byte)
    size = ordered[0].source_size_bytes
    _require(ordered[0].start_byte == 0 and ordered[-1].end_byte == size)
    _require(all(left.end_byte == right.start_byte for left, right in zip(ordered, ordered[1:])))
    original = b"".join(item.text.encode("utf-8", errors="strict") for item in ordered)
    _require(len(original) == size and sha256(original).hexdigest() == ordered[0].source.sha256)
    return original


def _verify_formal_result_fact(
    fact: LoadedCompactionFact, selected: tuple[PreparedExcerpt, ...], context: Mapping[str, Any],
) -> None:
    """Called only after the common factual/material checks, without I/O."""
    original = _original(selected)
    _require(type(fact.content) is bytes and 0 < len(fact.content) <= MAX_METADATA_BYTES)
    document = loads(fact.content)
    _require(type(document) is dict)
    fields = {"format", "result", "source_size_bytes"}
    if document["format"] == TURN_FORMAT:
        fields.add("validation_status")
        _require(document["validation_status"] in VALIDATION_STATUSES)
    else:
        _require(document["format"] == FORMAT)
    _require(set(document) == fields and type(document["source_size_bytes"]) is int
             and document["source_size_bytes"] == len(original))
    metadata = document["result"]
    _require(type(metadata) is dict and "content" not in metadata)
    result = decode_historical_result(canonical_bytes({**metadata, "content": original.decode("utf-8")}))
    _require(result.source == selected[0].source and result.source.source_id == fact.source_id)
    _require(result.source_run_id != context["run_id"] and result.workspace_id == context["workspace_id"])
    _require(fact.reference.category == "execution"
             and fact.reference.excerpt_ids == tuple(item.excerpt_id for item in selected))
    _require(fact.reference.projection_sha256 == sha256(fact.content).hexdigest())
    _require(fact.reference.fact_id == "formal_result_" + fact.reference.projection_sha256)


def prepare_formal_result_fact(
    *, material: PreparedCompactionSources, context: Mapping[str, Any], result: HistoricalRunResult,
    validation_status: str | None = None,
) -> LoadedCompactionFact:
    """Retain original Run/message metadata independently of summary prose.

    The source owner must explicitly classify this original as formal_result.
    All its bytes must be selected; arbitrary partial excerpts cannot prove the
    full message binding. Existing message leaves do not acquire this meaning.
    Pass the returned fact unchanged through input/exchange/history checks and
    bind the complete fact catalog to the runtime selection/ready receipt.
    """
    try:
        _require(type(result) is HistoricalRunResult)
        excerpts = _material(material)
        scope = dict(context)
        validate(SCHEMA, scope, "RunContext")
        _require(sha256(canonical_bytes(scope)).hexdigest() == material.source_guard.context_sha256)
        _require(all(source.workspace_id == scope["workspace_id"] for source in material.source_guard.sources))
        metadata = loads(encode_context_document("HistoricalRunResult", result))
        original = metadata.pop("content").encode("utf-8", errors="strict")
        selected = tuple(item for item in excerpts.values() if item.source.source_id == result.source.source_id)
        _require(original == _original(selected))
        document = {"format": FORMAT, "result": metadata, "source_size_bytes": len(original)}
        if validation_status is not None:
            _require(validation_status in VALIDATION_STATUSES)
            document.update(format=TURN_FORMAT, validation_status=validation_status)
        content = canonical_bytes(document)
        digest = sha256(content).hexdigest()
        reference = CompactionFactReference("formal_result_" + digest, "execution",
            tuple(item.excerpt_id for item in selected), digest)
        _references(reference.excerpt_ids, excerpts)
        fact = LoadedCompactionFact(reference, result.source.source_id, "FormalResultMetadata", content)
        _verify_formal_result_fact(fact, selected, scope)
        return fact
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise CompactionFormalResultError() from None
