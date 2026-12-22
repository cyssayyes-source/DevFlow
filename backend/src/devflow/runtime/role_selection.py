"""Bind bounded ranking hints to a frozen run. Catalog entries grant no authority."""

from dataclasses import dataclass, replace
import json
import sqlite3
from typing import Any

from contracts.validation import loads
from devflow.application.common.errors import AdmissionDenied
from devflow.application.context.role_selection import Candidate, Decision, select_groups
from devflow.application.runs.history import ACTIVE_SELECTION, SHADOW_SELECTION
from devflow.context.ports import CapacityPolicy, ContextUnit
from devflow.runtime.sources import AcquiredSource
from devflow.runtime.compaction_reuse import Segment


_QUOTED_LIMIT = 65536 - 2048


@dataclass(frozen=True, slots=True)
class RoleSelection:
    policy: str
    groups: tuple[Candidate, ...]
    decisions: dict[str, Decision]
    versions: dict[str, int]
    segments: tuple[Segment, ...] = ()

    def admitted(self, kind: str) -> tuple[Candidate, ...]:
        return tuple(group for group in self.groups if group.kind == kind and
                     (self.policy == SHADOW_SELECTION or self.decisions[group.group_id].selected))

    def check_projections(
        self, prior: tuple[AcquiredSource, ...],
    ) -> tuple["RoleSelection", tuple[AcquiredSource, ...]]:
        """Artifact sizes omit JSON escaping. Discard an oversized quoted turn as a whole."""
        if self.policy != ACTIVE_SELECTION:
            return self, prior
        oversized = {source.source.source_id for source in prior
                     if len(source.content) * 6 > _QUOTED_LIMIT
                     and len(json.dumps(source.content.decode("utf-8"), ensure_ascii=False)) > _QUOTED_LIMIT}
        if not oversized:
            return self, prior
        decisions = self.decisions.copy()
        excluded: set[str] = set()
        for group in self.admitted("history"):
            if not oversized.isdisjoint(group.source_ids):
                decisions[group.group_id] = replace(decisions[group.group_id], selected=False, reason="byte_limit")
                excluded.update(group.source_ids)
        return replace(self, decisions=decisions), tuple(s for s in prior if s.source.source_id not in excluded)

    def rank(self, units: list[ContextUnit]) -> tuple[ContextUnit, ...]:
        if self.policy == SHADOW_SELECTION:
            return tuple(units)
        by_source = {sid: group for group in self.groups for sid in group.source_ids}
        ranked = []
        for unit in units:
            group = by_source.get(unit.source_ids[0])
            if group is None or unit.mandatory:
                ranked.append(unit)
            else:
                ranked.append(replace(unit, priority=self.decisions[group.group_id].priority,
                                      trim_group=group.group_id))
        return tuple(ranked)

    def manifest(self) -> tuple[str, list[dict[str, Any]]]:
        records = []
        reused = {item.group_id for item in self.segments}
        for group in self.groups:
            decision = self.decisions[group.group_id]
            records.append({
                "group_id": group.group_id, "kind": "summary" if group.group_id in reused else group.kind,
                "ordinal": group.ordinal,
                "source_ids": list(group.source_ids), "source_versions": [self.versions[s] for s in group.source_ids],
                "size_bytes": group.size_bytes, "message_count": group.message_count, "mandatory": group.mandatory,
                "priority": decision.priority, "preselected": decision.selected, "reason": decision.reason,
            })
        return self.policy, records


def _turns(rows: list[sqlite3.Row]) -> tuple[Candidate, ...]:
    turns: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        if row["role"] not in {"user", "assistant"} or row["content_bytes"] is None:
            raise AdmissionDenied("CONTEXT_HISTORY_SELECTION_CHANGED")
        key = ("run_" + row["origin_run_id"] if row["origin_run_id"] else "message_" + row["source_message_id"])
        turns.setdefault(key, []).append(row)
    return tuple(Candidate(
        group_id=key, kind="history", ordinal=items[-1]["ordinal"],
        source_ids=tuple(item["source_message_id"] for item in items),
        size_bytes=sum(item["content_bytes"] for item in items), message_count=len(items),
        text="\n".join(item["hint"] or "" for item in items),
        constrained=any(item["source_input_entry_id"] is not None for item in items),
        # Leave room for provenance and the quoted-data wrapper of each message.
        fits_message=all(item["quoted_size"] <= _QUOTED_LIMIT for item in items),
    ) for key, items in turns.items())


def _with_segments(turns: tuple[Candidate, ...], segments: tuple[Segment, ...]) -> tuple[Candidate, ...]:
    by_first = {segment.source_ids[0]: segment for segment in segments}
    result: list[Candidate] = []
    index = 0
    while index < len(turns):
        first = turns[index]
        segment = by_first.get(first.source_ids[0])
        if segment is None:
            result.append(first)
            index += 1
            continue
        end = index
        covered: list[str] = []
        while end < len(turns) and len(covered) < len(segment.source_ids):
            covered.extend(turns[end].source_ids)
            end += 1
        if tuple(covered) != segment.source_ids:
            raise AdmissionDenied("COMPACTION_REUSE_SCOPE_CHANGED")
        parts = turns[index:end]
        result.append(Candidate(segment.group_id, "history", parts[-1].ordinal, segment.source_ids,
            segment.size_bytes, 1, text="\n".join(item.text for item in parts),
            constrained=any(item.constrained for item in parts)))
        index = end
    return tuple(result)


def plan_selection(
    policy: str, history: list[sqlite3.Row], replays: tuple[Candidate, ...],
    fixed: tuple[AcquiredSource, ...], capacity: CapacityPolicy, tokens_per_byte: int,
    segments: tuple[Segment, ...] = (),
) -> RoleSelection:
    if policy not in (ACTIVE_SELECTION, SHADOW_SELECTION):
        raise AdmissionDenied("AGENT_CONTEXT_SELECTION_INVALID")
    state = loads(fixed[-1].content)
    step_id = state["step_id"]
    steps = state["plan"]["value"]["steps"] if state["plan"] else ()
    step = next((item for item in steps if item["step_id"] == step_id), None)
    query = "\n".join(source.content.decode("utf-8") for source in fixed if source.kind in {"input", "trigger"})
    if step:
        query += "\n" + step["objective"]
    groups = _with_segments(_turns(history), segments) + replays
    input_limit = min(capacity.input_limit_tokens,
                      capacity.context_tokens - capacity.max_output_tokens - capacity.margin_tokens)
    remaining = min(capacity.max_request_bytes, input_limit // tokens_per_byte) - sum(len(s.content) for s in fixed)
    # Replay estimates can include unprojected data. Never reject required evidence
    # on that basis. The provider meter checks the complete request after projection.
    reserved = sum(group.size_bytes for group in replays if group.mandatory)
    decisions = select_groups(
        groups, role=state["role"], query=query, step_id=step_id,
        dependencies=tuple(step["depends_on"]) if step else (),
        source_limit=128 - len(fixed), byte_limit=max(reserved, remaining),
        message_limit=capacity.max_messages - len(fixed),
    )
    versions = {row["source_message_id"]: row["source_version"] for row in history}
    versions.update((sid, 1) for group in replays for sid in group.source_ids)
    return RoleSelection(policy, groups, {item.group_id: item for item in decisions}, versions, segments)
