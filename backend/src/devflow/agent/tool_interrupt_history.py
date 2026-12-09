"""Read the exact ToolCycle descendants of an original consumed approval."""

from copy import deepcopy
from dataclasses import asdict
from importlib.metadata import version
from typing import Any

from langgraph.checkpoint.base import CheckpointTuple
from langgraph.types import Interrupt, StateSnapshot

from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.consumed_interrupt import (
    _config, _interrupts, _plain, _record, _version, _writes, verify_await_consumption,
)
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.runtime.ports.agent import ToolGroup
from devflow.runtime.ports.controlled_run import CONTROLLED_RUN_GRAPH_VERSION
from devflow.runtime.ports.logical_model import LOGICAL_RUN_GRAPH_VERSION
from devflow.runtime.ports.role_preparation import ROLE_PREPARATION_GRAPH_VERSION
from devflow.runtime.ports.compaction_boundary import COMPACTION_GRAPH_VERSION
from devflow.runtime.ports.compaction_link import SUCCESSOR_GRAPH_VERSION
from devflow.runtime.ports.compaction_adopted import ADOPTED_GRAPH_VERSION
from devflow.runtime.ports.compaction_fallback import FALLBACK_GRAPH_VERSION
from devflow.runtime.ports.tool_control import TOOL_CONTROL_GRAPH_VERSION, TOOL_CONTROL_PROTOCOL


_NODES = {
    "inspect_call": ({"call_state"}, {"execute_one_tool", "approval", "reuse_result", "record_denied", "close_unexecuted_calls", "return_unknown"}),
    "execute_one_tool": ({"observation"}, {"persist_cursor", "close_unexecuted_calls", "return_unknown"}),
    "record_denied": ({"observation"}, {"persist_cursor"}),
    "reuse_result": ({"observation"}, {"persist_cursor"}),
    "persist_cursor": ({"call_index"}, {"inspect_call", "verify_message_group"}),
    "close_unexecuted_calls": ({"tool_cycle_result"}, {"verify_message_group"}),
}
_APPROVAL_FIELDS = {"wait_entry", "wait_binding", "wait_request", "wait_consumption", "wait_route"}
_APPROVAL_ROUTES = {"proceed": "inspect_call", "input_sync": "close_unexecuted_calls",
                    "paused": "return_control", "stopping": "return_control", "recovery_required": "return_control"}
MAX_HISTORY_CHECKPOINTS = 2048
_RETAINED_GRAPHS = frozenset({TOOL_CONTROL_GRAPH_VERSION, CONTROLLED_RUN_GRAPH_VERSION,
    LOGICAL_RUN_GRAPH_VERSION, ROLE_PREPARATION_GRAPH_VERSION, COMPACTION_GRAPH_VERSION,
    SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION})


async def _previous(driver: DurableGraphAdapter, record: CheckpointTuple,
                    parents: dict[str, str]) -> tuple[StateSnapshot, CheckpointTuple]:
    if record.parent_config is None:
        raise GraphConflict("Tool approval history has no direct predecessor")
    snapshot = await driver.graph.aget_state(record.parent_config, subgraphs=True)
    before = await _record(driver, snapshot)
    if (_config(driver, before.config, parents) != _config(driver, record.parent_config, parents)
            or before.config["configurable"]["checkpoint_ns"] != record.config["configurable"]["checkpoint_ns"]
            or before.metadata.get("parents") != parents or record.metadata.get("parents") != parents
            or record.metadata["step"] != before.metadata["step"] + 1):
        raise GraphConflict("Tool approval history is not the original consecutive lineage")
    return snapshot, before


