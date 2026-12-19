"""Read the exact pinned update/gate lineage without changing a checkpoint."""

from copy import deepcopy
from dataclasses import asdict
from importlib.metadata import version
import json
from typing import Any, Literal, cast
from uuid import UUID, uuid5

from langgraph.checkpoint.base import CheckpointTuple
from langgraph.types import StateSnapshot

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.state.ports import GraphPosition
from devflow.agent.state.graph_continuation import CompletionContinuationProof


def _json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError):
        raise GraphConflict("Continuation state is not a plain JSON value") from None


def _version_number(value: Any) -> int:
    if type(value) is str:
        prefix, _, suffix = value.partition(".")
        try:
            random_part = float(suffix)
        except ValueError:
            pass
        else:
            if (len(prefix) == 32 and prefix.isascii() and prefix.isdigit()
                    and 0 <= random_part < 1 and suffix == f"{random_part:016}"):
                return int(prefix)
    raise GraphConflict("Continuation has an invalid pinned channel version")


def _internal_transition(before: CheckpointTuple, after: CheckpointTuple, *, applied: bool) -> None:
    old, new = before.checkpoint, after.checkpoint
    for checkpoint in (old, new):
        if type(checkpoint["v"]) is not int or checkpoint["v"] != 4:
            raise GraphConflict("Continuation checkpoint format changed")
        for versions in (checkpoint["channel_versions"], *checkpoint["versions_seen"].values()):
            for item in versions.values():
                _version_number(item)
    changed = {"boundary_kind", "branch:to:completion_gate"}
    changed.update({"trigger_ref", "branch:to:input_sync"} if applied else {"completion", "continuation_id"})
    versions_before, versions_after = old["channel_versions"], new["channel_versions"]
    next_version = versions_after.get("boundary_kind")
    if (_version_number(next_version) != max(_version_number(item) for item in versions_before.values()) + 1
            or _json(versions_after) != _json({**versions_before, **dict.fromkeys(changed, next_version)})):
        raise GraphConflict("Continuation changed unrelated channel versions")
    seen = deepcopy(old["versions_seen"])
    if applied:
        seen.setdefault("completion_gate", {})["branch:to:completion_gate"] = versions_before["branch:to:completion_gate"]
        seen["__interrupt__"] = versions_before.copy()
    expected_updated = ["boundary_kind", "branch:to:input_sync", "trigger_ref"] if applied else None
    if (_json(new["versions_seen"]) != _json(seen)
            or _json(new.get("updated_channels")) != _json(expected_updated)):
        raise GraphConflict("Continuation changed original channel scheduling")
    mutable = {"id", "ts", "channel_values", "channel_versions", "versions_seen", "updated_channels"}
    if (_json({key: value for key, value in old.items() if key not in mutable})
            != _json({key: value for key, value in new.items() if key not in mutable})
            or _json(before.metadata.get("parents")) != _json(after.metadata.get("parents"))):
        raise GraphConflict("Continuation changed unrelated checkpoint metadata")


async def _root(driver: DurableGraphAdapter, snapshot: StateSnapshot) -> CheckpointTuple:
    config = snapshot.config["configurable"]
    record = await driver.saver.aget_tuple(snapshot.config)
    if (record is None or config.get("thread_id") != driver.identity.graph_thread_id
            or config.get("checkpoint_ns", "") != "" or not config.get("checkpoint_id")
            or record.config["configurable"] != config or record.checkpoint["id"] != config["checkpoint_id"]
            or _json(record.checkpoint["channel_values"].get("identity")) != _json(asdict(driver.identity))
            or _json(snapshot.values.get("identity")) != _json(asdict(driver.identity))
            or len(snapshot.tasks) != 1 or len(snapshot.next) != 1 or snapshot.interrupts
            or snapshot.tasks[0].name != snapshot.next[0] or snapshot.tasks[0].state is not None
            or snapshot.tasks[0].error is not None or snapshot.tasks[0].interrupts):
        raise GraphConflict("Continuation requires its exact serial root checkpoint")
    return cast(CheckpointTuple, record)


