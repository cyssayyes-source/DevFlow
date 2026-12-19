"""Explicit state11 execution after the original successor adoption check."""

from dataclasses import asdict
from collections.abc import Awaitable
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from devflow.agent.documents.agent import encode_agent_document
from devflow.agent.logical_model import preparation
from devflow.agent.nodes.model_actions import ModelCallActions
from devflow.agent.graphs.run_graph import RunState, compile_run_graph_variant
from devflow.agent.graphs.successor_run import (
    SUCCESSOR_OUTPUT_FIELDS, SuccessorPreparation, SuccessorRunState, SuccessorState,
    prepared_link, successor,
)
from devflow.application.workspace_protection.checkpoint import CheckpointSaver
from devflow.agent.ports import AgentRuntime, ModelCallRuntime, ModelGraphError, ModelOutcome, RunGraphError
from devflow.agent.state.compaction_adopted import ADOPTED_PROTOCOL, CompactionAdoptionRuntime
from devflow.agent.state.compaction_link import CompactionSuccessorRuntime
from devflow.agent.state.compaction_request import CompactionRuntime
from devflow.agent.state.ports import GraphIdentity
from devflow.agent.state.logical_model import LOGICAL_RUN_PROTOCOL, LogicalModelRuntime, ModelLoopLimit
from devflow.application.models.retry_resolution import ModelRetryResolver


class AdoptedSuccessorRunState(SuccessorRunState, total=False):
    compaction_adopted_protocol: str


class AdoptedSuccessorState(SuccessorState, total=False):
    compaction_adopted_protocol: str
    model_request: dict[str, Any]
    model_step: dict[str, Any]
    logical_model_preparation: dict[str, Any]
    logical_loop_protocol: str
    model_outcome: dict[str, Any] | None
    model_retry_ready: bool
    model_retry_resolution: dict[str, Any] | None


def adopted_model_fields(value: Any) -> dict[str, Any]:
    link = prepared_link(value)
    return {"compaction_adopted_protocol": ADOPTED_PROTOCOL,
            "model_request": asdict(link.successor.request), "model_step": asdict(link.preparation.step),
            "logical_model_preparation": asdict(link.preparation), "logical_loop_protocol": LOGICAL_RUN_PROTOCOL,
            "model_outcome": None, "model_retry_ready": False, "model_retry_resolution": None}


def successor_output(result: dict[str, Any]) -> dict[str, Any]:
    """Return the successor result without replacing the ordinary root request."""
    binding = successor(result["compaction_successor"])
    receipt = preparation(result["successor_preparation"])
    output = {key: result[key] for key in SUCCESSOR_OUTPUT_FIELDS}
    if isinstance(receipt, ModelLoopLimit):
        if (result.get("compaction_link") is not None or result.get("successor_result_kind") != "limit"
                or any(key in result for key in adopted_model_fields_keys())):
            raise ModelGraphError("Limited successor retained execution state")
        return output
    link = prepared_link(result["compaction_link"])
    if (link.successor != binding or link.preparation != receipt
            or result.get("successor_result_kind") != "prepared"):
        raise ModelGraphError("Successor return replaced its prepared link")
    fixed = adopted_model_fields(result["compaction_link"])
    dynamic = {"model_outcome", "model_retry_ready", "model_retry_resolution"}
    if any(result.get(key) != value for key, value in fixed.items() if key not in dynamic):
        raise ModelGraphError("Successor return replaced its original prepared model")
    outcome = ModelOutcome(**result["model_outcome"])
    encode_agent_document(outcome)
    if outcome.model_step_id != receipt.step.model_step_id or outcome.kind == "retry_wait":
        raise ModelGraphError("Successor returned an unresolved or foreign model result")
    output.update({key: result[key] for key in (
        "model_step", "model_outcome", "logical_model_preparation", "model_retry_ready", "model_retry_resolution")})
    output["successor_result_kind"] = "result"
    return output


