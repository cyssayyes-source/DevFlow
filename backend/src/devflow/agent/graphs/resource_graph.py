"""Bounded, opt-in child graph; no production RunGraph selects this candidate."""

from copy import deepcopy
from dataclasses import asdict
from typing import Any, TypedDict, cast

from contracts.tools_v2 import validate_tool_fact
from contracts.validation import ContractError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from devflow.agent.nodes.dispatch import require_dispatch_position
from devflow.agent.state.ports import GraphIdentity
from devflow.agent.state.resource import (
    RESOURCE_GRAPH_PROTOCOL, RESOURCE_GRAPH_VERSION, RESOURCE_STATE_VERSION,
    ResourceBoundary, ResourceDecision, ResourceGraphError,
    ResourceGraphRuntime, ResourceOperation, ResourceOperationResult,
)
from devflow.tools.types import ArtifactRef, ManagedProcessRef, ReservedInvocation


class ResourceState(TypedDict, total=False):
    identity: dict[str, Any]
    resource_boundary: dict[str, Any]
    resource_protocol: str
    resource_decision: dict[str, Any] | None
    resource_operation: dict[str, Any] | None
    resource_result: dict[str, Any] | None
    resource_route: str


def _require(value: bool) -> None:
    if not value:
        raise ResourceGraphError("Original resource graph binding is invalid")


def _object(value: Any, fields: set[str]) -> dict[str, Any]:
    _require(type(value) is dict and set(value) == fields)
    return cast(dict[str, Any], value)


def _artifact(value: Any) -> ArtifactRef:
    validate_tool_fact("ArtifactRef", value)
    _require(value["classification"] == "restricted_raw" and type(value["size_bytes"]) is int)
    return cast(ArtifactRef, deepcopy(value))


def _boundary(value: Any) -> ResourceBoundary:
    raw = _object(value, {"identity", "process", "launch_result_ref"})
    identity = GraphIdentity(**raw["identity"])
    _require(identity.graph_version == RESOURCE_GRAPH_VERSION
             and identity.state_schema_version == RESOURCE_STATE_VERSION)
    validate_tool_fact("ManagedProcessRef", raw["process"])
    process = cast(ManagedProcessRef, deepcopy(raw["process"]))
    _require(type(process["execution_epoch"]) is int and process["run_id"] == identity.run_id
             and process["execution_epoch"] == identity.execution_epoch)
    _artifact(process["identity_ref"])
    return ResourceBoundary(identity, process, _artifact(raw["launch_result_ref"]))


def decode_operation(value: Any) -> ResourceOperation:
    raw = _object(value, {"boundary", "sequence", "operation_id", "operation", "invocation", "receipt_ref"})
    boundary = _boundary(raw["boundary"])
    _require(type(raw["sequence"]) is int and 1 <= raw["sequence"] <= 1025
             and type(raw["operation_id"]) is str and bool(raw["operation_id"].strip())
             and len(raw["operation_id"]) <= 256 and raw["operation"] in {"query", "terminate"})
    validate_tool_fact("ReservedInvocation", raw["invocation"])
    invocation = cast(ReservedInvocation, deepcopy(raw["invocation"]))
    _require(type(invocation["execution_epoch"]) is int
             and invocation["run_id"] == boundary.identity.run_id
             and invocation["execution_epoch"] == boundary.identity.execution_epoch
             and invocation["workspace_id"] == boundary.process["workspace_id"]
             and invocation["call_id"] != boundary.process["launch_call_id"])
    _require(type(invocation["tool"]["version"]) is int
             and all(type(value) is int for value in invocation["limits"].values()))
    _artifact(invocation["arguments_ref"])
    _require(invocation["arguments_hash"] == invocation["arguments_ref"]["sha256"])
    _artifact(invocation["execution_workspace_ref"])
    _artifact(invocation["reservation_ref"])
    return ResourceOperation(boundary, raw["sequence"], raw["operation_id"], raw["operation"],
                             invocation, _artifact(raw["receipt_ref"]))


def decode_result(value: Any) -> ResourceOperationResult:
    raw = _object(value, {"operation", "status", "result_ref"})
    _require(raw["status"] in {"observed", "unknown"})
    return ResourceOperationResult(decode_operation(raw["operation"]), raw["status"], _artifact(raw["result_ref"]))


def decode_decision(value: Any) -> ResourceDecision:
    raw = _object(value, {"boundary", "decision_ref", "disposition", "operation", "settlement_ref"})
    disposition = raw["disposition"]
    _require(disposition in {"wait", "query", "terminate", "settled", "unknown"})
    operation = decode_operation(raw["operation"]) if raw["operation"] is not None else None
    settlement = _artifact(raw["settlement_ref"]) if raw["settlement_ref"] is not None else None
    boundary = _boundary(raw["boundary"])
    _require((operation is not None) == (disposition in {"query", "terminate"})
             and (settlement is not None) == (disposition == "settled"))
    if operation is not None:
        _require(operation.boundary == boundary and operation.operation == disposition)
    return ResourceDecision(boundary, _artifact(raw["decision_ref"]), disposition, operation, settlement)


