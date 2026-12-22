"""Rebind adopted closed-turn views to independently authorized history in the current Run."""

from dataclasses import dataclass
from datetime import datetime
import sqlite3
from typing import TYPE_CHECKING, Any

from contracts.validation import loads
from devflow.agent.ports import ModelRoleRequest
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import AdmissionDenied
from devflow.application.context.compaction import TURN_POLICY_ID
from devflow.application.runs.history import ACTIVE_SELECTION
from devflow.context.ports import ContextUnit
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import compaction, context_sources
from devflow.infrastructure.sqlite.repositories.run_history import SqliteHistoryReader
from devflow.context.compaction_selection_port import SelectedHistoricalUser
from devflow.memory.short_term_context import check_history
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec

if TYPE_CHECKING:
    from devflow.runtime.agent_sources import AgentSourceService


@dataclass(frozen=True, slots=True)
class Segment:
    successor_id: str
    source_ids: tuple[str, ...]
    size_bytes: int

    @property
    def group_id(self) -> str:
        return "summary_" + self.successor_id


def _matches(row: sqlite3.Row, config: dict[str, Any]) -> bool:
    profile = config["runtime_profile"]
    return (config.get("context_selection") == ACTIVE_SELECTION
            and loads(row["instruction"]) == FrozenModelDispatchSpec._compaction_instruction()
            and loads(row["model_binding"]) == profile["model_binding"]
            and loads(row["provider_binding"]) == profile["provider_binding"])


def find_segments(tx: SqliteUnitOfWork, run: sqlite3.Row, history: list[sqlite3.Row]) -> tuple[Segment, ...]:
    if not history or run["graph_version"] != FALLBACK_GRAPH_VERSION:
        return ()
    config = loads(run["config_snapshot"])
    indices = {item["source_message_id"]: i for i, item in enumerate(history)}
    segments = []
    used: set[str] = set()
    for row in compaction.adopted_turns(tx, run["session_id"], run["workspace_id"]):
        if not _matches(row, config):
            continue
        units = loads(row["units"])
        ids = tuple(item["message_id"] for item in units)
        if not ids or not used.isdisjoint(ids) or ids[0] not in indices:
            continue
        start = indices[ids[0]]
        current = history[start:start + len(ids)]
        if len(current) != len(ids) or any(
                (item["source_message_id"], item["source_version"], item["origin_run_id"], item["source_input_entry_id"])
                != (unit["message_id"], unit["message_version"], unit["origin_run_id"], unit.get("input_entry_id"))
                or item["origin_status"] != unit["origin_status"]
                or "validation_status" in unit and unit["validation_status"] != item["validation_status"]
                for item, unit in zip(current, units, strict=True)):
            continue
        heads = context_sources.source_heads(tx, row["run_id"], ids)
        if any(sid not in heads or heads[sid]["status"] != "active" or
               heads[sid]["validity_version"] != unit["source"]["validity_version"]
               or unit["source"]["expires_at"] is not None for sid, unit in zip(ids, units, strict=True)):
            continue
        segments.append(Segment(row["id"], ids, row["size_bytes"]))
        used.update(ids)
    return tuple(segments)


def segment_unit(service: "AgentSourceService", tx: SqliteUnitOfWork, run: sqlite3.Row, segment: Segment,
                 *, unit_id: str, ordinal: int, now: datetime) -> ContextUnit:
    # Import lazily because adoption verification itself depends on the Agent runtime.
    from devflow.runtime.compaction_adoption_records import load_adoption_record
    from devflow.runtime.compaction_context import _message
    from devflow.runtime.compaction_successor_records import require_successor_record

    rows = compaction.adopted_turns(tx, run["session_id"], run["workspace_id"], segment.successor_id)
    if (len(rows) != 1 or run["graph_version"] != FALLBACK_GRAPH_VERSION
            or not _matches(rows[0], loads(run["config_snapshot"]))):
        raise AdmissionDenied("COMPACTION_REUSE_SCOPE_CHANGED")
    row = rows[0]
    identity = GraphIdentity(**loads(row["identity"]))
    request = ModelRoleRequest(**loads(row["request"]))
    if (identity.run_id != row["run_id"] or request.request_id != segment.successor_id
            or load_adoption_record(tx, identity, request) is None):
        raise AdmissionDenied("COMPACTION_REUSE_UNAVAILABLE")
    record = require_successor_record(tx, identity, request)
    selection = record.original.selection
    if (selection.policy_id != TURN_POLICY_ID or selection.session_id != run["session_id"]
            or selection.workspace_id != run["workspace_id"]
            or tuple(unit.message_id for unit in selection.units) != segment.source_ids
            or record.successor.history_ref.size_bytes != segment.size_bytes):
        raise AdmissionDenied("COMPACTION_REUSE_SCOPE_CHANGED")
    current = service._current_many(tx, run, segment.source_ids, now)
    heads = context_sources.source_heads(tx, identity.run_id, segment.source_ids)
    reader = SqliteHistoryReader(tx)
    for original, source in zip(selection.units, current, strict=True):
        if isinstance(original, SelectedHistoricalUser):
            origin = reader.run(original.origin_run_id)
            if (origin is None or origin["status"] != original.origin_status
                    or origin["validation_status"] != original.validation_status):
                raise AdmissionDenied("COMPACTION_REUSE_SOURCE_CHANGED")
        head = heads.get(source.source_id)
        if (original.source != source or source.expires_at is not None or head is None
                or head["status"] != "active" or head["validity_version"] != original.source.validity_version):
            raise AdmissionDenied("COMPACTION_REUSE_SOURCE_CHANGED")
    history = service.artifacts.read_internal(record.successor.history_ref, run_id=identity.run_id)
    check_history(selection, history)
    return ContextUnit(unit_id, ordinal, (_message("user", history),), segment.source_ids, False, 0)
