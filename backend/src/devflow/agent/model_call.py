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


class ModelCallState(TypedDict, total=False):
    identity: dict[str, Any]
    model_request: dict[str, Any]
    model_step: dict[str, Any]
    model_outcome: dict[str, Any]
    model_retry_ready: bool


def compile_model_call_graph(runtime: ModelCallRuntime) -> CompiledStateGraph[ModelCallState, None, ModelCallState, ModelCallState]:
    def identity(state: ModelCallState) -> GraphIdentity:
        return GraphIdentity(**state["identity"])

    async def prepare(state: ModelCallState) -> dict[str, Any]:
        request = ModelRoleRequest(**state["model_request"])
        step = await runtime.prepare_model_step(identity(state), request)
        if not isinstance(step, PreparedModelStep) or (step.request_id, step.role) != (request.request_id, request.role):
            raise ModelGraphError("Prepared step changed its request or role")
        return {"model_step": asdict(step)}

    async def request_once(state: ModelCallState) -> dict[str, Any]:
        step = PreparedModelStep(**state["model_step"])
        outcome = await runtime.request_model_once(identity(state), step)
        if not isinstance(outcome, ModelOutcome) or outcome.model_step_id != step.model_step_id:
            raise ModelGraphError("Model result changed its step")
        return {"model_outcome": asdict(outcome), "model_retry_ready": False}

    async def retry_gate(state: ModelCallState) -> dict[str, Any]:
        outcome = ModelOutcome(**state["model_outcome"])
        if outcome.kind != "retry_wait":
            raise ModelGraphError("Retry gate requires a durable retry record")
        ready = await runtime.model_retry_ready(identity(state), PreparedModelStep(**state["model_step"]), outcome)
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

    graph = StateGraph(ModelCallState, input_schema=ModelCallState, output_schema=ModelCallState)
    graph.add_node("prepare_model_step", prepare)
    graph.add_node("request_once", request_once)
    graph.add_node("retry_gate", retry_gate)
    graph.add_node("validate_result", validate_result)
    graph.add_edge(START, "prepare_model_step")
    graph.add_edge("prepare_model_step", "request_once")
    graph.add_conditional_edges("request_once", lambda state: state["model_outcome"]["kind"], {
        "accepted": "validate_result", "retry_wait": "retry_gate",
        "stale": END, "unavailable": END, "fault": END,
    })
    graph.add_conditional_edges("retry_gate", lambda state: state["model_retry_ready"], {True: "request_once", False: "retry_gate"})
    graph.add_edge("validate_result", END)
    return graph.compile(
        name="ModelCallGraph", interrupt_before=["request_once", "retry_gate"],
        interrupt_after=["request_once", "retry_gate"],
    )