def decode_state(state: ResourceState) -> tuple[ResourceBoundary, ResourceOperationResult | None]:
    try:
        _require(state["resource_protocol"] == RESOURCE_GRAPH_PROTOCOL)
        boundary = _boundary(state["resource_boundary"])
        _require(asdict(boundary.identity) == state["identity"])
        result = decode_result(state["resource_result"]) if state.get("resource_result") is not None else None
        if result is not None:
            _require(result.operation.boundary == boundary)
        return boundary, result
    except (ContractError, TypeError, KeyError, ValueError) as error:
        if isinstance(error, ResourceGraphError):
            raise
        raise ResourceGraphError("Malformed original resource graph state") from None


def compile_resource_graph(runtime: ResourceGraphRuntime, *, max_operations: int) -> CompiledStateGraph[ResourceState, None, ResourceState, ResourceState]:
    """Return only after explicit settlement; unknown remains parked forever.

    Parent integration must be a new explicitly selected graph/state version.
    This child inherits the original parent's saver. Its static boundaries keep
    inspection, one management operation and settlement in separate dispatches.
    Runtime must implement receipts against require_dispatch_position(), not
    treat this plain state or an in-memory boolean as execution authority.
    """
    if type(max_operations) is not int or not 1 <= max_operations <= 1024:
        raise ValueError("Resource operation limit must be between 1 and 1024")

    async def inspect(state: ResourceState) -> dict[str, Any]:
        boundary, previous = decode_state(state)
        if previous is not None and previous.status == "unknown":
            return {"resource_route": "blocked"}
        position = require_dispatch_position(boundary.identity)
        value = await runtime.inspect_resource(deepcopy(boundary), deepcopy(previous), position)
        _require(type(value) is ResourceDecision)
        decision = decode_decision(asdict(value))
        _require(decision.boundary == boundary)
        operation = decision.operation
        if operation is not None:
            sequence = previous.operation.sequence if previous is not None else 0
            _require(operation.sequence == sequence + 1)
            if previous is not None:
                _require(operation.operation_id != previous.operation.operation_id
                         and operation.invocation["call_id"] != previous.operation.invocation["call_id"])
            route = "execute" if operation.sequence <= max_operations else "blocked"
        else:
            route = {"wait": "wait", "settled": "settled", "unknown": "blocked"}[decision.disposition]
        return {"resource_decision": asdict(decision),
                "resource_operation": asdict(operation) if operation else None, "resource_route": route}

    async def execute(state: ResourceState) -> dict[str, Any]:
        boundary, previous = decode_state(state)
        decision = decode_decision(state["resource_decision"])
        operation = decode_operation(state["resource_operation"])
        _require(decision.boundary == boundary and decision.operation == operation
                 and operation.boundary == boundary and state["resource_route"] == "execute"
                 and operation.sequence <= max_operations
                 and operation.sequence == (previous.operation.sequence + 1 if previous else 1)
                 and (previous is None or previous.status == "observed"))
        value = await runtime.execute_resource_once(deepcopy(operation), require_dispatch_position(boundary.identity))
        _require(type(value) is ResourceOperationResult)
        result = decode_result(asdict(value))
        _require(result.operation == operation)
        return {"resource_result": asdict(result), "resource_route": "blocked" if result.status == "unknown" else "wait"}

    def settled(state: ResourceState) -> dict[str, Any]:
        boundary, previous = decode_state(state)
        decision = decode_decision(state["resource_decision"])
        _require(decision.boundary == boundary and decision.disposition == "settled"
                 and decision.settlement_ref is not None and state["resource_route"] == "settled"
                 and (previous is None or previous.status == "observed"))
        return {"resource_route": "input_sync"}

    def blocked(state: ResourceState) -> dict[str, Any]:
        boundary, previous = decode_state(state)
        decision = decode_decision(state["resource_decision"])
        _require(decision.boundary == boundary and state["resource_route"] == "blocked")
        _require(decision.disposition == "unknown"
                 or previous is not None and previous.status == "unknown"
                 or decision.operation is not None and decision.operation.sequence > max_operations)
        return {}

    graph = StateGraph(ResourceState, input_schema=ResourceState, output_schema=ResourceState)
    graph.add_node("inspect_resource", inspect)
    graph.add_node("execute_resource_once", execute)
    graph.add_node("resource_settled", settled)
    graph.add_node("resource_blocked", blocked)
    graph.add_edge(START, "inspect_resource")
    graph.add_conditional_edges("inspect_resource", lambda state: state["resource_route"], {
        "wait": "inspect_resource", "execute": "execute_resource_once",
        "settled": "resource_settled", "blocked": "resource_blocked",
    })
    graph.add_conditional_edges("execute_resource_once", lambda state: state["resource_route"], {
        "wait": "inspect_resource", "blocked": "resource_blocked",
    })
    graph.add_edge("resource_blocked", "resource_blocked")
    graph.add_edge("resource_settled", END)
    return graph.compile(name="ResourceGraphCandidate", interrupt_before=[
        "inspect_resource", "execute_resource_once", "resource_settled", "resource_blocked"],
        interrupt_after=["execute_resource_once"])
