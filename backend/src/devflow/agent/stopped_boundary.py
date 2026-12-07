"""Inspect actual checkpoint ancestry without invoking a graph node."""

from dataclasses import asdict
import json
from typing import Any, Literal

from langgraph.checkpoint.base import CheckpointTuple
from langgraph.types import Interrupt, StateSnapshot

from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.consumed_interrupt import consumed_interrupt
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.runtime.ports.agent import ModelOutcome, ModelRoleRequest, PreparedModelStep, WaitConsumption
from devflow.runtime.ports.graph import WaitBinding
from devflow.runtime.ports.graph import GraphPosition, TaskPosition
from devflow.runtime.ports.graph_boundary import ModelRetryBoundary, StoppedBoundaryFacts


def _text(value: Any) -> bool:
    return type(value) is str and bool(value.strip()) and len(value) <= 512


async def _stored(driver: DurableGraphAdapter, snapshot: StateSnapshot, *, completed: bool = False,
                  consumed: Interrupt | None = None) -> CheckpointTuple:
    stored = await driver.saver.aget_tuple(snapshot.config)
    config = snapshot.config["configurable"]
    if (stored is None or stored.config["configurable"] != config
            or config.get("thread_id") != driver.identity.graph_thread_id
            or stored.checkpoint["channel_values"].get("identity") != asdict(driver.identity)
            or snapshot.values.get("identity") != asdict(driver.identity)):
        raise GraphConflict("Boundary checkpoint identity or original location changed")
    if completed:
        if snapshot.next or snapshot.tasks or snapshot.interrupts or stored.pending_writes:
            raise GraphConflict("Completed child still has unresolved work")
    elif (len(snapshot.next) != 1 or len(snapshot.tasks) != 1
            or snapshot.tasks[0].name != snapshot.next[0]
            or snapshot.tasks[0].error is not None):
        raise GraphConflict("Boundary has unresolved tasks, errors or interrupts")
    elif snapshot.interrupts or snapshot.tasks[0].interrupts:
        if (consumed is None or not isinstance(snapshot.tasks[0].state, StateSnapshot)
                or snapshot.interrupts != (consumed,) or snapshot.tasks[0].interrupts != (consumed,)):
            raise GraphConflict("Boundary interrupt lacks its original consumption proof")
    return stored


async def _unstarted_child(driver: DurableGraphAdapter, snapshot: StateSnapshot,
                           namespace: str, parent: CheckpointTuple) -> None:
    expected = {"configurable": {"__pregel_checkpointer": driver.saver,
        "thread_id": driver.identity.graph_thread_id, "checkpoint_ns": namespace}}
    if (snapshot.config != expected or snapshot.values != {} or snapshot.next or snapshot.tasks
            or snapshot.interrupts or snapshot.metadata is not None or snapshot.created_at is not None
            or snapshot.parent_config is not None or parent.pending_writes):
        raise GraphConflict("Unstarted child does not match its original empty task")
    if not await driver.saver.namespace_is_unused(driver.identity.graph_thread_id, namespace):
        raise GraphConflict("Unstarted child has checkpoint or pending write history")


