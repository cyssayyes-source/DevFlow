"""Eligibility and byte-bounded selection of immutable Run history."""

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from contracts.validation import ContractError, loads
from devflow.application.common.errors import RunCreationError
from devflow.application.runs.ports import RunRow
from devflow.application.runs.snapshots import encode_snapshot, snapshot_hash


ACTIVE_SELECTION = "role-budget.v1"
SHADOW_SELECTION = "role-budget-shadow.v1"
HISTORY_V2 = "automatic.v2"
_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})
_MAX_HISTORY_MESSAGES = 100
_MAX_HISTORY_CONTENT_BYTES = 1024 * 1024


class HistoryReader(Protocol):
    def message(self, session_id: str, message_id: str) -> RunRow | None: ...
    def run(self, run_id: str) -> RunRow | None: ...
    def is_trigger(self, run_id: str, message_id: str) -> bool: ...
    def artifact(self, artifact_id: str, run_id: str) -> RunRow | None: ...
    def candidates(self, session_id: str, limit: int, *, include_applied: bool = False) -> Sequence[RunRow]: ...
    def applied_inputs(self, session_id: str, ids: tuple[str, ...]) -> Mapping[str, Sequence[RunRow]]: ...


def selection_version(request: dict[str, Any], context_selection: str | None) -> str:
    requested = request.get("history_selection", "explicit-current-v1")
    if requested == "automatic.v1" and context_selection == ACTIVE_SELECTION:
        return HISTORY_V2
    return str(requested)


def applied_binding(message: RunRow, evidence: Sequence[RunRow]) -> dict[str, Any] | None:
    """Bind an original message to exactly one confirmed application on its terminal Run."""
    if len(evidence) != 1 or message["role"] != "user" or message["content"] is None:
        return None
    entry = evidence[0]
    try:
        ids = loads(entry["input_ids"])
    except (ValueError, ContractError):
        return None
    if (
        (message["source_input_entry_id"], message["run_id"], message["id"])
        != (entry["id"], entry["run_id"], entry["message_id"])
        or (message["content"], message["content_hash"], message["based_input_seq"], message["context_revision"])
        != (entry["message_text"], entry["message_hash"], entry["based_input_seq"], entry["context_revision"])
        or snapshot_hash(message["content"]) != entry["message_hash"]
        or not entry["from_seq"] <= entry["input_seq"] <= entry["to_seq"] <= entry["applied_input_seq"]
        or not entry["context_revision"] < entry["application_revision"] <= entry["run_revision"]
        or not isinstance(ids, list) or len(ids) != entry["to_seq"] - entry["from_seq"] + 1
        or not all(isinstance(item, str) for item in ids) or len(set(ids)) != len(ids)
        or ids[entry["input_seq"] - entry["from_seq"]] != entry["id"]
        or snapshot_hash(encode_snapshot(ids)) != entry["input_ids_hash"]
    ):
        return None
    return {
        "entry_id": entry["id"], "input_seq": entry["input_seq"], "kind": entry["kind"],
        "question_id": entry["question_id"], "question_revision": entry["question_revision"],
        "application_id": entry["application_id"], "context_revision": entry["application_revision"],
        "input_ids_hash": entry["input_ids_hash"], "trigger_message_id": entry["trigger_message_id"],
    }


def source_messages(
    reader: HistoryReader, session_id: str, ids: list[str], *, include_applied: bool = False,
) -> list[dict[str, Any]]:
    evidence = reader.applied_inputs(session_id, tuple(ids)) if include_applied and ids else {}
    sources = []
    triggers: dict[str, str] = {}
    for message_id in ids:
        row = reader.message(session_id, message_id)
        if row is None or row["status"] != "final" or row["usage_class"] == "superseded":
            raise RunCreationError("SOURCE_MESSAGE_NOT_ELIGIBLE")
        binding = None
        if row["source_input_entry_id"] is not None:
            binding = applied_binding(row, evidence.get(message_id, ())) if include_applied else None
            if binding is None or triggers.get(row["run_id"]) != binding["trigger_message_id"]:
                raise RunCreationError("SOURCE_INPUT_LEDGER_UNAVAILABLE")
        elif row["role"] == "assistant":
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
            triggers[row["run_id"]] = message_id
        optional = {"content", "content_ref", "content_hash", "partial_reason"}
        source = {
            key: row[key] for key in row.keys() if key != "ordinal" and (key not in optional or row[key] is not None)
        }
        if binding is not None:
            source["applied_input"] = binding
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


def _complete_turn_ids(rows: Sequence[RunRow]) -> list[str]:
    """Fit newest turns first, skipping oversized turns and truncated origins at the scan limit."""
    turns: dict[tuple[str | None, str | None], list[RunRow]] = {}
    for row in rows:
        key = (row["run_id"], None if row["run_id"] is not None else row["id"])
        turns.setdefault(key, []).append(row)
    remaining = _MAX_HISTORY_CONTENT_BYTES
    retained: set[str] = set()
    for turn in turns.values():
        oldest = turn[-1]
        if oldest["role"] != "user" or oldest["source_input_entry_id"] is not None:
            continue
        if any(row["content_bytes"] is None for row in turn):
            continue
        size = sum(row["content_bytes"] for row in turn)
        if size <= remaining:
            remaining -= size
            retained.update(row["id"] for row in turn)
    return [row["id"] for row in reversed(rows) if row["id"] in retained]


def selected_sources(
    reader: HistoryReader, session_id: str, request: dict[str, Any], *, context_selection: str | None = None,
) -> list[dict[str, Any]]:
    if request.get("history_selection") != "automatic.v1":
        return source_messages(reader, session_id, request.get("source_message_ids", []))
    include_applied = selection_version(request, context_selection) == HISTORY_V2
    rows = reader.candidates(session_id, _MAX_HISTORY_MESSAGES, include_applied=include_applied)
    if include_applied:
        return source_messages(reader, session_id, _complete_turn_ids(rows), include_applied=True)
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
