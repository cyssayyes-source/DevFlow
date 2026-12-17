"""Verify a propagated interrupt against the original completed await node."""

from copy import deepcopy
from dataclasses import asdict
from importlib.metadata import version
import json
from typing import Any, cast

from langgraph.checkpoint.base import CheckpointTuple
from langchain_core.runnables import RunnableConfig
from langgraph.types import Interrupt, StateSnapshot

from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.graph_documents import encode_graph_document
from devflow.agent.ports import WaitConsumption, WaitEntry, WaitRequest
from devflow.agent.state.ports import ResumeIntent, WaitBinding, WaitPosition
from devflow.agent.state.graph_recovery import HUMAN_WAIT_MARKER


def _plain(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError):
        raise GraphConflict("Consumed wait state is not plain JSON") from None


def _version(value: Any) -> int:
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
    raise GraphConflict("Consumed wait has invalid channel versions")


def _interrupts(values: Any, original: Interrupt) -> bool:
    return (type(values) is tuple and len(values) == 1 and isinstance(values[0], Interrupt)
            and _plain(asdict(values[0])) == _plain(asdict(original)))


def _writes(values: Any) -> str:
    normalized = []
    for task, channel, value in values or ():
        if channel == "__interrupt__":
            if type(value) is not list or len(value) != 1 or not isinstance(value[0], Interrupt):
                raise GraphConflict("Consumed interrupt write is not the original single interrupt")
            value = [asdict(value[0])]
        normalized.append((task, channel, value))
    return _plain(normalized)


def _config(driver: DurableGraphAdapter, value: RunnableConfig, parents: Any) -> dict[str, Any]:
    if type(parents) is not dict:
        raise GraphConflict("Consumed wait lacks its parent checkpoint map")
    config = dict(value["configurable"])
    if "__pregel_checkpointer" in config and config.pop("__pregel_checkpointer") is not driver.saver:
        raise GraphConflict("Consumed wait uses another checkpoint store")
    checkpoint_map = config.pop("checkpoint_map", None)
    if (set(config) != {"thread_id", "checkpoint_ns", "checkpoint_id"}
            or not all(type(item) is str and item for key, item in config.items() if key != "checkpoint_ns")
            or type(config["checkpoint_ns"]) is not str
            or (checkpoint_map is not None and checkpoint_map != {**parents, config["checkpoint_ns"]: config["checkpoint_id"]})):
        raise GraphConflict("Consumed wait checkpoint map changed")
    return config


async def _record(driver: DurableGraphAdapter, snapshot: StateSnapshot, *, completed: bool = False) -> CheckpointTuple:
    record = await driver.saver.aget_tuple(snapshot.config)
    config = snapshot.config["configurable"]
    if (record is None or record.config["configurable"] != config
            or config.get("thread_id") != driver.identity.graph_thread_id
            or record.checkpoint["id"] != config.get("checkpoint_id")
            or _plain(record.checkpoint["channel_values"].get("identity")) != _plain(asdict(driver.identity))
            or _plain(snapshot.values.get("identity")) != _plain(asdict(driver.identity))
            or snapshot.metadata != record.metadata
            or snapshot.created_at != record.checkpoint["ts"]):
        raise GraphConflict("Consumed interrupt checkpoint or task changed")
    if completed:
        if snapshot.next or snapshot.tasks or snapshot.interrupts or record.pending_writes:
            raise GraphConflict("Consumed wait child has not completed")
    elif (len(snapshot.tasks) != 1 or snapshot.next != (snapshot.tasks[0].name,)
            or snapshot.tasks[0].error is not None):
        raise GraphConflict("Consumed interrupt has no exact original task")
    if (type(record.checkpoint["v"]) is not int or record.checkpoint["v"] != 4
            or record.metadata.get("source") != "loop" or type(record.metadata.get("step")) is not int):
        raise GraphConflict("Consumed interrupt checkpoint format or origin changed")
    for versions in (record.checkpoint["channel_versions"], *record.checkpoint["versions_seen"].values()):
        for item in versions.values():
            _version(item)
    parents = record.metadata.get("parents", {})
    _config(driver, snapshot.config, parents)
    if snapshot.parent_config is None or record.parent_config is None:
        if snapshot.parent_config != record.parent_config:
            raise GraphConflict("Consumed wait original parent changed")
    elif _config(driver, snapshot.parent_config, parents) != _config(driver, record.parent_config, parents):
        raise GraphConflict("Consumed wait original parent changed")
    values = {key: value for key, value in record.checkpoint["channel_values"].items()
              if not key.startswith("branch:")}
    if _plain(values) != _plain(snapshot.values):
        raise GraphConflict("Consumed interrupt snapshot differs from stored state")
    return cast(CheckpointTuple, record)


