"""Explicit state12 original-input route, with runtime-owned decision fences."""

from dataclasses import asdict
from typing import Any, TypedDict

from contracts.validation import loads
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from devflow.agent.graphs.adopted_successor_run import AdoptedSuccessorRunState
from devflow.agent.documents.agent import encode_agent_document
from devflow.agent.documents.compaction import compaction_request
from devflow.agent.documents.compaction_fallback import (
    decode_compaction_fallback_document, encode_compaction_fallback_document,
)
from devflow.agent.logical_model import preparation
from devflow.agent.nodes.model_actions import ModelCallActions
from devflow.agent.graphs.run_graph import RunState, compile_run_graph_variant
from devflow.agent.graphs.successor_run import document as successor_document
from devflow.context.documents import _bytes
from devflow.application.workspace_protection.checkpoint import CheckpointSaver
from devflow.agent.ports import AgentRuntime, ModelCallRuntime, ModelGraphError, ModelOutcome, RunGraphError
from devflow.agent.state.compaction_adopted import CompactionAdoptionRuntime
from devflow.agent.state.compaction_fallback import (
    FALLBACK_PROTOCOL, CompactionFallback, CompactionFallbackRuntime, PreparedCompactionFallback,
)
from devflow.agent.state.compaction_link import CompactionSuccessorRuntime
from devflow.agent.state.compaction_request import CompactionRuntime
from devflow.agent.state.compaction_successor import CompactionSuccessor
from devflow.agent.state.ports import GraphIdentity
from devflow.agent.state.logical_model import LOGICAL_RUN_PROTOCOL, LogicalModelRuntime, ModelLoopLimit, PreparedLogicalModel
from devflow.application.models.retry_resolution import ModelRetryResolver


FALLBACK_ROUTE_FIELDS = {"compaction_continuation_kind", "compaction_successor", "compaction_fallback"}
FALLBACK_OUTPUT_FIELDS = {"fallback_preparation", "prepared_fallback", "fallback_result_kind"}
FALLBACK_RESET_FIELDS = {"compaction_continuation_kind", "compaction_fallback", *FALLBACK_OUTPUT_FIELDS}
MODEL_FIELDS = {"model_request", "model_step", "logical_model_preparation", "logical_loop_protocol",
                "model_outcome", "model_retry_ready", "model_retry_resolution"}


class FallbackRunState(AdoptedSuccessorRunState, total=False):
    compaction_fallback_protocol: str
    compaction_continuation_kind: str | None
    compaction_fallback: dict[str, Any] | None
    fallback_preparation: dict[str, Any] | None
    prepared_fallback: dict[str, Any] | None
    fallback_result_kind: str | None


class FallbackState(TypedDict, total=False):
    identity: dict[str, Any]
    compaction_fallback: dict[str, Any]
    compaction_fallback_protocol: str
    fallback_preparation: dict[str, Any]
    prepared_fallback: dict[str, Any] | None
    fallback_result_kind: str
    model_request: dict[str, Any]
    model_step: dict[str, Any]
    logical_model_preparation: dict[str, Any]
    logical_loop_protocol: str
    model_outcome: dict[str, Any] | None
    model_retry_ready: bool
    model_retry_resolution: dict[str, Any] | None


def document(value: CompactionFallback | PreparedCompactionFallback) -> dict[str, Any]:
    result: dict[str, Any] = loads(encode_compaction_fallback_document(value))
    return result


def fallback(value: Any) -> CompactionFallback:
    result = decode_compaction_fallback_document(_bytes(value), expected_type=CompactionFallback)
    if type(result) is not CompactionFallback:
        raise ModelGraphError("Fallback state lacks its complete decision")
    return result


def prepared_fallback(value: Any) -> PreparedCompactionFallback:
    result = decode_compaction_fallback_document(_bytes(value), expected_type=PreparedCompactionFallback)
    if type(result) is not PreparedCompactionFallback:
        raise ModelGraphError("Fallback state lacks its complete preparation")
    return result


