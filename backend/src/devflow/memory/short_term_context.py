"""Pure selection of frozen formal history, independent of Session pagination."""

from collections.abc import Iterable
from dataclasses import asdict, replace
from hashlib import sha256
from typing import Any

from contracts.validation import loads
from devflow.context.builder import _source_digest, canonical_bytes
from devflow.context.compaction_history import (
    MAX_HISTORY_BYTES, TURN_FORMAT, TURN_INTERPRETATION, turn_coverage_digest,
)
from devflow.context.compaction_summary import validate_turn_narrative
from devflow.application.context.compaction import TURN_POLICY_ID, require_complete_turns
from devflow.context.compaction_selection_port import (
    CompactionSourceSelection, SelectedFormalResult, SelectedHistoricalUser,
)
from devflow.context.compaction_source_ports import LeafKind
from devflow.context.ports import SourceGuard


class HistoryMismatch(ValueError):
    """The summary cannot replace the selected original units."""


def history_kind(unit: SelectedFormalResult) -> LeafKind:
    if isinstance(unit, SelectedHistoricalUser):
        return "applied_input" if unit.input_entry_id is not None else "historical_user"
    return "formal_result"


def turn_references(selection: CompactionSourceSelection) -> dict[str, dict[str, Any]]:
    """Resolve model-visible references against the registered local selection only."""
    if selection.policy_id != TURN_POLICY_ID:
        raise HistoryMismatch()
    require_complete_turns(selection.units)
    validation = {unit.origin_run_id: unit.validation_status
                  for unit in selection.units if isinstance(unit, SelectedHistoricalUser)}
    return {
        f"r{index}": {
            "validation_status": validation[unit.origin_run_id],
            "unit_id": unit.unit_id, "kind": history_kind(unit), "source": asdict(unit.source),
            "origin_run_id": unit.origin_run_id, "origin_status": unit.origin_status,
            "input_entry_id": unit.input_entry_id if isinstance(unit, SelectedHistoricalUser) else None,
            "start_byte": 0, "end_byte": unit.size_bytes,
        }
        for index, unit in enumerate(selection.units, 1)
    }


def historical_guard(selection: CompactionSourceSelection) -> SourceGuard:
    sources = tuple(sorted((unit.source for unit in selection.units), key=lambda source: source.source_id))
    return replace(selection.basis.sources, sources=sources, source_validity_digest=_source_digest(sources))


def _check_turn_view(selection: CompactionSourceSelection, document: dict[str, Any]) -> None:
    refs = turn_references(selection)
    coverage = [(item["unit_id"], item["source"]["source_id"], item["kind"], item["end_byte"],
                 item["origin_run_id"]) for item in refs.values()]
    guard = historical_guard(selection)
    if (set(document) != {"format", "interpretation", "coverage_sha256", "sources", "unverified_model_narrative"}
            or document["format"] != TURN_FORMAT or document["interpretation"] != TURN_INTERPRETATION
            or document["coverage_sha256"] != turn_coverage_digest(guard.source_validity_digest, coverage)
            or type(document["sources"]) is not list):
        raise HistoryMismatch()
    required = set()
    for (ref, item), record in zip(refs.items(), document["sources"], strict=True):
        if type(record) is not dict or record["ref"] != ref or item["kind"] != record["kind"]:
            raise HistoryMismatch()
        if item["kind"] == "formal_result":
            expected = {"ref": ref, "kind": item["kind"], "status": item["origin_status"]}
            if item["validation_status"] is not None:
                expected["validation_status"] = item["validation_status"]
            if record != expected:
                raise HistoryMismatch()
        else:
            required.add(ref)
            if set(record) != {"ref", "kind", "quote"} or type(record["quote"]) is not str:
                raise HistoryMismatch()
            raw = record["quote"].encode("utf-8")
            if len(raw) != item["end_byte"] or sha256(raw).hexdigest() != item["source"]["sha256"]:
                raise HistoryMismatch()
    validate_turn_narrative(document["unverified_model_narrative"], allowed=set(refs), required=required)


def check_history(selection: CompactionSourceSelection, content: bytes) -> None:
    """Require a byte-bound whole-result or closed-turn view for the frozen selection policy."""
    if not selection.units or not 0 < len(content) <= MAX_HISTORY_BYTES:
        raise HistoryMismatch()
    try:
        document = loads(content)
        if selection.policy_id == TURN_POLICY_ID:
            _check_turn_view(selection, document)
            return
        if any(isinstance(unit, SelectedHistoricalUser) for unit in selection.units):
            raise HistoryMismatch()
        guard = historical_guard(selection)
        coverage = [
            {"excerpt_id": unit.unit_id, "source_id": unit.source.source_id, "kind": "formal_result",
             "source_size_bytes": unit.size_bytes, "start_byte": 0, "end_byte": unit.size_bytes,
             "sha256": unit.source.sha256}
            for unit in selection.units
        ]
        if (document["format"] != "devflow.compaction-history.candidate.v1"
                or document["context_sha256"] != guard.context_sha256
                or canonical_bytes(document["historical_source_guard"]) != canonical_bytes(asdict(guard))
                or canonical_bytes(document["excerpt_coverage"]) != canonical_bytes(coverage)):
            raise HistoryMismatch()
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        raise HistoryMismatch() from exc


def history_interval(
    selection: CompactionSourceSelection,
    groups: Iterable[tuple[dict[str, Any], list[dict[str, Any]]]],
) -> tuple[int, int]:
    """Locate exactly one contiguous span without dropping mandatory or tool units."""
    if selection.policy_id == TURN_POLICY_ID:
        try:
            require_complete_turns(selection.units)
        except ValueError as exc:
            raise HistoryMismatch() from exc
    ids = {unit.unit_id for unit in selection.units}
    if not ids or len(ids) != len(selection.units):
        raise HistoryMismatch()
    offset = count = 0
    start = -1
    for unit, group in groups:
        if unit["unit_id"] in ids:
            if count == 0:
                start = offset
            if count >= len(ids) or offset != start + count:
                raise HistoryMismatch()
            expected = selection.units[count]
            if (unit["unit_id"] != expected.unit_id or unit["mandatory"] is not False
                    or unit.get("selected", True) is not True
                    or unit["source_ids"] != [expected.source.source_id]
                    or unit["unit_sha256"] != expected.unit_sha256 or unit["ordinal"] != expected.ordinal
                    or len(group) != 1 or group[0]["message"]["role"] != "user"
                    or group[0]["message"]["tool_calls"] != [] or group[0]["continuation_ref"] is not None):
                raise HistoryMismatch()
            count += 1
        offset += len(group)
    if count != len(ids):
        raise HistoryMismatch()
    return start, start + count
