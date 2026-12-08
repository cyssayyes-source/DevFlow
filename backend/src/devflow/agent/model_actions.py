"""Shared model actions for graphs with an already prepared model step."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, TypedDict

from devflow.agent.decisions import DecisionError, validate_role_decision
from devflow.runtime.ports.agent import (
    ModelCallRuntime, ModelGraphError, ModelOutcome, PreparedModelStep,
)
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.model_retry_resolution import ModelRetryResolution, ModelRetryResolver


class ModelCallState(TypedDict, total=False):
    identity: dict[str, Any]
    model_request: dict[str, Any]
    model_step: dict[str, Any]
    model_outcome: dict[str, Any]
    model_retry_ready: bool


class ModelCallActions:
    def __init__(self, runtime: ModelCallRuntime, resolver: ModelRetryResolver | None = None) -> None:
        self._runtime = runtime
        self._resolver = resolver

    @staticmethod
    def _identity(state: ModelCallState) -> GraphIdentity:
        return GraphIdentity(**state["identity"])

    async def request_once(self, state: ModelCallState) -> dict[str, Any]:
        step = PreparedModelStep(**state["model_step"])
        outcome = await self._runtime.request_model_once(self._identity(state), step)
        if not isinstance(outcome, ModelOutcome) or outcome.model_step_id != step.model_step_id:
            raise ModelGraphError("Model result changed its step")
        return {"model_outcome": asdict(outcome), "model_retry_ready": False}

    async def retry_gate(self, state: ModelCallState) -> dict[str, Any]:
        outcome = ModelOutcome(**state["model_outcome"])
        step = PreparedModelStep(**state["model_step"])
        if outcome.kind != "retry_wait" or outcome.model_step_id != step.model_step_id:
            raise ModelGraphError("Retry gate requires a durable retry record")
        if self._resolver is not None:
            resolution = await self._resolver.resolve_model_retry(self._identity(state), step, outcome)
            if (not isinstance(resolution, ModelRetryResolution)
                    or resolution.identity != self._identity(state) or resolution.step != step
                    or resolution.original_outcome != outcome):
                raise ModelGraphError("Retry resolution changed its original binding")
            update: dict[str, Any] = {"model_retry_resolution": asdict(resolution)}
            if resolution.disposition == "superseded":
                update["model_outcome"] = asdict(ModelOutcome(
                    step.model_step_id, "stale", outcome.attempt_id,
                    error_code="MODEL_RETRY_SUPERSEDED",
                ))
            return update
        ready = await self._runtime.model_retry_ready(self._identity(state), step, outcome)
        if type(ready) is not bool:
            raise ModelGraphError("Invalid retry readiness")
        return {"model_retry_ready": ready}

    async def validate_result(self, state: ModelCallState) -> dict[str, Any]:
        step, outcome = PreparedModelStep(**state["model_step"]), ModelOutcome(**state["model_outcome"])
        decision = await self._runtime.load_role_decision(self._identity(state), outcome)
        current = await self._runtime.current_decision_basis(self._identity(state), step)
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
            current.run_id != self._identity(state).run_id
            or current.execution_epoch != self._identity(state).execution_epoch
            or decision.source.model_step_id != step.model_step_id
            or decision.source.attempt_id != outcome.attempt_id
            or decision.source.response_ref != outcome.response_ref
        ):
            raise ModelGraphError("Decision does not belong to the adopted model attempt")
        return {}
