"""Serial, bounded tool-call groups using the runtime's existing Gateway facts."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from devflow.agent.human import HumanState, WaitRequest, _consumption, _entry, compile_human_graph
from devflow.runtime.ports.agent import (
    ToolCallState as ToolCallState, ToolCycleError as ToolCycleError,
    ToolCycleRuntime as ToolCycleRuntime, ToolGroup as ToolGroup,
    ToolObservation as ToolObservation,
)
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.tool_control import TOOL_CONTROL_PROTOCOL


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 512


class ToolCycleState(HumanState, total=False):
    group_ref: str
    call_ids: list[str]
    call_index: int
    call_state: dict[str, Any]
    observation: dict[str, Any]
    tool_cycle_result: str
    group_evidence_ref: str


class RetainedToolCycleState(ToolCycleState, total=False):
    tool_control_protocol: str


def compile_tool_cycle_graph(runtime: ToolCycleRuntime, *, max_calls: int) -> CompiledStateGraph[ToolCycleState, None, ToolCycleState, ToolCycleState]:
    return _compile_tool_cycle_graph(runtime, max_calls=max_calls)


def _compile_tool_cycle_graph(runtime: ToolCycleRuntime, *, max_calls: int,
                              retain_control: bool = False) -> CompiledStateGraph[ToolCycleState, None, ToolCycleState, ToolCycleState]:
    if type(max_calls) is not int or not 1 <= max_calls <= 128:
        raise ValueError("Tool group limit must be between 1 and 128")
    human = compile_human_graph(runtime)

    def identity(state: ToolCycleState) -> GraphIdentity:
        return GraphIdentity(**state["identity"])

    def group(state: ToolCycleState) -> ToolGroup:
        return ToolGroup(state["group_ref"], tuple(state["call_ids"]))

    def call(state: ToolCycleState) -> ToolCallState:
        raw = state["call_state"]
        wait = WaitRequest(**raw["wait_request"]) if raw.get("wait_request") is not None else None
        return ToolCallState(**{**raw, "wait_request": wait})

    async def load(state: ToolCycleState) -> dict[str, Any]:
        value = await runtime.load_tool_group(identity(state), state["group_ref"])
        if not isinstance(value, ToolGroup) or value.group_ref != state["group_ref"] or len(value.call_ids) > max_calls:
            raise ToolCycleError("Tool group identity or size is invalid")
        result: dict[str, Any] = {"call_ids": list(value.call_ids), "call_index": 0}
        if retain_control:
            result["tool_control_protocol"] = TOOL_CONTROL_PROTOCOL
        return result

    async def inspect(state: ToolCycleState) -> dict[str, Any]:
        value = group(state)
        index = state["call_index"]
        if type(index) is not int or not 0 <= index < len(value.call_ids):
            raise ToolCycleError("Tool cursor is outside the immutable group")
        current = await runtime.inspect_tool_call(identity(state), value, value.call_ids[index])
        if not isinstance(current, ToolCallState) or current.call_id != value.call_ids[index]:
            raise ToolCycleError("Tool disposition changed its call")
        return {"call_state": asdict(current)}

    async def approval(state: ToolCycleState) -> dict[str, Any]:
        current = call(state)
        if current.kind != "approval" or current.wait_request is None:
            raise ToolCycleError("Approval has no original request")
        result = await human.ainvoke({"identity": state["identity"], "wait_request": asdict(current.wait_request)})
        return {key: result[key] for key in ("wait_entry", "wait_binding", "wait_request", "wait_consumption", "wait_route")}

    async def execute(state: ToolCycleState) -> dict[str, Any]:
        current = call(state)
        if current.kind != "execute":
            raise ToolCycleError("Tool dispatch lacks an executable disposition")
        result = await runtime.execute_tool_once(identity(state), group(state), current)
        if not isinstance(result, ToolObservation) or result.call_id != current.call_id:
            raise ToolCycleError("Tool result changed its call")
        return {"observation": asdict(result)}

    async def recheck_after_wait(state: RetainedToolCycleState) -> dict[str, Any]:
        if state.get("tool_control_protocol") != TOOL_CONTROL_PROTOCOL:
            raise ToolCycleError("Retained approval lacks its original control protocol")
        current = call(state)
        value, index = group(state), state["call_index"]
        if (current.kind != "approval" or current.wait_request is None
                or type(index) is not int or not 0 <= index < len(value.call_ids)
                or current.call_id != value.call_ids[index]):
            raise ToolCycleError("Retained approval lacks its original call")
        if asdict(current.wait_request) != state.get("wait_request"):
            raise ToolCycleError("Retained approval changed its original request")
        route = await runtime.after_wait(identity(state), current.wait_request, _consumption(state), _entry(state))
        if not isinstance(route, str) or route not in {"proceed", "input_sync", "paused", "stopping", "recovery_required"}:
            raise ToolCycleError("Invalid retained approval control route")
        return {"wait_route": route}

    async def denied(state: ToolCycleState) -> dict[str, Any]:
        current = call(state)
        if current.kind != "denied":
            raise ToolCycleError("Denied result lacks a denied disposition")
        result = await runtime.record_tool_denied(identity(state), group(state), current)
        if not isinstance(result, ToolObservation) or result.call_id != current.call_id or result.kind != "known":
            raise ToolCycleError("Denied result does not close its original call")
        return {"observation": asdict(result)}

    def reuse(state: ToolCycleState) -> dict[str, Any]:
        current = call(state)
        return {"observation": asdict(ToolObservation(current.call_id, "known", current.evidence_ref))}

    def record(state: ToolCycleState) -> dict[str, Any]:
        result = ToolObservation(**state["observation"])
        if result.kind != "known" or result.call_id != group(state).call_ids[state["call_index"]]:
            raise ToolCycleError("Only known original results advance the tool cursor")
        return {"call_index": state["call_index"] + 1}

    async def close(state: ToolCycleState) -> dict[str, Any]:
        await runtime.close_tool_group(identity(state), group(state))
        return {"tool_cycle_result": "needs_sync"}

    async def verify(state: ToolCycleState) -> dict[str, Any]:
        evidence = await runtime.verify_tool_group(identity(state), group(state))
        if not _text(evidence):
            raise ToolCycleError("Tool group lacks complete-message evidence")
        return {"group_evidence_ref": evidence, "tool_cycle_result": state.get("tool_cycle_result", "ready")}

    schema = RetainedToolCycleState if retain_control else ToolCycleState
    graph = StateGraph(schema, input_schema=schema, output_schema=schema)
    for name, action in (
        ("load_group", load), ("inspect_call", inspect), ("approval", approval),
        ("execute_one_tool", execute), ("record_denied", denied), ("reuse_result", reuse),
        ("persist_cursor", record), ("close_unexecuted_calls", close), ("verify_message_group", verify),
    ):
        graph.add_node(name, action)
    graph.add_node("return_unknown", lambda _: {"tool_cycle_result": "recovery_required"})
    graph.add_node("return_control", lambda state: {"tool_cycle_result": state["wait_route"]})
    graph.add_edge(START, "load_group")
    graph.add_edge("load_group", "inspect_call")
    graph.add_conditional_edges("inspect_call", lambda state: state["call_state"]["kind"], {
        "execute": "execute_one_tool", "approval": "approval", "known": "reuse_result",
        "denied": "record_denied", "stale": "close_unexecuted_calls", "unknown": "return_unknown",
    })
    if retain_control:
        graph.add_node("recheck_after_wait", recheck_after_wait)
        graph.add_edge("approval", "recheck_after_wait")
        graph.add_conditional_edges("recheck_after_wait", lambda state: state["wait_route"], {
            "proceed": "inspect_call", "input_sync": "close_unexecuted_calls",
            "paused": "recheck_after_wait", "stopping": "recheck_after_wait", "recovery_required": "recheck_after_wait",
        })
    else:
        graph.add_conditional_edges("approval", lambda state: state["wait_route"], {
            "proceed": "inspect_call", "input_sync": "close_unexecuted_calls",
            "paused": "return_control", "stopping": "return_control", "recovery_required": "return_control",
        })
    graph.add_conditional_edges("execute_one_tool", lambda state: state["observation"]["kind"], {
        "known": "persist_cursor", "stale": "close_unexecuted_calls", "unknown": "return_unknown",
    })
    graph.add_edge("record_denied", "persist_cursor")
    graph.add_edge("reuse_result", "persist_cursor")
    graph.add_conditional_edges("persist_cursor", lambda state: state["call_index"] < len(state["call_ids"]), {
        True: "inspect_call", False: "verify_message_group",
    })
    graph.add_edge("close_unexecuted_calls", "verify_message_group")
    graph.add_edge("verify_message_group", END)
    graph.add_edge("return_unknown", END)
    graph.add_edge("return_control", END)
    return graph.compile(
        name="ToolCycleGraph", interrupt_before=["execute_one_tool", "record_denied", "close_unexecuted_calls",
            *(["recheck_after_wait"] if retain_control else [])],
        interrupt_after=["persist_cursor", "approval"],
    )