async def _parent(driver: DurableGraphAdapter, record: CheckpointTuple) -> tuple[StateSnapshot, CheckpointTuple]:
    if record.parent_config is None:
        raise GraphConflict("Continuation has no original parent checkpoint")
    snapshot = await driver.graph.aget_state(record.parent_config)
    parent = await _root(driver, snapshot)
    if (parent.config["configurable"] != record.parent_config["configurable"]
            or type(record.metadata.get("step")) is not int or type(parent.metadata.get("step")) is not int
            or record.metadata["step"] != parent.metadata["step"] + 1):
        raise GraphConflict("Continuation parent is not the direct original predecessor")
    return snapshot, parent


async def inspect_continuation(
    driver: DurableGraphAdapter, origin: GraphPosition, snapshot: StateSnapshot, *, candidate_ref: str, continuation_id: str,
) -> CompletionContinuationProof:
    if any(version(package) != pinned for package, pinned in (
            ("langgraph", "1.2.25"), ("langgraph-checkpoint", "4.3.2"),
            ("langgraph-checkpoint-sqlite", "3.1.3"))):
        raise GraphConflict("Completion continuation requires the verified graph engine version")
    current = driver.position_from_snapshot(snapshot)
    latest = await _root(driver, snapshot)
    if latest.pending_writes or current.kind != "boundary":
        raise GraphConflict("Continuation still has unresolved writes or candidate")
    phase: Literal["prepared", "applied"]
    if current.next_nodes == ("completion_gate",):
        prepared_snapshot, prepared = snapshot, latest
        phase = "prepared"
    elif current.next_nodes == ("input_sync",):
        prepared_snapshot, prepared = await _parent(driver, latest)
        phase = "applied"
    else:
        raise GraphConflict("Continuation has advanced past its original input boundary")
    prepared_position = driver.position_from_snapshot(prepared_snapshot)
    original_snapshot, original = await _parent(driver, prepared)
    if (driver.position_from_snapshot(original_snapshot) != origin or origin.identity != driver.identity
            or prepared_position.kind != "boundary" or prepared_position.next_nodes != ("completion_gate",)
            or original.metadata.get("source") != "loop" or prepared.metadata.get("source") != "update"):
        raise GraphConflict("Continuation does not descend from the original candidate")
    before = original.checkpoint["channel_values"]
    staged = prepared.checkpoint["channel_values"]
    if (before.get("completion") != candidate_ref or before.get("boundary_kind") != "completion_candidate"
            or before.get("continuation_id") == continuation_id or "branch:to:completion_gate" not in before
            or before["branch:to:completion_gate"] is not None):
        raise GraphConflict("Original completion candidate or continuation identity differs")
    expected = {**before, "continuation_id": continuation_id, "completion": None, "boundary_kind": "boundary"}
    if _json(staged) != _json(expected):
        raise GraphConflict("Continuation changed state outside its three allowed fields")
    _internal_transition(original, prepared, applied=False)
    # Pinned LangGraph aupdate_state writes under this deterministic update task,
    # not the original pending completion_gate task.
    try:
        update_task = str(uuid5(UUID(origin.checkpoint_id), "__interrupt__"))
    except ValueError:
        raise GraphConflict("Original checkpoint has an invalid update-task identity") from None
    if original.pending_writes != [
        (update_task, "continuation_id", continuation_id),
        (update_task, "completion", None),
        (update_task, "boundary_kind", "boundary"),
        (update_task, "branch:to:completion_gate", None),
    ]:
        raise GraphConflict("Original candidate lacks its exact continuation update writes")
    if phase == "applied":
        if latest.metadata.get("source") != "loop":
            raise GraphConflict("Continuation was not applied by the original gate")
        task_id = prepared_position.tasks[0].task_id
        if prepared.pending_writes != [
            (task_id, "boundary_kind", "boundary"),
            (task_id, "trigger_ref", continuation_id),
            (task_id, "branch:to:input_sync", None),
        ]:
            raise GraphConflict("Original completion gate lacks its exact transition writes")
        expected = {**staged, "trigger_ref": continuation_id, "branch:to:input_sync": None}
        del expected["branch:to:completion_gate"]
        if _json(latest.checkpoint["channel_values"]) != _json(expected):
            raise GraphConflict("Completion gate changed unrelated original state")
        _internal_transition(prepared, latest, applied=True)
    return CompletionContinuationProof(origin, prepared_position, current, candidate_ref, continuation_id, phase)