async def _normal_human_return(driver: DurableGraphAdapter, snapshot: StateSnapshot,
                               before: CheckpointTuple, after: CheckpointTuple) -> bool:
    if (snapshot.next != ("human",) or len(snapshot.tasks) != 1 or snapshot.tasks[0].error is not None
            or before.config["configurable"] != snapshot.config["configurable"]
            or before.checkpoint["channel_values"].get("identity") != asdict(driver.identity)
            or snapshot.values.get("identity") != asdict(driver.identity)):
        return False
    task = snapshot.tasks[0]
    values, old = after.checkpoint["channel_values"], before.checkpoint["channel_values"]
    route, receipt = values.get("wait_route"), values.get("wait_consumption")
    if (route not in {"proceed", "input_sync"} or len(task.interrupts) != 1
            or snapshot.interrupts != task.interrupts or not isinstance(task.state, StateSnapshot)
            or not isinstance(receipt, dict)):
        return False
    try:
        consumption = WaitConsumption(**{**receipt, "binding": WaitBinding(**receipt["binding"])})
        encode_agent_document(consumption)
    except (KeyError, TypeError, ValueError):
        return False
    original = task.interrupts[0]
    if (json.dumps(original.value, sort_keys=True, allow_nan=False)
            != json.dumps(asdict(consumption.binding), sort_keys=True, allow_nan=False)
            or original.response_schema is not None):
        return False
    completed = await _stored(driver, task.state, completed=True)
    if (completed.config["configurable"].get("checkpoint_ns") != "human:" + task.id
            or completed.metadata.get("parents") != {"": before.config["configurable"]["checkpoint_id"]}
            or task.state.values.get("wait_route") != route
            or json.dumps(task.state.values.get("wait_consumption"), sort_keys=True, allow_nan=False)
                != json.dumps(receipt, sort_keys=True, allow_nan=False)
            or "branch:to:human" not in old or old["branch:to:human"] is not None
            or before.pending_writes is None or len(before.pending_writes) != 4
            or before.pending_writes[0] != (task.id, "__interrupt__", [original])):
        return False
    expected = {**old, "wait_route": route, "wait_consumption": receipt, "branch:to:input_sync": None}
    del expected["branch:to:human"]
    writes = [(task.id, "wait_route", route), (task.id, "wait_consumption", receipt),
              (task.id, "branch:to:input_sync", None)]
    return (json.dumps(values, sort_keys=True, allow_nan=False) == json.dumps(expected, sort_keys=True, allow_nan=False)
            and json.dumps(before.pending_writes[1:], sort_keys=True, allow_nan=False)
                == json.dumps(writes, sort_keys=True, allow_nan=False))


async def _parent(driver: DurableGraphAdapter, child: CheckpointTuple) -> tuple[StateSnapshot, CheckpointTuple] | None:
    if child.parent_config is None:
        return None
    snapshot = await driver.graph.aget_state(child.parent_config, subgraphs=True)
    if snapshot.interrupts or any(task.interrupts for task in snapshot.tasks):
        stored = await driver.saver.aget_tuple(snapshot.config)
        if stored is None or not await _normal_human_return(driver, snapshot, stored, child):
            return None
    else:
        stored = await _stored(driver, snapshot)
    current = child.config["configurable"]
    parent = stored.config["configurable"]
    if (parent != child.parent_config["configurable"] or parent.get("checkpoint_ns", "") != ""
            or current.get("checkpoint_ns", "") != ""
            or child.metadata.get("source") != "loop" or stored.metadata.get("source") != "loop"
            or type(child.metadata.get("step")) is not int or type(stored.metadata.get("step")) is not int
            or child.metadata["step"] != stored.metadata["step"] + 1):
        return None
    return snapshot, stored


async def _control(driver: DurableGraphAdapter, root: CheckpointTuple,
                   expected: GraphPosition) -> tuple[Literal["verified", "not_control", "unverified"], str | None, TaskPosition | None]:
    if len(expected.tasks) != 1 or expected.next_nodes != ("input_sync",):
        return "not_control", None, None
    parent = await _parent(driver, root)
    if parent is None:
        return "unverified", None, None
    snapshot, control = parent
    if snapshot.next != ("control_boundary",):
        return "not_control", None, None
    task = snapshot.tasks[0]
    if task.state is not None or control.pending_writes != [(task.id, "branch:to:input_sync", None)]:
        return "unverified", None, None
    if control.parent_config is not None:
        source_snapshot = await driver.graph.aget_state(control.parent_config, subgraphs=True)
        if source_snapshot.next == ("human",):
            from devflow.agent.human_control import question_control_reason

            try:
                human_reason = await question_control_reason(driver, root)
            except GraphConflict:
                return "unverified", None, None
            config = control.config["configurable"]
            return "verified", human_reason, TaskPosition(task.id, task.name, "", config["checkpoint_id"])
    values = root.checkpoint["channel_values"]
    control_values = control.checkpoint["channel_values"]
    reason = values.get("control_reason")
    if (not _text(reason) or control_values.get("control_reason") != reason
            or "branch:to:input_sync" not in values or "branch:to:control_boundary" not in control_values):
        return "unverified", None, None
    source = await _parent(driver, control)
    if source is None:
        return "unverified", None, None
    before, original = source
    origin = before.tasks[0]
    # Other control producers must write their reason on this exact transition.
    if (origin.name not in {"require_confirmed_inputs", "prepare_role", "dispatch_decision", "record_observation"}
            or origin.state is not None):
        return "unverified", None, None
    writes = original.pending_writes or []
    route = reason if origin.name == "require_confirmed_inputs" else "control"
    if (any(task_id != origin.id or channel in {"__error__", "__interrupt__", "__resume__"}
            for task_id, channel, _ in writes)
            or (origin.name == "require_confirmed_inputs" and reason not in {"paused", "stopping", "recovery_required"})
            or control_values.get("route") != route or values.get("route") != route
            or [(channel, value) for _, channel, value in writes if channel == "route"] != [("route", route)]
            or [(channel, value) for _, channel, value in writes if channel == "control_reason"] != [("control_reason", reason)]
            or [(channel, value) for _, channel, value in writes if channel.startswith("branch:")] != [("branch:to:control_boundary", None)]):
        return "unverified", None, None
    config = control.config["configurable"]
    return "verified", reason, TaskPosition(task.id, task.name, "", config["checkpoint_id"])


