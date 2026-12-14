"""Pure selection of frozen formal history, independent of Session pagination."""

from collections.abc import Iterable
from dataclasses import asdict, replace
from typing import Any

from contracts.validation import loads
from devflow.context.builder import _source_digest, canonical_bytes
from devflow.context.compaction_history import MAX_HISTORY_BYTES
from devflow.runtime.ports.compaction_selection import CompactionSourceSelection
from devflow.runtime.ports.context import SourceGuard


class HistoryMismatch(ValueError):
    """The summary cannot replace the selected original units."""


def historical_guard(selection: CompactionSourceSelection) -> SourceGuard:
    sources = tuple(unit.source for unit in selection.units)
    return replace(selection.basis.sources, sources=sources, source_validity_digest=_source_digest(sources))


def check_history(selection: CompactionSourceSelection, content: bytes) -> None:
    """Only the whole-formal-result policy may consume this representation."""
    if not selection.units or not 0 < len(content) <= MAX_HISTORY_BYTES:
        raise HistoryMismatch()
    try:
        document = loads(content)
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
