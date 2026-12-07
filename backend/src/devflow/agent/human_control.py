"""Prove a question's return from its original child lineage."""

from importlib.metadata import version

from langgraph.checkpoint.base import CheckpointTuple
from langgraph.types import StateSnapshot

from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.consumed_interrupt import _plain, _record, verify_await_consumption
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.tool_interrupt_history import _previous, _transition
from devflow.agent.unentered_tool_history import verify_unentered_child
from devflow.runtime.ports.agent import WaitRequest


async def _input_boundary(driver: DurableGraphAdapter, root: CheckpointTuple) -> CheckpointTuple:
    if any(version(package) != pinned for package, pinned in (
            ("langgraph", "1.2.25"), ("langgraph-checkpoint", "4.3.2"),
            ("langgraph-checkpoint-sqlite", "3.1.3"))):
        raise GraphConflict("Question control requires the verified graph engine version")
    current = await driver.graph.aget_state(root.config, subgraphs=True)
    latest = await _record(driver, current)
    if (current.next != ("input_sync",) or latest.pending_writes
            or latest.config["configurable"].get("checkpoint_ns") != ""
            or latest.metadata.get("parents") != {}):
        raise GraphConflict("Question control has no original root input boundary")
    return latest


async def _question_return(driver: DurableGraphAdapter, source: StateSnapshot,
                           before: CheckpointTuple, after: CheckpointTuple, *, control: bool) -> str:
    task = source.tasks[0]
    if source.next != ("human",) or not isinstance(task.state, StateSnapshot):
        raise GraphConflict("Question control has no original completed Human child")
    child = task.state
    completed = await _record(driver, child, completed=True)
    parents = {"": before.config["configurable"]["checkpoint_id"]}
    if (completed.config["configurable"].get("checkpoint_ns") != "human:" + task.id
            or completed.metadata.get("parents") != parents):
        raise GraphConflict("Question control child belongs to another wrapper")
    try:
        request = WaitRequest(**child.values["wait_request"])
        encode_agent_document(request)
    except (KeyError, TypeError, ValueError):
        raise GraphConflict("Question control lacks its original request") from None
    if (request.kind != "question"
            or _plain(source.values.get("wait_request")) != _plain(child.values["wait_request"])):
        raise GraphConflict("Question control changed its original question")
    route = child.values.get("wait_route")
    routes = {"paused", "stopping", "recovery_required"} if control else {"proceed", "input_sync"}
    if not isinstance(route, str) or route not in routes:
        raise GraphConflict("Question control has no supported original control route")
    original = None
    if source.interrupts or task.interrupts:
        if len(source.interrupts) != 1:
            raise GraphConflict("Question control changed its original interrupt")
        original = source.interrupts[0]
        post_snapshot, post = await _previous(driver, completed, parents)
        if post_snapshot.next != ("post_wait_boundary",):
            raise GraphConflict("Question control lacks its original post-wait node")
        _transition(post, completed, post_snapshot, {"wait_route"}, set())
        await verify_await_consumption(driver, post, parents, original)
    else:
        await verify_unentered_child(driver, child, completed, parents, expected_kind="question")
    fields = {"wait_route", "wait_consumption"}
    _transition(before, after, source, fields, {"control_boundary" if control else "input_sync"},
                interrupt=original, completed_child=original is None)
    if any(_plain(after.checkpoint["channel_values"].get(key)) != _plain(child.values.get(key)) for key in fields):
        raise GraphConflict("Question wrapper changed its original child output")
    return route


async def question_normal_return(driver: DurableGraphAdapter, root: CheckpointTuple) -> None:
    latest = await _input_boundary(driver, root)
    source, before = await _previous(driver, latest, {})
    await _question_return(driver, source, before, latest, control=False)


async def question_control_reason(driver: DurableGraphAdapter, root: CheckpointTuple) -> str:
    latest = await _input_boundary(driver, root)
    boundary, control = await _previous(driver, latest, {})
    if boundary.next != ("control_boundary",):
        raise GraphConflict("Question control did not pass its original boundary")
    source, before = await _previous(driver, control, {})
    route = await _question_return(driver, source, before, control, control=True)
    _transition(control, latest, boundary, set(), {"input_sync"})
    return route