def _transition(before: CheckpointTuple, after: CheckpointTuple, snapshot: StateSnapshot,
                fields: set[str], branches: set[str], *, interrupt: Interrupt | None = None,
                completed_child: bool = False) -> None:
    task = snapshot.tasks[0]
    writes = list(before.pending_writes or ())
    if interrupt is not None:
        if (not writes or _writes(writes[:1]) != _writes([(task.id, "__interrupt__", [interrupt])])
                or not _interrupts(snapshot.interrupts, interrupt) or not _interrupts(task.interrupts, interrupt)):
            raise GraphConflict("Original approval wrapper lost its propagated interrupt")
        writes = writes[1:]
    elif completed_child:
        if not isinstance(task.state, StateSnapshot) or snapshot.interrupts or task.interrupts:
            raise GraphConflict("Unentered wrapper changed its original static return")
    elif snapshot.interrupts or task.interrupts or task.state is not None:
        raise GraphConflict("Tool history has another unresolved child or interrupt")
    outputs: dict[str, Any] = {}
    next_node: str | None = None
    for task_id, channel, value in writes:
        if task_id != task.id or channel in outputs:
            raise GraphConflict("Tool history writes changed original task or channel")
        if channel.startswith("branch:to:"):
            if next_node is not None or channel[10:] not in branches or value is not None:
                raise GraphConflict("Tool history changed its original branch")
            next_node = channel[10:]
        elif channel not in fields:
            raise GraphConflict("Tool history has an unrelated or incomplete task write")
        outputs[channel] = value
    if ({key for key in outputs if not key.startswith("branch:")} != fields
            or (branches and next_node is None) or (not branches and next_node is not None)):
        raise GraphConflict("Tool history lacks the complete original node output")
    old, new = before.checkpoint, after.checkpoint
    old_branch = "branch:to:" + task.name
    values = old["channel_values"]
    if old_branch not in values or values[old_branch] is not None:
        raise GraphConflict("Tool history did not start at its original node")
    expected = {**values, **outputs}
    if old_branch not in outputs:
        del expected[old_branch]
    if _plain(new["channel_values"]) != _plain(expected):
        raise GraphConflict("Tool history changed state outside its original writes")
    old_versions, new_versions = old["channel_versions"], new["channel_versions"]
    changed = set(outputs) | {old_branch}
    next_version = new_versions.get(next(iter(outputs)))
    if (_version(next_version) != max(_version(item) for item in old_versions.values()) + 1
            or _plain(new_versions) != _plain({**old_versions, **dict.fromkeys(changed, next_version)})
            or new.get("updated_channels") != sorted(outputs)):
        raise GraphConflict("Tool history channel versions do not match its original writes")
    seen = deepcopy(old["versions_seen"])
    seen[task.name] = {old_branch: old_versions[old_branch]}
    resumed_seen = {**seen, "__interrupt__": old_versions.copy()}
    if _plain(new["versions_seen"]) not in {_plain(seen), _plain(resumed_seen)}:
        raise GraphConflict("Tool history changed unrelated node scheduling")
    mutable = {"id", "ts", "channel_values", "channel_versions", "versions_seen", "updated_channels"}
    if (_plain({key: value for key, value in old.items() if key not in mutable})
            != _plain({key: value for key, value in new.items() if key not in mutable})):
        raise GraphConflict("Tool history changed original checkpoint metadata")


async def _approval(driver: DurableGraphAdapter, snapshot: StateSnapshot, before: CheckpointTuple,
                    after: CheckpointTuple, parents: dict[str, str], original: Interrupt | None) -> bool:
    task = snapshot.tasks[0]
    if not isinstance(task.state, StateSnapshot):
        raise GraphConflict("Original approval lacks its completed Human child")
    child = task.state
    completed = await _record(driver, child, completed=True)
    config = before.config["configurable"]
    namespace = config["checkpoint_ns"] + "|approval:" + task.id
    child_parents = {**parents, config["checkpoint_ns"]: config["checkpoint_id"]}
    if (completed.config["configurable"].get("checkpoint_ns") != namespace
            or completed.metadata.get("parents") != child_parents):
        raise GraphConflict("Completed approval belongs to another original wrapper")
    route = child.values.get("wait_route")
    if route not in _APPROVAL_ROUTES:
        raise GraphConflict("Completed approval has no valid original return route")
    consumed = bool(snapshot.interrupts or task.interrupts)
    if consumed:
        if original is None:
            raise GraphConflict("Original approval lost its consumed interrupt")
        post_snapshot, post = await _previous(driver, completed, child_parents)
        if post_snapshot.next != ("post_wait_boundary",):
            raise GraphConflict("Completed approval lacks its original post-wait node")
        _transition(post, completed, post_snapshot, {"wait_route"}, set())
        await verify_await_consumption(driver, post, child_parents, original)
    else:
        from devflow.agent.unentered_tool_history import verify_unentered_child

        await verify_unentered_child(driver, child, completed, child_parents)
    target = "recheck_after_wait" if driver.identity.graph_version in _RETAINED_GRAPHS else _APPROVAL_ROUTES[route]
    _transition(before, after, snapshot, _APPROVAL_FIELDS, {target},
                interrupt=original if consumed else None, completed_child=not consumed)
    outputs = after.checkpoint["channel_values"]
    if any(_plain(outputs.get(key)) != _plain(child.values.get(key)) for key in _APPROVAL_FIELDS):
        raise GraphConflict("Approval wrapper changed its original Human output")
    original_call = before.checkpoint["channel_values"].get("call_state")
    if (not isinstance(original_call, dict) or original_call.get("kind") != "approval"
            or _plain(original_call.get("wait_request")) != _plain(child.values.get("wait_request"))):
        raise GraphConflict("Approval no longer belongs to the original tool request")
    return consumed