def model_fields(prepared: PreparedCompactionFallback) -> dict[str, Any]:
    return {"model_request": asdict(prepared.preparation.request), "model_step": asdict(prepared.preparation.step),
        "logical_model_preparation": asdict(prepared.preparation), "logical_loop_protocol": LOGICAL_RUN_PROTOCOL,
        "model_outcome": None, "model_retry_ready": False, "model_retry_resolution": None}


async def continuation_route(runtime: CompactionFallbackRuntime, state: dict[str, Any]) -> dict[str, Any]:
    identity = GraphIdentity(**state["identity"])
    request = compaction_request(state.get("compaction_request"))
    if (state.get("compaction_result_kind") != "accepted" or request.identity != identity
            or state.get("model_request") != asdict(request.original_request)
            or state.get("compaction_fallback_protocol") != FALLBACK_PROTOCOL):
        raise RunGraphError("Continuation requires its original accepted summary")
    selected = await runtime.load_compaction_continuation(identity, request)
    if type(selected) is CompactionSuccessor:
        if selected.compaction != request:
            raise RunGraphError("Continuation replaced its original summary")
        return {"compaction_continuation_kind": "successor", "compaction_successor": successor_document(selected),
                "compaction_fallback": None}
    if type(selected) is not CompactionFallback:
        raise RunGraphError("Continuation requires an explicit registered route")
    checked = fallback(document(selected))
    proof = checked.result
    if (not isinstance(proof.preparation, PreparedLogicalModel) or proof.outcome is None
            or proof.request != request or asdict(proof.preparation) != state.get("compaction_preparation")
            or asdict(proof.preparation.step) != state.get("compaction_step")
            or asdict(proof.outcome) != state.get("compaction_outcome")
            or (asdict(proof.retry_resolution) if proof.retry_resolution else None) != state.get("compaction_retry_resolution")):
        raise RunGraphError("Fallback replaced its original accepted result")
    return {"compaction_continuation_kind": "fallback", "compaction_successor": None,
            "compaction_fallback": document(checked)}


def fallback_output(result: dict[str, Any]) -> dict[str, Any]:
    binding = fallback(result["compaction_fallback"])
    receipt = preparation(result["fallback_preparation"])
    if (receipt.identity != binding.result.request.identity or receipt.request != binding.result.request.original_request
            or result.get("compaction_fallback_protocol") != FALLBACK_PROTOCOL):
        raise ModelGraphError("Fallback return changed its original request")
    output = {key: result[key] for key in FALLBACK_OUTPUT_FIELDS}
    if isinstance(receipt, ModelLoopLimit):
        if result.get("prepared_fallback") is not None or result.get("fallback_result_kind") != "limit" or MODEL_FIELDS & result.keys():
            raise ModelGraphError("Limited fallback retained execution state")
        return output
    prepared = prepared_fallback(result["prepared_fallback"])
    fixed = model_fields(prepared)
    dynamic = {"model_outcome", "model_retry_ready", "model_retry_resolution"}
    if (prepared.fallback != binding or prepared.preparation != receipt
            or result.get("fallback_result_kind") != "prepared"
            or any(result.get(key) != value for key, value in fixed.items() if key not in dynamic)):
        raise ModelGraphError("Fallback return replaced its original preparation")
    outcome = ModelOutcome(**result["model_outcome"])
    encode_agent_document(outcome)
    if outcome.model_step_id != receipt.step.model_step_id or outcome.kind == "retry_wait":
        raise ModelGraphError("Fallback returned an unresolved or foreign result")
    output.update({key: result[key] for key in ("model_step", "model_outcome", "logical_model_preparation",
                                               "model_retry_ready", "model_retry_resolution")})
    output["fallback_result_kind"] = "result"
    return output


