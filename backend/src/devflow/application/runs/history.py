"""Eligibility and byte-bounded selection of immutable Run history."""

from collections.abc import Sequence
from typing import Any, Protocol

from devflow.application.common.errors import RunCreationError
from devflow.application.runs.ports import RunRow
from devflow.application.runs.snapshots import snapshot_hash


_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})
_MAX_HISTORY_MESSAGES = 100
_MAX_HISTORY_CONTENT_BYTES = 1024 * 1024


class HistoryReader(Protocol):
    def message(self, session_id: str, message_id: str) -> RunRow | None: ...
    def run(self, run_id: str) -> RunRow | None: ...
    def is_trigger(self, run_id: str, message_id: str) -> bool: ...
    def artifact(self, artifact_id: str, run_id: str) -> RunRow | None: ...
    def candidates(self, session_id: str, limit: int) -> Sequence[RunRow]: ...


def source_messages(reader: HistoryReader, session_id: str, ids: list[str]) -> list[dict[str, Any]]:
    sources = []
    for message_id in ids:
        row = reader.message(session_id, message_id)
        if row is None or row["status"] != "final" or row["usage_class"] == "superseded":
            raise RunCreationError("SOURCE_MESSAGE_NOT_ELIGIBLE")
        if row["source_input_entry_id"] is not None:
            raise RunCreationError("SOURCE_INPUT_LEDGER_UNAVAILABLE")
        if row["role"] == "assistant":
            run = reader.run(row["run_id"])
            if (
                row["usage_class"] != "run_result"
                or run is None
                or run["status"] not in _TERMINAL
                or "result_message_id" not in run.keys()
                or run["result_message_id"] != message_id
            ):
                raise RunCreationError("SOURCE_MESSAGE_NOT_ELIGIBLE")
        elif row["run_id"] is not None:
            if not reader.is_trigger(row["run_id"], message_id):
                raise RunCreationError("SOURCE_MESSAGE_NOT_ELIGIBLE")
        optional = {"content", "content_ref", "content_hash", "partial_reason"}
        source = {
            key: row[key] for key in row.keys() if key != "ordinal" and (key not in optional or row[key] is not None)
        }
        if row["content"] is not None:
            source["content_hash"] = snapshot_hash(row["content"])
        else:
            ref = reader.artifact(row["content_ref"], row["run_id"])
            if (
                ref is None
                or ref["classification"] != "redacted_projection"
                or ref["content_hash"] != row["content_hash"]
            ):
                raise RunCreationError("SOURCE_MESSAGE_NOT_ELIGIBLE")
        sources.append(source)
    return sources


def selected_sources(reader: HistoryReader, session_id: str, request: dict[str, Any]) -> list[dict[str, Any]]:
    if request.get("history_selection") != "automatic.v1":
        return source_messages(reader, session_id, request.get("source_message_ids", []))
    rows = reader.candidates(session_id, _MAX_HISTORY_MESSAGES)
    selected: list[RunRow] = []
    total_bytes = 0
    for row in rows:
        size = row["content_bytes"]
        if size is None or total_bytes + size > _MAX_HISTORY_CONTENT_BYTES:
            break
        selected.append(row)
        total_bytes += size
    selected.reverse()
    while selected and selected[0]["role"] == "assistant":
        selected.pop(0)
    return source_messages(reader, session_id, [row["id"] for row in selected])
