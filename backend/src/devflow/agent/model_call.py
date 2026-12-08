"""One-attempt model graph. Runtime owns admission, adoption, cost and retries."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from devflow.agent.decisions import DecisionError, validate_role_decision
from devflow.runtime.ports.agent import (
    ModelCallRuntime as ModelCallRuntime, ModelGraphError as ModelGraphError,
    ModelOutcome as ModelOutcome, ModelRoleRequest as ModelRoleRequest,
    PreparedModelStep as PreparedModelStep,
)
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.model_retry_resolution import ModelRetryResolution, ModelRetryResolver
from devflow.runtime.ports.logical_model import (
    LOGICAL_RUN_PROTOCOL, LogicalModelRuntime, ModelLoopLimit, PreparedLogicalModel,
)
from devflow.agent.logical_model import preparation
from devflow.agent.compaction_documents import compaction_request
from devflow.runtime.ports.compaction_request import CompactionRuntime


class ModelCallState(TypedDict, total=False):
    identity: dict[str, Any]
    model_request: dict[str, Any]
    model_step: dict[str, Any]
    model_outcome: dict[str, Any]
    model_retry_ready: bool


class ResolvedModelCallState(ModelCallState, total=False):
    model_retry_resolution: dict[str, Any] | None


class LogicalModelCallState(ResolvedModelCallState, total=False):
    logical_model_preparation: dict[str, Any]
    logical_loop_protocol: str


class CompactionModelCallState(LogicalModelCallState, total=False):
    compaction_request: dict[str, Any]


def compile_model_call_graph(runtime: ModelCallRuntime) -> CompiledStateGraph[ModelCallState, None, ModelCallState, ModelCallState]:
    return _compile_model_call_graph(runtime)


def _compile_model_call_graph(
    runtime: ModelCallRuntime, resolver: ModelRetryResolver | None = None,
    logical_runtime: LogicalModelRuntime | None = None,
    *, compaction_runtime: CompactionRuntime | None = None,
) -> CompiledStateGraph[ModelCallState, None, ModelCallState, ModelCallState]:
    def identity(state: ModelCallState) -> GraphIdentity:
        return GraphIdentity(**state["identity"])

    async def prepare(state: ModelCallState) -> dict[str, Any]:
        request = ModelRoleRequest(**state["model_request"])
        if logical_runtime is not None or compaction_runtime is not None:
            binding = None
            if compaction_runtime is not None:
                binding = compaction_request(state.get("compaction_request"))
                if binding.identity != identity(state) or binding.summary_request != request:
                    raise ModelGraphError("Compactor preparation changed its original request")
                result = await compaction_runtime.prepare_compaction_step(identity(state), binding)
            else:
                assert logical_runtime is not None
                result = await logical_runtime.prepare_logical_model_step(identity(state), request)
            if not isinstance(result, (PreparedLogicalModel, ModelLoopLimit)):
                raise ModelGraphError("Logical preparation requires a typed receipt")
            checked = preparation(asdict(result))
            if checked.identity != identity(state) or checked.request != request:
                raise ModelGraphError("Logical preparation changed its request or identity")
            if (binding is not None and isinstance(checked, PreparedLogicalModel)
                    and (checked.step.input_ref, checked.step.input_sha256)
                    != (binding.context_ref.artifact_id, binding.context_ref.sha256)):
                raise ModelGraphError("Compactor preparation replaced its registered input")
            return {"logical_model_preparation": asdict(checked),
                    "logical_loop_protocol": LOGICAL_RUN_PROTOCOL,
                    "model_step": asdict(checked.step) if isinstance(checked, PreparedLogicalModel) else None,
                    "model_outcome": None, "model_retry_ready": False,
                    "model_retry_resolution": None}
        step = await runtime.prepare_model_step(identity(state), request)
        if not isinstance(step, PreparedModelStep) or (step.request_id, step.role) != (request.request_id, request.role):
            raise ModelGraphError("Prepared step changed its request or role")
        prepared: dict[str, Any] = {"model_step": asdict(step)}
        if resolver is not None:
            prepared["model_retry_resolution"] = None
        return prepared

    async def request_once(state: ModelCallState) -> dict[str, Any]:
        step = PreparedModelStep(**state["model_step"])
        outcome = await runtime.request_model_once(identity(state), step)
        if not isinstance(outcome, ModelOutcome) or outcome.model_step_id != step.model_step_id:
            raise ModelGraphError("Model result changed its step")
        return {"model_outcome": asdict(outcome), "model_retry_ready": False}

    async def retry_gate(state: ModelCallState) -> dict[str, Any]:
        outcome = ModelOutcome(**state["model_outcome"])
        step = PreparedModelStep(**state["model_step"])
        if outcome.kind != "retry_wait" or outcome.model_step_id != step.model_step_id:
            raise ModelGraphError("Retry gate requires a durable retry record")
        if resolver is not None:
            resolution = await resolver.resolve_model_retry(identity(state), step, outcome)
            if (not isinstance(resolution, ModelRetryResolution)
                    or resolution.identity != identity(state) or resolution.step != step
                    or resolution.original_outcome != outcome):
                raise ModelGraphError("Retry resolution changed its original binding")
            update: dict[str, Any] = {"model_retry_resolution": asdict(resolution)}
            if resolution.disposition == "superseded":
                update["model_outcome"] = asdict(ModelOutcome(
                    step.model_step_id, "stale", outcome.attempt_id,
                    error_code="MODEL_RETRY_SUPERSEDED",
                ))
            return update
        ready = await runtime.model_retry_ready(identity(state), step, outcome)
        if type(ready) is not bool:
            raise ModelGraphError("Invalid retry readiness")
        return {"model_retry_ready": ready}

    async def validate_result(state: ModelCallState) -> dict[str, Any]:
        step, outcome = PreparedModelStep(**state["model_step"]), ModelOutcome(**state["model_outcome"])
        decision = await runtime.load_role_decision(identity(state), outcome)
        current = await runtime.current_decision_basis(identity(state), step)
        try:
            validate_role_decision(step.role, decision, current)
        except DecisionError as error:
            if error.code != "STALE_DECISION_BASIS":
                raise
            return {"model_outcome": asdict(ModelOutcome(
                step.model_step_id, "stale", outcome.attempt_id,
                error_code="STALE_DECISION_BASIS",
            ))}
        if (
            current.run_id != identity(state).run_id
            or current.execution_epoch != identity(state).execution_epoch
            or decision.source.model_step_id != step.model_step_id
            or decision.source.attempt_id != outcome.attempt_id
            or decision.source.response_ref != outcome.response_ref
        ):
            raise ModelGraphError("Decision does not belong to the adopted model attempt")
        return {}

    schema = (CompactionModelCallState if compaction_runtime is not None else LogicalModelCallState
              if logical_runtime is not None else ResolvedModelCallState if resolver is not None else ModelCallState)
    graph = StateGraph(schema, input_schema=schema, output_schema=schema)
    if compaction_runtime is not None:
        graph.add_node("prepare_model_step", prepare, input_schema=CompactionModelCallState)
    else:
        graph.add_node("prepare_model_step", prepare)
    graph.add_node("request_once", request_once)
    graph.add_node("retry_gate", retry_gate)
    graph.add_node("validate_result", validate_result)
    graph.add_edge(START, "prepare_model_step")
    if logical_runtime is None and compaction_runtime is None:
        graph.add_edge("prepare_model_step", "request_once")
    else:
        graph.add_conditional_edges("prepare_model_step", lambda state: isinstance(
            preparation(state["logical_model_preparation"]), PreparedLogicalModel), {True: "request_once", False: END})
    graph.add_conditional_edges("request_once", lambda state: state["model_outcome"]["kind"], {
        "accepted": END if compaction_runtime is not None else "validate_result", "retry_wait": "retry_gate",
        "stale": END, "unavailable": END, "fault": END,
    })
    if resolver is None:
        graph.add_conditional_edges("retry_gate", lambda state: state["model_retry_ready"], {True: "request_once", False: "retry_gate"})
    else:
        graph.add_conditional_edges("retry_gate", lambda state: state["model_retry_resolution"]["disposition"], {
            "wait": "retry_gate", "ready": "request_once", "superseded": END,
        })
    graph.add_edge("validate_result", END)
    return graph.compile(
        name="ModelCallGraph", interrupt_before=["request_once", "retry_gate"] + (["prepare_model_step"] if compaction_runtime is not None else []),
        interrupt_after=["request_once", "retry_gate"],
    )
