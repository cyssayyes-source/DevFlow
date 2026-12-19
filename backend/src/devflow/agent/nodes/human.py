"""Persistent human-wait nodes; the injected runtime owns the business ledger.

These candidate capabilities must be implemented by A before production wiring.
In particular, a prepared wait is not pending and a resume value is not approval.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt

from devflow.agent.nodes.dispatch import require_dispatch_position
from devflow.agent.ports import (
    HumanRuntime as HumanRuntime, WaitConsumption as WaitConsumption,
    WaitEntry as WaitEntry, WaitProtocolError as WaitProtocolError,
    WaitRequest as WaitRequest, WaitRoute as WaitRoute,
)
from devflow.agent.state.ports import GraphIdentity, WaitBinding
from devflow.agent.state.graph_recovery import HUMAN_WAIT_MARKER


class HumanState(TypedDict, total=False):
    identity: dict[str, Any]
    wait_request: dict[str, Any]
    wait_binding: dict[str, Any]
    wait_protocol_marker: str
    wait_entry: dict[str, Any]
    wait_consumption: dict[str, Any] | None
    wait_route: WaitRoute


def _identity(state: HumanState) -> GraphIdentity:
    return GraphIdentity(**state["identity"])


def _request(state: HumanState) -> WaitRequest:
    return WaitRequest(**state["wait_request"])


def wait_entry(state: HumanState) -> WaitEntry:
    raw = dict(state["wait_entry"])
    raw["binding"] = WaitBinding(**raw["binding"])
    return WaitEntry(**raw)


def wait_consumption(state: HumanState) -> WaitConsumption | None:
    raw = state.get("wait_consumption")
    if raw is None:
        return None
    return WaitConsumption(**{**raw, "binding": WaitBinding(**raw["binding"])})


def compile_human_graph(runtime: HumanRuntime) -> CompiledStateGraph[HumanState, None, HumanState, HumanState]:
    """Build a child graph inheriting its parent's durable checkpointer.

    All side-effecting runtime methods require stable-key idempotency because a
    process can stop after their commit and before the following graph write.
    """
    async def prepare(state: HumanState) -> dict[str, Any]:
        identity, request = _identity(state), _request(state)
        binding = await runtime.prepare_wait(identity, request)
        if not isinstance(binding, WaitBinding) or binding.kind != request.kind:
            raise WaitProtocolError("Prepared wait does not match request")
        return {"wait_binding": asdict(binding), "wait_consumption": None,
                "wait_protocol_marker": HUMAN_WAIT_MARKER}

    async def recheck(state: HumanState) -> dict[str, Any]:
        binding = WaitBinding(**state["wait_binding"])
        identity = _identity(state)
        entry = await runtime.recheck_wait_entry(
            identity, _request(state), binding, require_dispatch_position(identity),
        )
        if not isinstance(entry, WaitEntry) or entry.binding != binding:
            raise WaitProtocolError("Wait-entry binding changed")
        return {"wait_entry": asdict(entry)}

    async def await_human(state: HumanState) -> dict[str, Any]:
        original = wait_entry(state)
        identity = _identity(state)
        position = require_dispatch_position(identity)
        entry = await runtime.inspect_wait_entry(identity, original, position)
        if not isinstance(entry, WaitEntry) or entry.binding != original.binding or entry.dispatch_id != original.dispatch_id:
            raise WaitProtocolError("Original wait dispatch changed")
        if entry.outcome != "enter" and any(wait.binding == entry.binding for wait in position.waits):
            raise WaitProtocolError("An entered interrupt must consume its original resume")
        if entry.outcome == "withdrawn_unentered":
            return {"wait_entry": asdict(entry), "wait_consumption": None}
        value = interrupt(asdict(entry.binding))
        if not isinstance(value, dict) or set(value) != {"intent_id", "target", "kind", "payload_ref"}:
            raise WaitProtocolError("Malformed resume value")
        target = value["target"]
        if not isinstance(target, dict) or target.get("binding") != asdict(entry.binding):
            raise WaitProtocolError("Resume value targets another wait")
        consumption = WaitConsumption(entry.binding, value["intent_id"], value["kind"], value["payload_ref"])
        return {"wait_consumption": asdict(consumption)}

    async def settle(state: HumanState) -> dict[str, Any]:
        entry = wait_entry(state)
        if entry.outcome != "withdrawn_unentered" or wait_consumption(state) is not None:
            raise WaitProtocolError("Unentered settlement lacks evidence")
        await runtime.settle_unentered_wait(_identity(state), entry)
        return {}

    async def after_wait(state: HumanState) -> dict[str, Any]:
        route = await runtime.after_wait(_identity(state), _request(state), wait_consumption(state), wait_entry(state))
        if route not in {"proceed", "input_sync", "paused", "stopping", "recovery_required"}:
            raise WaitProtocolError("Invalid post-wait control route")
        return {"wait_route": route}

    graph = StateGraph(HumanState, input_schema=HumanState, output_schema=HumanState)
    graph.add_node("prepare_wait", prepare)
    graph.add_node("recheck_wait_entry", recheck)
    graph.add_node("await_human", await_human)
    graph.add_node("settle_unentered_wait", settle)
    graph.add_node("post_wait_boundary", after_wait)
    graph.add_edge(START, "prepare_wait")
    graph.add_edge("prepare_wait", "recheck_wait_entry")
    graph.add_conditional_edges("recheck_wait_entry", lambda state: wait_entry(state).outcome, {
        "enter": "await_human", "withdrawn_unentered": "settle_unentered_wait",
    })
    graph.add_conditional_edges("await_human", lambda state: wait_entry(state).outcome, {
        "enter": "post_wait_boundary", "withdrawn_unentered": "settle_unentered_wait",
    })
    graph.add_edge("settle_unentered_wait", "post_wait_boundary")
    graph.add_edge("post_wait_boundary", END)
    return graph.compile(
        name="HumanInteractionGraph",
        interrupt_after=["prepare_wait", "await_human", "settle_unentered_wait"],
    )