async def inspect_boundary(driver: DurableGraphAdapter, expected: GraphPosition) -> StoppedBoundaryFacts:
    snapshot = await driver._expected(expected)
    consumed = await consumed_interrupt(driver, snapshot)
    current = snapshot
    root: CheckpointTuple | None = None
    leaf: CheckpointTuple | None = None
    for index, target in enumerate(expected.tasks):
        stored = await _stored(driver, current, consumed=consumed)
        config, task = stored.config["configurable"], current.tasks[0]
        if (task.id != target.task_id or task.name != target.node
                or config.get("checkpoint_ns", "") != target.checkpoint_namespace
                or config.get("checkpoint_id") != target.checkpoint_id):
            raise GraphConflict("Boundary task ancestry differs from original position")
        if root is None:
            root = stored
            if config.get("checkpoint_ns", "") != "":
                raise GraphConflict("Root boundary has a child namespace")
        for task_id, channel, value in stored.pending_writes or ():
            if (isinstance(task.state, StateSnapshot) and task_id == task.id
                    and channel == "__interrupt__" and (value == () or (consumed is not None and value == [consumed]))):
                continue
            raise GraphConflict("Boundary contains unconsumed task writes")
        if index < len(expected.tasks) - 1:
            if not isinstance(task.state, StateSnapshot):
                raise GraphConflict("Boundary child checkpoint is unresolved")
            current = task.state
        elif isinstance(task.state, StateSnapshot):
            namespace = target.checkpoint_namespace
            expected_namespace = (namespace + "|" if namespace else "") + task.name + ":" + task.id
            if "checkpoint_id" not in task.state.config.get("configurable", {}):
                await _unstarted_child(driver, task.state, expected_namespace, stored)
            else:
                child = await _stored(driver, task.state, completed=True)
                child_config = child.config["configurable"]
                if (child_config.get("checkpoint_ns") != expected_namespace
                        or not _text(child_config.get("checkpoint_id"))):
                    raise GraphConflict("Completed child does not belong to the original wrapper")
        elif task.state is not None:
            raise GraphConflict("Boundary leaf still has an unresolved child")
        leaf = stored
    if root is None or leaf is None:
        raise GraphConflict("Boundary lacks its exact original task")
    control_status, reason, control_task = await _control(driver, root, expected)
    completion = None
    if expected.kind == "completion_candidate":
        completion = root.checkpoint["channel_values"].get("completion")
        if (len(expected.tasks) != 1 or expected.next_nodes != ("completion_gate",)
                or not _text(completion) or snapshot.values.get("completion") != completion):
            raise GraphConflict("Completion candidate lacks its original root gate")
    retry = None
    if expected.tasks[-1].node == "retry_gate":
        if len(expected.tasks) < 2:
            raise GraphConflict("Model retry lacks its original nested namespace")
        values = leaf.checkpoint["channel_values"]
        try:
            request = ModelRoleRequest(**values["model_request"])
            step = PreparedModelStep(**values["model_step"])
            outcome = ModelOutcome(**values["model_outcome"])
            for document in (request, step, outcome):
                encode_agent_document(document)
        except (KeyError, TypeError, ValueError):
            raise GraphConflict("Malformed model retry boundary") from None
        if ((request.request_id, request.role) != (step.request_id, step.role)
                or outcome.model_step_id != step.model_step_id or outcome.kind != "retry_wait"):
            raise GraphConflict("Model retry does not match its original prepared step")
        retry = ModelRetryBoundary(expected.tasks[-1], step, outcome)
    return StoppedBoundaryFacts(expected, control_status, reason, control_task, completion, retry)