def _transition(before: CheckpointTuple, after: CheckpointTuple) -> None:
    old, new = before.checkpoint, after.checkpoint
    old_versions, new_versions = old["channel_versions"], new["channel_versions"]
    changed = {"wait_consumption", "branch:to:await_human", "branch:to:post_wait_boundary"}
    next_version = new_versions.get("wait_consumption")
    if _version(next_version) != max(_version(item) for item in old_versions.values()) + 1:
        raise GraphConflict("Consumed wait has invalid next channel version")
    seen = deepcopy(old["versions_seen"])
    seen["__interrupt__"] = old_versions.copy()
    seen["await_human"] = {"branch:to:await_human": old_versions["branch:to:await_human"]}
    mutable = {"id", "ts", "channel_values", "channel_versions", "versions_seen", "updated_channels"}
    if (type(old["v"]) is not int or old["v"] != 4 or type(new["v"]) is not int or new["v"] != 4
            or _plain(new_versions) != _plain({**old_versions, **dict.fromkeys(changed, next_version)})
            or _plain(new["versions_seen"]) != _plain(seen)
            or new.get("updated_channels") != ["branch:to:post_wait_boundary", "wait_consumption"]
            or _plain({key: value for key, value in old.items() if key not in mutable})
                != _plain({key: value for key, value in new.items() if key not in mutable})):
        raise GraphConflict("Consumed wait changed unrelated checkpoint scheduling")


async def consumed_interrupt(driver: DurableGraphAdapter, root: StateSnapshot) -> Interrupt | None:
    if not root.interrupts and not any(task.interrupts for task in root.tasks):
        return None
    if any(version(package) != pinned for package, pinned in (
            ("langgraph", "1.2.25"), ("langgraph-checkpoint", "4.3.2"),
            ("langgraph-checkpoint-sqlite", "3.1.3"))):
        raise GraphConflict("Consumed interrupt requires the verified graph engine version")
    if len(root.interrupts) != 1 or not isinstance(root.interrupts[0], Interrupt):
        raise GraphConflict("Consumed interrupt is not a single original wait")
    original = root.interrupts[0]
    current = root
    parents: dict[str, str] = {}
    # Only the current bounded child chain is evidence, never an arbitrary old receipt.
    for _ in range(16):
        record = await _record(driver, current)
        config, task = record.config["configurable"], current.tasks[0]
        if record.metadata.get("parents") != parents:
            raise GraphConflict("Consumed wait is attached to another parent checkpoint")
        if (parents and isinstance(task.state, StateSnapshot) and not current.interrupts
                and not task.interrupts and "group_ref" in record.checkpoint["channel_values"]):
            from devflow.agent.tool_interrupt_history import verify_tool_history

            await verify_tool_history(driver, current, record, parents, original)
            return original
        if not isinstance(task.state, StateSnapshot):
            break
        if (not _interrupts(current.interrupts, original) or not _interrupts(task.interrupts, original)
                or _writes(record.pending_writes) != _writes([(task.id, "__interrupt__", [original])])):
            raise GraphConflict("Wrapper has writes other than its original propagated interrupt")
        namespace = config.get("checkpoint_ns", "")
        expected_namespace = (namespace + "|" if namespace else "") + task.name + ":" + task.id
        if task.state.config.get("configurable", {}).get("checkpoint_ns") != expected_namespace:
            raise GraphConflict("Consumed wait child belongs to another wrapper task")
        parents[namespace] = config["checkpoint_id"]
        current = task.state
    else:
        raise GraphConflict("Consumed wait ancestry exceeds the supported bound")
    if current.next != ("post_wait_boundary",) and parents:
        from devflow.agent.tool_interrupt_history import verify_tool_history

        await verify_tool_history(driver, current, record, parents, original)
        return original
    if (current.next != ("post_wait_boundary",) or task.state is not None
            or current.interrupts or task.interrupts or record.pending_writes
            or record.parent_config is None or not parents):
        raise GraphConflict("Propagated interrupt has no original post-wait consumption")
    await verify_await_consumption(driver, record, parents, original)
    return original