def compile_fallback_child(runtime: ModelCallRuntime, fallback_runtime: CompactionFallbackRuntime,
                           resolver: ModelRetryResolver) -> CompiledStateGraph[Any, Any, Any, Any]:
    async def prepare(state: FallbackState) -> dict[str, Any]:
        binding = fallback(state["compaction_fallback"])
        identity = GraphIdentity(**state["identity"])
        if binding.result.request.identity != identity:
            raise ModelGraphError("Fallback preparation changed its identity")
        result = await fallback_runtime.prepare_fallback_step(identity, binding)
        if type(result) not in (PreparedLogicalModel, ModelLoopLimit):
            raise ModelGraphError("Fallback preparation requires a typed logical receipt")
        checked = preparation(asdict(result))
        summary = binding.result.preparation
        if (checked.identity != identity or checked.request != binding.result.request.original_request
                or checked.limits_ref != summary.limits_ref or checked.max_loops != summary.max_loops):
            raise ModelGraphError("Fallback preparation changed its original request or limits")
        output: dict[str, Any] = {"compaction_fallback_protocol": FALLBACK_PROTOCOL,
            "fallback_preparation": asdict(checked), "prepared_fallback": None, "fallback_result_kind": "limit"}
        if isinstance(checked, PreparedLogicalModel):
            prepared = prepared_fallback(document(PreparedCompactionFallback(binding, checked)))
            output.update(prepared_fallback=document(prepared), fallback_result_kind="prepared", **model_fields(prepared))
        return output

    actions = ModelCallActions(runtime, resolver)
    graph = StateGraph(FallbackState)
    graph.add_node("prepare_fallback_step", prepare)
    graph.add_node("request_once", actions.request_once)
    graph.add_node("retry_gate", actions.retry_gate)
    graph.add_node("validate_result", actions.validate_result)
    graph.add_edge(START, "prepare_fallback_step")
    graph.add_conditional_edges("prepare_fallback_step", lambda state: state["fallback_result_kind"],
                                {"prepared": "request_once", "limit": END})
    graph.add_conditional_edges("request_once", lambda state: state["model_outcome"]["kind"], {
        "accepted": "validate_result", "retry_wait": "retry_gate", "stale": END, "unavailable": END, "fault": END})
    graph.add_conditional_edges("retry_gate", lambda state: state["model_retry_resolution"]["disposition"],
                                {"wait": "retry_gate", "ready": "request_once", "superseded": END})
    graph.add_edge("validate_result", END)
    return graph.compile(name="CompactionFallbackGraph", interrupt_before=["prepare_fallback_step", "request_once", "retry_gate"],
                         interrupt_after=["request_once", "retry_gate"])


def compile_compaction_fallback_run_graph(
    runtime: AgentRuntime, saver: CheckpointSaver, *, logical_runtime: LogicalModelRuntime,
    retry_resolver: ModelRetryResolver, compaction_runtime: CompactionRuntime,
    successor_runtime: CompactionSuccessorRuntime, adoption_runtime: CompactionAdoptionRuntime,
    fallback_runtime: CompactionFallbackRuntime, max_tool_calls: int,
) -> CompiledStateGraph[RunState, None, RunState, RunState]:
    for owner, name in ((logical_runtime, "prepare_logical_model_step"), (retry_resolver, "resolve_model_retry"),
        (compaction_runtime, "load_compaction_request"), (compaction_runtime, "prepare_compaction_step"),
        (successor_runtime, "prepare_successor_step"), (adoption_runtime, "require_successor_adopted"),
        (fallback_runtime, "load_compaction_continuation"), (fallback_runtime, "prepare_fallback_step")):
        if not callable(getattr(owner, name, None)):
            raise RunGraphError("Fallback graph requires explicit runtime capabilities")
    return compile_run_graph_variant(runtime, saver, max_tool_calls=max_tool_calls, resolver=retry_resolver,
        retain_tool_control=True, logical_runtime=logical_runtime, stop_after_role=True,
        compaction_runtime=compaction_runtime, successor_runtime=successor_runtime,
        adoption_runtime=adoption_runtime, fallback_runtime=fallback_runtime)