async def verify_unentered_control(driver: DurableGraphAdapter, snapshot: StateSnapshot,
                                   parents: dict[str, str]) -> None:
    """Prove the current gate even when no prior interrupt was ever entered."""
    if any(version(package) != pinned for package, pinned in (
            ("langgraph", "1.2.25"), ("langgraph-checkpoint", "4.3.2"),
            ("langgraph-checkpoint-sqlite", "3.1.3"))):
        raise GraphConflict("Retained control requires the verified graph engine version")
    record = await _record(driver, snapshot)
    values = record.checkpoint["channel_values"]
    try:
        group = ToolGroup(values["group_ref"], tuple(values["call_ids"]))
        encode_agent_document(group)
    except (KeyError, TypeError, ValueError):
        raise GraphConflict("Retained approval has no original tool group") from None
    task = snapshot.tasks[0]
    if (driver.identity.graph_version not in _RETAINED_GRAPHS
            or values.get("tool_control_protocol") != TOOL_CONTROL_PROTOCOL
            or len(group.call_ids) > 128
            or snapshot.next != ("recheck_after_wait",) or record.metadata.get("parents") != parents
            or snapshot.interrupts or task.interrupts or task.state is not None or record.pending_writes):
        raise GraphConflict("Retained approval has unresolved control work")
    for _ in range(MAX_HISTORY_CHECKPOINTS):
        previous, before = await _previous(driver, record, parents)
        node = previous.tasks[0].name
        if node == "approval":
            if await _approval(driver, previous, before, record, parents, None):
                raise GraphConflict("Unentered control unexpectedly consumed an approval")
            return
        if node != "recheck_after_wait" or record.checkpoint["channel_values"].get("wait_route") not in {
                "paused", "stopping", "recovery_required"}:
            raise GraphConflict("Retained control is not its original consecutive approval")
        _transition(before, record, previous, {"wait_route"}, {"recheck_after_wait"})
        record = before
    raise GraphConflict("Retained control exceeds its bounded inspection limit")


async def verify_tool_history(driver: DurableGraphAdapter, snapshot: StateSnapshot, record: CheckpointTuple,
                              parents: dict[str, str], original: Interrupt) -> None:
    values = record.checkpoint["channel_values"]
    retained = driver.identity.graph_version in _RETAINED_GRAPHS
    if retained and values.get("tool_control_protocol") != TOOL_CONTROL_PROTOCOL:
        raise GraphConflict("Retained approval has no original control protocol")
    try:
        group = ToolGroup(values["group_ref"], tuple(values["call_ids"]))
        encode_agent_document(group)
    except (KeyError, TypeError, ValueError):
        raise GraphConflict("Propagated approval has no original immutable tool group") from None
    task = snapshot.tasks[0]
    static_child = isinstance(task.state, StateSnapshot)
    if (not isinstance(original.value, dict) or original.value.get("kind") != "approval" or len(group.call_ids) > 128
            or (record.pending_writes and not (static_child and record.pending_writes == [(task.id, "__interrupt__", ())]))
            or snapshot.interrupts or task.interrupts or (task.state is not None and not static_child)):
        raise GraphConflict("Tool history still has unresolved work")
    if isinstance(task.state, StateSnapshot):
        from devflow.agent.unentered_tool_history import verify_unentered_child

        child = task.state
        child_record = await _record(driver, child)
        config = record.config["configurable"]
        call = values.get("call_state")
        if (task.name != "approval" or not isinstance(call, dict) or call.get("kind") != "approval"
                or child_record.config["configurable"].get("checkpoint_ns") != config["checkpoint_ns"] + "|approval:" + task.id
                or child_record.metadata.get("parents") != {**parents, config["checkpoint_ns"]: config["checkpoint_id"]}
                or child.interrupts or child.tasks[0].interrupts or child.tasks[0].state is not None
                or _plain(call.get("wait_request")) != _plain(child.values.get("wait_request"))):
            raise GraphConflict("Current unentered approval is not the new original tool request")
        await verify_unentered_child(driver, child, child_record,
            {**parents, config["checkpoint_ns"]: config["checkpoint_id"]})
    # A bounded backwards walk proves ancestry, not authorization to execute a call.
    for _ in range(MAX_HISTORY_CHECKPOINTS):
        previous, before = await _previous(driver, record, parents)
        old = before.checkpoint["channel_values"]
        if (old.get("group_ref") != group.group_ref or old.get("call_ids") != list(group.call_ids)
                or _plain(old.get("identity")) != _plain(asdict(driver.identity))):
            raise GraphConflict("Tool history changed its immutable group or execution")
        node = previous.tasks[0].name
        if node == "approval":
            if await _approval(driver, previous, before, record, parents, original):
                return
        elif node == "recheck_after_wait" and retained:
            route = record.checkpoint["channel_values"].get("wait_route")
            routes = {"proceed": "inspect_call", "input_sync": "close_unexecuted_calls",
                      "paused": "recheck_after_wait", "stopping": "recheck_after_wait",
                      "recovery_required": "recheck_after_wait"}
            if not isinstance(route, str) or route not in routes:
                raise GraphConflict("Retained approval has an invalid original control route")
            _transition(before, record, previous, {"wait_route"}, {routes[route]})
        elif node not in _NODES:
            raise GraphConflict("Tool history passed beyond its supported original approval")
        else:
            fields, branches = _NODES[node]
            _transition(before, record, previous, fields, branches)
        record = before
    raise GraphConflict("Tool approval history exceeds its bounded inspection limit")