async def verify_await_consumption(driver: DurableGraphAdapter, record: CheckpointTuple,
                                  parents: dict[str, str], original: Interrupt) -> None:
    if record.parent_config is None:
        raise GraphConflict("Consumed wait has no awaiting parent")
    config = record.config["configurable"]
    previous = await driver.graph.aget_state(record.parent_config, subgraphs=True)
    before = await _record(driver, previous)
    old_config = before.config["configurable"]
    old_task = previous.tasks[0]
    if (_config(driver, before.config, parents) != _config(driver, record.parent_config, parents)
            or old_config.get("checkpoint_ns") != config.get("checkpoint_ns")
            or before.metadata.get("parents") != parents
            or before.metadata.get("source") != "loop" or record.metadata.get("source") != "loop"
            or type(before.metadata.get("step")) is not int or type(record.metadata.get("step")) is not int
            or record.metadata["step"] != before.metadata["step"] + 1
            or previous.next != ("await_human",) or old_task.state is not None
            or not _interrupts(previous.interrupts, original) or not _interrupts(old_task.interrupts, original)
            or original.response_schema is not None):
        raise GraphConflict("Consumed wait lacks its exact direct awaiting parent")
    values, old_values = record.checkpoint["channel_values"], before.checkpoint["channel_values"]
    try:
        binding = WaitBinding(**values["wait_binding"])
        request = WaitRequest(**values["wait_request"])
        entry = WaitEntry(**{**values["wait_entry"], "binding": WaitBinding(**values["wait_entry"]["binding"])})
        consumption = WaitConsumption(**{**values["wait_consumption"],
            "binding": WaitBinding(**values["wait_consumption"]["binding"])})
        for document in (request, entry, consumption):
            encode_agent_document(document)
        target = WaitPosition(binding, original.id, old_config["checkpoint_id"], old_config["checkpoint_ns"], old_task.id)
        intent = ResumeIntent(consumption.intent_id, target, consumption.kind, consumption.payload_ref)
        encode_graph_document(intent)
    except (KeyError, TypeError, ValueError):
        raise GraphConflict("Consumed wait has malformed original evidence") from None
    if (values.get("wait_protocol_marker") != HUMAN_WAIT_MARKER or entry.outcome != "enter"
            or request.kind != binding.kind or entry.binding != binding or consumption.binding != binding
            or _plain(original.value) != _plain(asdict(binding)) or old_values.get("wait_consumption") is not None
            or "branch:to:await_human" not in old_values or old_values["branch:to:await_human"] is not None):
        raise GraphConflict("Consumed wait binding, marker or original outcome changed")
    expected_values = {**old_values, "wait_consumption": asdict(consumption), "branch:to:post_wait_boundary": None}
    del expected_values["branch:to:await_human"]
    if (_plain(values) != _plain(expected_values) or _writes(before.pending_writes) != _writes([
            (old_task.id, "__resume__", [asdict(intent)]),
            (old_task.id, "__interrupt__", [original]),
            (old_task.id, "wait_consumption", asdict(consumption)),
            (old_task.id, "branch:to:post_wait_boundary", None)])):
        raise GraphConflict("Original await task lacks its exact resume and consumption writes")
    _transition(before, record)