def adopted_model_fields_keys() -> set[str]:
    return {"compaction_adopted_protocol", "model_request", "model_step", "logical_model_preparation",
            "logical_loop_protocol", "model_outcome", "model_retry_ready", "model_retry_resolution"}


def compile_adopted_successor_child(
    runtime: ModelCallRuntime, successor_runtime: CompactionSuccessorRuntime,
    adoption_runtime: CompactionAdoptionRuntime, resolver: ModelRetryResolver,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    async def adoption_gate(state: AdoptedSuccessorState) -> dict[str, Any]:
        link = prepared_link(state["compaction_link"])
        identity = GraphIdentity(**state["identity"])
        if (link.successor != successor(state["compaction_successor"])
                or link.preparation.identity != identity
                or asdict(link.preparation) != state["successor_preparation"]
                or state.get("successor_result_kind") != "prepared"):
            raise ModelGraphError("Adoption gate changed its original prepared link")
        checked: Awaitable[object] = adoption_runtime.require_successor_adopted(identity, link)
        result = await checked
        if result is not None:
            raise ModelGraphError("Adoption check must return only after verified acceptance")
        return adopted_model_fields(state["compaction_link"])

    actions = ModelCallActions(runtime, resolver)
    graph = StateGraph(AdoptedSuccessorState)
    graph.add_node("prepare_successor_step", SuccessorPreparation(successor_runtime).prepare)
    graph.add_node("successor_adoption_gate", adoption_gate)
    graph.add_node("request_once", actions.request_once)
    graph.add_node("retry_gate", actions.retry_gate)
    graph.add_node("validate_result", actions.validate_result)
    graph.add_edge(START, "prepare_successor_step")
    graph.add_conditional_edges("prepare_successor_step", lambda state: state["successor_result_kind"],
                                {"prepared": "successor_adoption_gate", "limit": END})
    graph.add_edge("successor_adoption_gate", "request_once")
    graph.add_conditional_edges("request_once", lambda state: state["model_outcome"]["kind"], {
        "accepted": "validate_result", "retry_wait": "retry_gate", "stale": END, "unavailable": END, "fault": END,
    })
    graph.add_conditional_edges("retry_gate", lambda state: state["model_retry_resolution"]["disposition"], {
        "wait": "retry_gate", "ready": "request_once", "superseded": END,
    })
    graph.add_edge("validate_result", END)
    return graph.compile(name="AdoptedCompactionSuccessorGraph",
        interrupt_before=["prepare_successor_step", "successor_adoption_gate", "request_once", "retry_gate"],
        interrupt_after=["request_once", "retry_gate"])


def compile_compaction_adopted_run_graph(
    runtime: AgentRuntime, saver: CheckpointSaver, *, logical_runtime: LogicalModelRuntime,
    retry_resolver: ModelRetryResolver, compaction_runtime: CompactionRuntime,
    successor_runtime: CompactionSuccessorRuntime, adoption_runtime: CompactionAdoptionRuntime,
    max_tool_calls: int,
) -> CompiledStateGraph[RunState, None, RunState, RunState]:
    for owner, name in ((logical_runtime, "prepare_logical_model_step"), (retry_resolver, "resolve_model_retry"),
                        (compaction_runtime, "load_compaction_request"), (compaction_runtime, "prepare_compaction_step"),
                        (successor_runtime, "load_compaction_successor"), (successor_runtime, "prepare_successor_step"),
                        (adoption_runtime, "require_successor_adopted")):
        if not callable(getattr(owner, name, None)):
            raise RunGraphError("Adopted successor graph requires explicit runtime capabilities")
    return compile_run_graph_variant(runtime, saver, max_tool_calls=max_tool_calls, resolver=retry_resolver,
        retain_tool_control=True, logical_runtime=logical_runtime, stop_after_role=True,
        compaction_runtime=compaction_runtime, successor_runtime=successor_runtime, adoption_runtime=adoption_runtime)
