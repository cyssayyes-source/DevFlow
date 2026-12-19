"""Candidate Plan-and-Execute/ReAct composition over narrow runtime capabilities.

No business store, model SDK or tool executor is acquired by this module. A must
implement the capabilities and publish the boundary before enabling this graph.
"""

from __future__ import annotations

from dataclasses import asdict
import hashlib
from typing import Any, cast

from langgraph.graph import START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.checkpoint.base import BaseCheckpointSaver

from devflow.agent.decisions import (
    AcceptStep, ContinueStep, DecisionError, FinalReport,
    LoopEvent, PlanProposal, QuestionProposal, ReplanDecision, ReplanRequest,
    StepCandidate, ToolDecision, loop_limits_reached, record_loop_event,
    validate_plan, validate_role_decision,
)
from devflow.agent.nodes.human import WaitRequest, compile_human_graph
from devflow.agent.nodes.model_call import (
    CompactionModelCallState, ModelOutcome, ModelRoleRequest,
    PreparedModelStep, compile_model_call_graph,
)
from devflow.agent.nodes.tool_cycle import ToolCycleState, compile_tool_cycle_graph
from devflow.agent.logical_model import preparation
from devflow.application.workspace_protection.checkpoint import CheckpointSaver
from devflow.agent.ports import (
    AcceptanceEvidence as AcceptanceEvidence, AgentRuntime as AgentRuntime,
    ObservationProgress as ObservationProgress, PlanSnapshot as PlanSnapshot,
    RunGraphError as RunGraphError,
)
from devflow.context.ports import Role
from devflow.agent.state.controlled_run import CONTROLLED_RUN_PROTOCOL
from devflow.agent.state.ports import GraphIdentity
from devflow.application.models.retry_resolution import ModelRetryResolver
from devflow.agent.state.logical_model import (
    LOGICAL_RUN_PROTOCOL, LogicalModelRuntime, ModelLoopLimit,
)
from devflow.agent.state.tool_control import TOOL_CONTROL_PROTOCOL
from devflow.agent.state.role_preparation import ROLE_PREPARATION_PROTOCOL
from devflow.agent.state.compaction_boundary import COMPACTION_PROTOCOL
from devflow.agent.state.compaction_request import CompactionRequest, CompactionRuntime
from devflow.agent.state.compaction_link import CompactionSuccessorRuntime
from devflow.agent.state.compaction_adopted import ADOPTED_PROTOCOL, CompactionAdoptionRuntime
from devflow.agent.state.compaction_fallback import FALLBACK_PROTOCOL, CompactionFallbackRuntime
from devflow.agent.documents.compaction import COMPACTION_OUTPUTS, COMPACTION_RESET_FIELDS, compaction_request
from devflow.agent.documents.agent import encode_agent_document


class RunState(ToolCycleState, total=False):
    model_request: dict[str, Any]
    model_step: dict[str, Any]
    model_outcome: dict[str, Any]
    model_retry_ready: bool
    input_cursor: dict[str, int]
    input_batch: dict[str, Any]
    boundary_kind: str
    continuation_id: str
    completion: str | None
    trigger_ref: str
    step_id: str | None
    role: Role
    route: str
    control_reason: str
    loop_limits: list[str]


class ResolvedRetryRunState(RunState, total=False):
    model_retry_resolution: dict[str, Any] | None


class RetainedToolRunState(RunState, total=False):
    tool_control_protocol: str


class ControlledRunState(ResolvedRetryRunState, total=False):
    tool_control_protocol: str
    controlled_run_protocol: str


class LogicalRunState(ControlledRunState, total=False):
    logical_model_preparation: dict[str, Any] | None
    logical_loop_protocol: str


class RolePreparationRunState(LogicalRunState, total=False):
    role_preparation_protocol: str


class CompactionRunState(RolePreparationRunState, total=False):
    compaction_protocol: str
    compaction_request: dict[str, Any] | None
    compaction_route_kind: str | None
    compaction_result_kind: str | None
    compaction_preparation: dict[str, Any] | None
    compaction_step: dict[str, Any] | None
    compaction_outcome: dict[str, Any] | None
    compaction_retry_resolution: dict[str, Any] | None
    compaction_retry_ready: bool


def select_ready_step(snapshot: PlanSnapshot) -> str | None:
    """Select one required step or its dependency, in stable topological order."""
    plan = snapshot.plan
    if plan is None:
        raise RunGraphError("Cannot select a step without a plan")
    ordered = validate_plan(plan, snapshot.requirements, snapshot.current_basis)
    steps = {step.step_id: step for step in plan.steps}
    accepted = snapshot.accepted_step_ids
    if not isinstance(accepted, frozenset) or not accepted <= steps.keys():
        raise RunGraphError("Accepted steps do not belong to this plan")
    if any(not set(steps[step_id].depends_on) <= accepted for step_id in accepted):
        raise RunGraphError("Accepted step has an unaccepted dependency")
    required = {step.step_id for step in plan.steps if step.required}
    pending = list(required)
    while pending:
        for dependency in steps[pending.pop()].depends_on:
            if dependency not in required:
                required.add(dependency)
                pending.append(dependency)
    return next((step_id for step_id in ordered if step_id in required and step_id not in accepted and set(steps[step_id].depends_on) <= accepted), None)


def compile_run_graph(runtime: AgentRuntime, saver: CheckpointSaver, *, max_tool_calls: int) -> CompiledStateGraph[RunState, None, RunState, RunState]:
    return compile_run_graph_variant(runtime, saver, max_tool_calls=max_tool_calls)


def compile_tool_control_run_graph(runtime: AgentRuntime, saver: CheckpointSaver, *,
                                   max_tool_calls: int) -> CompiledStateGraph[RunState, None, RunState, RunState]:
    """Candidate version 4 retains the original group through approval control."""
    return compile_run_graph_variant(runtime, saver, max_tool_calls=max_tool_calls, retain_tool_control=True)


def compile_retry_resolution_run_graph(
    runtime: AgentRuntime, saver: CheckpointSaver, *,
    retry_resolver: ModelRetryResolver, max_tool_calls: int,
) -> CompiledStateGraph[RunState, None, RunState, RunState]:
    """Candidate version 4 state; requires explicit runtime retry decisions."""
    if not callable(getattr(retry_resolver, "resolve_model_retry", None)):
        raise RunGraphError("Candidate graph requires a retry resolver")
    return compile_run_graph_variant(runtime, saver, max_tool_calls=max_tool_calls, resolver=retry_resolver)


def compile_controlled_run_graph(
    runtime: AgentRuntime, saver: CheckpointSaver, *,
    retry_resolver: ModelRetryResolver, max_tool_calls: int,
) -> CompiledStateGraph[RunState, None, RunState, RunState]:
    """Candidate version 5 combines explicit retries and retained approvals."""
    if not callable(getattr(retry_resolver, "resolve_model_retry", None)):
        raise RunGraphError("Controlled graph requires a retry resolver")
    return compile_run_graph_variant(runtime, saver, max_tool_calls=max_tool_calls,
                              resolver=retry_resolver, retain_tool_control=True)


def compile_run_graph_variant(
    runtime: AgentRuntime, saver: CheckpointSaver, *, max_tool_calls: int,
    resolver: ModelRetryResolver | None = None,
    retain_tool_control: bool = False,
    logical_runtime: LogicalModelRuntime | None = None,
    stop_after_role: bool = False,
    compaction_runtime: CompactionRuntime | None = None,
    successor_runtime: CompactionSuccessorRuntime | None = None,
    adoption_runtime: CompactionAdoptionRuntime | None = None,
    fallback_runtime: CompactionFallbackRuntime | None = None,
) -> CompiledStateGraph[RunState, None, RunState, RunState]:
    if stop_after_role and logical_runtime is None:
        raise RunGraphError("Role preparation boundary requires the logical graph")
    if compaction_runtime is not None and (not stop_after_role or logical_runtime is None or resolver is None):
        raise RunGraphError("Compaction requires explicit role, logical and retry boundaries")
    if successor_runtime is not None and compaction_runtime is None:
        raise RunGraphError("Successor requires the explicit compactor branch")
    if adoption_runtime is not None and successor_runtime is None:
        raise RunGraphError("Adoption requires the explicit successor branch")
    if fallback_runtime is not None and adoption_runtime is None:
        raise RunGraphError("Fallback requires explicit adopted-successor composition")
    fallback_child = None
    if fallback_runtime is not None:
        from devflow.agent.graphs.fallback_run import compile_fallback_child
        assert resolver is not None
        fallback_child = compile_fallback_child(runtime, fallback_runtime, resolver)
    successor_child = None
    if successor_runtime is not None:
        from devflow.agent.graphs.successor_run import compile_successor_child
        if adoption_runtime is None:
            successor_child = compile_successor_child(successor_runtime)
        else:
            from devflow.agent.graphs.adopted_successor_run import compile_adopted_successor_child
            assert resolver is not None
            successor_child = compile_adopted_successor_child(runtime, successor_runtime, adoption_runtime, resolver)
    controlled = resolver is not None and retain_tool_control
    model = compile_model_call_graph(runtime, resolver, logical_runtime)
    compactor = (compile_model_call_graph(runtime, resolver, compaction_runtime=compaction_runtime)
                 if compaction_runtime is not None else None)
    tools = compile_tool_cycle_graph(runtime, max_calls=max_tool_calls, retain_control=retain_tool_control)
    human = compile_human_graph(runtime)

    def identity(state: RunState) -> GraphIdentity:
        return GraphIdentity(**state["identity"])

    async def count(state: RunState, *events: LoopEvent) -> frozenset[str]:
        if logical_runtime is not None:
            return frozenset()
        previous, policy = await runtime.loop_snapshot(identity(state))
        if previous.run_id != identity(state).run_id:
            raise RunGraphError("Loop counters belong to another Run")
        updates = []
        limits: frozenset[str] = frozenset()
        rejected = False
        # Preflight before effects. If the branch exhausts the budget, retain
        # the valid prefix for the actor call already made, then return control.
        # A crash between CAS operations reuses the same immutable event IDs.
        for event in events:
            try:
                update = record_loop_event(previous, event, policy)
            except DecisionError as error:
                if error.code != "LOOP_LIMIT_EXCEEDED":
                    raise
                rejected = True
                break
            updates.append((previous, update))
            previous = update.state
            limits |= update.limits_reached
        for previous, update in updates:
            await runtime.persist_loop_update(identity(state), previous, update)
        if rejected:
            raise DecisionError("LOOP_LIMIT_EXCEEDED")
        return limits

    def limited(limits: frozenset[str] = frozenset()) -> dict[str, Any]:
        return {"route": "control", "control_reason": "LOOP_LIMIT_REACHED", "loop_limits": sorted(limits)}

    async def sync(state: RunState) -> dict[str, Any]:
        cursor = state["input_cursor"]
        if set(cursor) != {"applied_input_seq", "context_revision"} or any(type(value) is not int or value < 0 for value in cursor.values()):
            raise RunGraphError("Invalid durable input cursor")
        route = await runtime.require_confirmed_inputs(identity(state), cursor, state.get("input_batch"))
        if route not in {"ready", "pending", "paused", "stopping", "recovery_required"}:
            raise RunGraphError("Invalid input control route")
        return {"route": route, "control_reason": route}

    async def inspect_plan(state: RunState) -> dict[str, Any]:
        snapshot = await runtime.plan_snapshot(identity(state))
        if snapshot.current_basis.run_id != identity(state).run_id or snapshot.current_basis.execution_epoch != identity(state).execution_epoch:
            raise RunGraphError("Plan basis belongs to another execution")
        if (snapshot.current_basis.applied_input_seq, snapshot.current_basis.context_revision) != (
            state["input_cursor"]["applied_input_seq"], state["input_cursor"]["context_revision"],
        ):
            return {"route": "input_sync"}
        if snapshot.plan is None:
            return {"role": "planner", "step_id": None, "route": "role"}
        try:
            step = select_ready_step(snapshot)
        except DecisionError as error:
            if error.code != "STALE_DECISION_BASIS":
                raise
            return {"role": "planner", "step_id": None, "route": "role"}
        if step is not None:
            return {"role": "actor", "step_id": step, "route": "role"}
        ready = await runtime.completion_ready(identity(state))
        if type(ready) is not bool:
            raise RunGraphError("Invalid completion readiness")
        return {"role": "reporter" if ready else "planner", "step_id": None, "route": "role"}

    async def prepare_role(state: RunState) -> dict[str, Any]:
        if logical_runtime is None:
            previous, policy = await runtime.loop_snapshot(identity(state))
            if previous.run_id != identity(state).run_id:
                raise RunGraphError("Loop counters belong to another Run")
            limits = loop_limits_reached(previous, policy, step_id=state.get("step_id"))
            blocking = limits - ({"no_progress"} if state["role"] == "evaluator" else set())
            if blocking:
                return limited(frozenset(blocking))
        request = await runtime.prepare_role_request(identity(state), state["role"], state["trigger_ref"], state.get("step_id"))
        if not isinstance(request, ModelRoleRequest) or request.role != state["role"]:
            raise RunGraphError("Role request changed the selected role")
        result: dict[str, Any] = {"model_request": asdict(request), "route": "model"}
        if logical_runtime is not None:
            result.update(model_step=None, model_outcome=None, model_retry_resolution=None,
                          model_retry_ready=False, logical_model_preparation=None, completion=None)
        if compaction_runtime is not None:
            result.update(dict.fromkeys(COMPACTION_RESET_FIELDS))
            result["compaction_retry_ready"] = False
        if successor_runtime is not None:
            from devflow.agent.graphs.successor_run import SUCCESSOR_RESET_FIELDS
            result.update(dict.fromkeys(SUCCESSOR_RESET_FIELDS))
        if fallback_runtime is not None:
            from devflow.agent.graphs.fallback_run import FALLBACK_RESET_FIELDS
            result.update(dict.fromkeys(FALLBACK_RESET_FIELDS))
        return result

    async def model_wrapper(state: RunState) -> dict[str, Any]:
        result = await model.ainvoke({"identity": state["identity"], "model_request": state["model_request"]})
        output = {key: result[key] for key in ("model_step", "model_outcome")}
        if logical_runtime is not None:
            receipt = preparation(result["logical_model_preparation"])
            if receipt.identity != identity(state) or asdict(receipt.request) != state["model_request"]:
                raise RunGraphError("Logical model return changed its original request")
            output["logical_model_preparation"] = asdict(receipt)
            output["model_retry_ready"] = result.get("model_retry_ready", False)
            output["route"] = "loop_limit" if isinstance(receipt, ModelLoopLimit) else "dispatch"
        if resolver is not None:
            output["model_retry_resolution"] = result.get("model_retry_resolution")
        return output

    async def compaction_route(state: RunState) -> dict[str, Any]:
        assert compaction_runtime is not None
        original = ModelRoleRequest(**state["model_request"])
        selected = await compaction_runtime.load_compaction_request(identity(state), original)
        if selected is None:
            return {"compaction_request": None, "compaction_route_kind": "model"}
        if not isinstance(selected, CompactionRequest):
            raise RunGraphError("Compaction route requires the original typed registration")
        binding = compaction_request(asdict(selected))
        if binding.identity != identity(state) or binding.original_request != original:
            raise RunGraphError("Compaction selection replaced its original task")
        return {"compaction_request": asdict(binding), "compaction_route_kind": "compactor"}

    async def compactor_wrapper(state: CompactionRunState) -> dict[str, Any]:
        assert compactor is not None
        binding = compaction_request(state.get("compaction_request"))
        if binding.identity != identity(state) or asdict(binding.original_request) != state["model_request"]:
            raise RunGraphError("Compactor changed its original task")
        child_input: CompactionModelCallState = {"identity": state["identity"],
            "model_request": asdict(binding.summary_request), "compaction_request": asdict(binding)}
        result = await compactor.ainvoke(child_input)
        if result.get("compaction_request") != asdict(binding):
            raise RunGraphError("Compactor returned another request binding")
        receipt = preparation(result.get("logical_model_preparation"))
        if receipt.identity != identity(state) or receipt.request != binding.summary_request:
            raise RunGraphError("Compactor return changed its original logical receipt")
        if isinstance(receipt, ModelLoopLimit):
            if any(result.get(key) is not None for key in ("model_step", "model_outcome", "model_retry_resolution")):
                raise RunGraphError("Compactor limit retained a model result")
            kind = "limit"
        else:
            outcome = ModelOutcome(**result["model_outcome"])
            encode_agent_document(outcome)
            if (outcome.model_step_id != receipt.step.model_step_id or outcome.kind == "retry_wait"
                    or result.get("model_step") != asdict(receipt.step)
                    or (receipt.step.input_ref, receipt.step.input_sha256)
                    != (binding.context_ref.artifact_id, binding.context_ref.sha256)):
                raise RunGraphError("Compactor result changed its step or input")
            kind = "accepted" if outcome.kind == "accepted" else "result"
        return {**{target: result[key] for key, target in COMPACTION_OUTPUTS.items()},
                "compaction_result_kind": kind}

    async def dispatch(state: RunState) -> dict[str, Any]:
        outcome = ModelOutcome(**state["model_outcome"])
        if outcome.kind != "accepted":
            return {"route": "input_sync" if outcome.kind == "stale" else "control", "control_reason": outcome.error_code or outcome.kind}
        decision = await runtime.load_role_decision(identity(state), outcome)
        model_step = PreparedModelStep(**state["model_step"])
        committed_replan = None
        if isinstance(decision, (ReplanDecision, ReplanRequest)):
            committed_replan = await runtime.committed_replan(identity(state), model_step, decision)
            if committed_replan is not None and committed_replan != decision.reason_ref:
                raise RunGraphError("Replan receipt changed its original reason")
        # A committed replan invalidates its own basis before the next checkpoint.
        # Restore only that exact receipt; new decisions still require fresh facts.
        current = (decision.source.basis if committed_replan is not None else
                   await runtime.current_decision_basis(identity(state), model_step))
        if current.run_id != identity(state).run_id or current.execution_epoch != identity(state).execution_epoch:
            raise RunGraphError("Decision basis belongs to another execution")
        if (current.applied_input_seq, current.context_revision) != (
            state["input_cursor"]["applied_input_seq"], state["input_cursor"]["context_revision"],
        ):
            return {"route": "input_sync"}
        try:
            validate_role_decision(state["role"], decision, current)
        except DecisionError as error:
            if error.code == "STALE_DECISION_BASIS":
                return {"route": "input_sync"}
            raise
        source = decision.source
        if (source.model_step_id, source.attempt_id, source.response_ref) != (outcome.model_step_id, outcome.attempt_id, outcome.response_ref):
            raise RunGraphError("Decision changed its adopted response")
        if state["role"] in {"actor", "evaluator"} and (current.step_id != state.get("step_id") or not current.step_id):
            raise RunGraphError("Role decision changed its plan step")
        digest = hashlib.sha256(source.response_ref.encode()).hexdigest()
        events: list[LoopEvent] = []
        if state["role"] == "actor":
            assert current.step_id is not None
            events.append(LoopEvent(source.model_step_id + ":actor", "actor_round", current.step_id, digest, current.sources.source_validity_digest, current.evidence_digest))
        if isinstance(decision, PlanProposal):
            snapshot = await runtime.plan_snapshot(identity(state))
            plan = await runtime.load_plan_proposal(identity(state), decision)
            validate_plan(plan, snapshot.requirements, current)
            if decision.source.basis.plan is not None:
                events.append(LoopEvent(
                    source.model_step_id + ":plan-revision", "replan", "run", digest,
                    current.sources.source_validity_digest, current.evidence_digest,
                ))
        elif isinstance(decision, QuestionProposal) and logical_runtime is None:
            comparison = await runtime.question_comparison_digest(identity(state), decision)
            if (not isinstance(comparison, str) or len(comparison) != 64
                    or any(char not in "0123456789abcdef" for char in comparison)):
                raise RunGraphError("Question comparison requires a canonical content digest")
            events.append(LoopEvent(source.model_step_id + ":question", "question", current.step_id or "run", comparison, current.sources.source_validity_digest, current.evidence_digest))
        elif isinstance(decision, (ReplanDecision, ReplanRequest)):
            events.append(LoopEvent(source.model_step_id + ":replan", "replan", current.step_id or "run", digest, current.sources.source_validity_digest, current.evidence_digest))
        try:
            limits = await count(state, *events) if events else frozenset()
        except DecisionError as error:
            if error.code != "LOOP_LIMIT_EXCEEDED":
                raise
            return limited()
        base: dict[str, Any] = {"trigger_ref": source.response_ref, "loop_limits": sorted(limits)}
        if isinstance(decision, PlanProposal):
            base.update(trigger_ref=await runtime.accept_plan(identity(state), decision, plan), route="input_sync")
        elif isinstance(decision, QuestionProposal):
            request = await runtime.prepare_question(identity(state), decision)
            if not isinstance(request, WaitRequest) or request.kind != "question":
                raise RunGraphError("Question decision changed its wait kind")
            base.update(wait_request=asdict(request), route="human")
        elif isinstance(decision, ToolDecision):
            base.update(group_ref=decision.group_ref, route="tools")
        elif isinstance(decision, StepCandidate):
            base.update(role="evaluator", route="role")
        elif isinstance(decision, ContinueStep):
            base.update(route="input_sync")
        elif isinstance(decision, (ReplanDecision, ReplanRequest)):
            reason = committed_replan if committed_replan is not None else await runtime.record_replan(identity(state), decision)
            base.update(trigger_ref=reason, route="input_sync")
        elif isinstance(decision, AcceptStep):
            snapshot = await runtime.plan_snapshot(identity(state))
            if snapshot.plan is None or current.plan != snapshot.plan.pointer or current.step_id != state.get("step_id"):
                raise RunGraphError("Acceptance belongs to another plan or step")
            step = next((item for item in snapshot.plan.steps if item.step_id == current.step_id), None)
            if step is None:
                raise RunGraphError("Acceptance step is absent")
            evidence = await runtime.acceptance_evidence(identity(state), decision)
            by_id = {item.criterion_id: item for item in evidence}
            if len(by_id) != len(evidence):
                raise RunGraphError("Duplicate acceptance evidence")
            valid = all(
                criterion.criterion_id in by_id and by_id[criterion.criterion_id].kind == criterion.kind
                and by_id[criterion.criterion_id].current and by_id[criterion.criterion_id].status == "passed"
                for criterion in step.acceptance
            )
            base.update(route="input_sync")
            if valid:
                base["trigger_ref"] = await runtime.accept_step(identity(state), decision)
        elif isinstance(decision, FinalReport):
            ready = await runtime.completion_ready(identity(state))
            if type(ready) is not bool:
                raise RunGraphError("Invalid completion readiness")
            if ready:
                completion = await runtime.stage_completion(identity(state), decision)
                if not isinstance(completion, str) or not completion:
                    raise RunGraphError("Completion candidate lacks a durable reference")
                base.update(completion=completion, route="completion")
            else:
                base.update(route="input_sync")
        else:
            raise RunGraphError("Unsupported agent role decision")
        if base.get("loop_limits") and base["route"] not in {"completion", "human"}:
            base.update(route="control", control_reason="LOOP_LIMIT_REACHED")
        return base

    async def successor_route(state: CompactionRunState) -> dict[str, Any]:
        if fallback_runtime is not None:
            from devflow.agent.graphs.fallback_run import continuation_route
            return await continuation_route(fallback_runtime, dict(state))
        from devflow.agent.graphs.successor_run import document, successor
        assert successor_runtime is not None
        request = compaction_request(state.get("compaction_request"))
        if state.get("compaction_result_kind") != "accepted":
            raise RunGraphError("Successor route requires its accepted original summary")
        result = successor(document(await successor_runtime.load_compaction_successor(identity(state), request)))
        if result.compaction != request or request.identity != identity(state):
            raise RunGraphError("Successor route replaced its original compaction")
        return {"compaction_successor": document(result)}

    async def successor_wrapper(state: RunState) -> dict[str, Any]:
        from devflow.agent.graphs.successor_run import SUCCESSOR_OUTPUT_FIELDS
        assert successor_child is not None
        result = await successor_child.ainvoke({"identity": state["identity"],
                                               "compaction_successor": state.get("compaction_successor")})
        if adoption_runtime is not None:
            from devflow.agent.graphs.adopted_successor_run import successor_output
            return successor_output(result)
        return {key: result[key] for key in SUCCESSOR_OUTPUT_FIELDS}

    async def fallback_wrapper(state: RunState) -> dict[str, Any]:
        from devflow.agent.graphs.fallback_run import fallback_output
        assert fallback_child is not None
        result = await fallback_child.ainvoke({"identity": state["identity"],
                                              "compaction_fallback": state.get("compaction_fallback")})
        return fallback_output(result)

    async def tools_wrapper(state: RunState) -> dict[str, Any]:
        result = await tools.ainvoke({"identity": state["identity"], "group_ref": state["group_ref"]})
        return {key: result[key] for key in ("tool_cycle_result", "group_evidence_ref", "wait_consumption") if key in result}

    async def observation(state: RunState) -> dict[str, Any]:
        result = state["tool_cycle_result"]
        if result != "ready":
            return {"route": "input_sync" if result == "needs_sync" else "control", "control_reason": result}
        evidence_ref = state["group_evidence_ref"]
        evidence = await runtime.observation_progress(identity(state), state["group_ref"], evidence_ref)
        step_id = state.get("step_id") or ("run" if state["role"] == "planner" else None)
        if not isinstance(evidence, ObservationProgress) or not step_id:
            raise RunGraphError("Observation lacks current step progress evidence")
        limits = await count(state, LoopEvent(state["group_ref"] + ":observation", "observation", step_id,
                                             evidence.action_digest, evidence.preconditions_digest, evidence.evidence_digest))
        if limits - {"no_progress"}:
            return {"route": "control", "control_reason": "LOOP_LIMIT_REACHED"}
        if state["role"] == "planner":
            if "no_progress" in limits:
                return {"route": "control", "control_reason": "LOOP_LIMIT_REACHED"}
            return {"trigger_ref": evidence_ref, "route": "input_sync", "role": "planner"}
        return {"trigger_ref": evidence_ref, "route": "role" if "no_progress" in limits else "input_sync", "role": "evaluator" if "no_progress" in limits else "actor"}

    async def human_wrapper(state: RunState) -> dict[str, Any]:
        result = await human.ainvoke({"identity": state["identity"], "wait_request": state["wait_request"]})
        return {key: result[key] for key in ("wait_route", "wait_consumption")}

    def initialize(state: RunState) -> dict[str, Any]:
        identity(state)
        if not isinstance(state.get("trigger_ref"), str) or not state["trigger_ref"]:
            raise RunGraphError("Initial Run snapshot requires a stable trigger reference")
        result: dict[str, Any] = {"boundary_kind": "boundary"}
        if retain_tool_control:
            result["tool_control_protocol"] = TOOL_CONTROL_PROTOCOL
        if controlled:
            result["controlled_run_protocol"] = CONTROLLED_RUN_PROTOCOL
        if logical_runtime is not None:
            result["logical_loop_protocol"] = LOGICAL_RUN_PROTOCOL
        if stop_after_role:
            result["role_preparation_protocol"] = ROLE_PREPARATION_PROTOCOL
        if compaction_runtime is not None:
            result["compaction_protocol"] = COMPACTION_PROTOCOL
        if successor_runtime is not None:
            from devflow.agent.state.compaction_link import SUCCESSOR_PROTOCOL
            result["successor_protocol"] = SUCCESSOR_PROTOCOL
        if adoption_runtime is not None:
            result["compaction_adopted_protocol"] = ADOPTED_PROTOCOL
        if fallback_runtime is not None:
            result["compaction_fallback_protocol"] = FALLBACK_PROTOCOL
        return result

    schema = (CompactionRunState if compaction_runtime is not None else RolePreparationRunState if stop_after_role else LogicalRunState if logical_runtime is not None else ControlledRunState if controlled else RetainedToolRunState if retain_tool_control
              else ResolvedRetryRunState if resolver is not None else RunState)
    if successor_runtime is not None:
        from devflow.agent.graphs.successor_run import SuccessorRunState
        schema = SuccessorRunState
    if adoption_runtime is not None:
        from devflow.agent.graphs.adopted_successor_run import AdoptedSuccessorRunState
        schema = AdoptedSuccessorRunState
    if fallback_runtime is not None:
        from devflow.agent.graphs.fallback_run import FallbackRunState
        schema = FallbackRunState
    graph = StateGraph(schema, input_schema=schema, output_schema=schema)
    for name, action in (
        ("initialize", initialize), ("require_confirmed_inputs", sync), ("inspect_plan", inspect_plan),
        ("prepare_role", prepare_role), ("model", model_wrapper), ("dispatch_decision", dispatch),
        ("tools", tools_wrapper), ("record_observation", observation), ("human", human_wrapper),
    ):
        graph.add_node(name, action)
    graph.add_node("input_sync", lambda _: {})
    graph.add_node("control_boundary", lambda _: {})
    graph.add_node("completion_boundary", lambda _: {"boundary_kind": "completion_candidate"})
    graph.add_node("completion_gate", lambda state: {"boundary_kind": "boundary", "trigger_ref": state["continuation_id"]})
    graph.add_edge(START, "initialize")
    graph.add_edge("initialize", "input_sync")
    graph.add_edge("input_sync", "require_confirmed_inputs")
    graph.add_conditional_edges("require_confirmed_inputs", lambda state: state["route"], {
        "ready": "inspect_plan", "pending": "input_sync", "paused": "control_boundary",
        "stopping": "control_boundary", "recovery_required": "control_boundary",
    })
    graph.add_conditional_edges("inspect_plan", lambda state: state["route"], {"role": "prepare_role", "input_sync": "input_sync"})
    graph.add_conditional_edges("prepare_role", lambda state: state["route"], {
        "model": "compaction_route" if compaction_runtime is not None else "model", "control": "control_boundary"})
    if compaction_runtime is not None:
        graph.add_node("compaction_route", compaction_route)
        graph.add_node("compactor", compactor_wrapper)
        graph.add_conditional_edges("compaction_route", lambda state: state["compaction_route_kind"],
                                    {"model": "model", "compactor": "compactor"})
        for gate in ("compaction_ready", "compaction_result", "compaction_limit"):
            if gate == "compaction_ready" and successor_runtime is not None:
                if fallback_runtime is None:
                    graph.add_node(gate, successor_route)
                    graph.add_edge(gate, "successor")
                else:
                    graph.add_node(gate, successor_route, input_schema=FallbackRunState)
                    graph.add_conditional_edges(gate, lambda state: state["compaction_continuation_kind"],
                                                {"successor": "successor", "fallback": "fallback"})
            else:
                graph.add_node(gate, lambda _: {})
                graph.add_edge(gate, gate)
        graph.add_conditional_edges("compactor", lambda state: state["compaction_result_kind"],
            {"accepted": "compaction_ready", "result": "compaction_result", "limit": "compaction_limit"})
    if successor_runtime is not None:
        graph.add_node("successor", successor_wrapper, input_schema=SuccessorRunState)
        graph.add_node("successor_limit", lambda _: {})
        if adoption_runtime is None:
            graph.add_edge("successor", "successor_limit")
        else:
            graph.add_conditional_edges("successor", lambda state: state["successor_result_kind"],
                                        {"limit": "successor_limit", "result": "dispatch_decision"})
        graph.add_edge("successor_limit", "successor_limit")
    if fallback_runtime is not None:
        graph.add_node("fallback", fallback_wrapper, input_schema=FallbackRunState)
        graph.add_node("fallback_limit", lambda _: {})
        graph.add_conditional_edges("fallback", lambda state: state["fallback_result_kind"],
                                    {"limit": "fallback_limit", "result": "dispatch_decision"})
        graph.add_edge("fallback_limit", "fallback_limit")
    if logical_runtime is None:
        graph.add_edge("model", "dispatch_decision")
    else:
        graph.add_node("loop_limit_gate", lambda _: {})
        graph.add_edge("loop_limit_gate", "loop_limit_gate")
        graph.add_conditional_edges("model", lambda state: state["route"], {
            "dispatch": "dispatch_decision", "loop_limit": "loop_limit_gate",
        })
    graph.add_conditional_edges("dispatch_decision", lambda state: state["route"], {
        "role": "prepare_role", "tools": "tools", "human": "human", "input_sync": "input_sync",
        "control": "control_boundary", "completion": "completion_boundary",
    })
    graph.add_edge("tools", "record_observation")
    graph.add_conditional_edges("record_observation", lambda state: state["route"], {
        "role": "prepare_role", "input_sync": "input_sync", "control": "control_boundary",
    })
    graph.add_conditional_edges("human", lambda state: state["wait_route"], {
        "proceed": "input_sync", "input_sync": "input_sync", "paused": "control_boundary",
        "stopping": "control_boundary", "recovery_required": "control_boundary",
    })
    graph.add_edge("control_boundary", "input_sync")
    graph.add_edge("completion_boundary", "completion_gate")
    graph.add_edge("completion_gate", "input_sync")
    return graph.compile(
        checkpointer=cast(BaseCheckpointSaver[Any], saver), name="RunGraph",
        interrupt_before=["input_sync", "prepare_role", "dispatch_decision", "completion_gate"] + (["loop_limit_gate"] if logical_runtime is not None else []) + (["compaction_route", "compaction_ready", "compaction_result", "compaction_limit"] if compaction_runtime is not None else []) + (["successor_limit"] if successor_runtime is not None else []) + (["fallback_limit"] if fallback_runtime is not None else []),
        # The limit self-loop is an inert boundary even under accidental advance.
        interrupt_after=["initialize", "dispatch_decision", "record_observation", "control_boundary", "completion_boundary"] + (["loop_limit_gate"] if logical_runtime is not None else []) + (["prepare_role"] if stop_after_role else []) + (["compaction_ready", "compaction_result", "compaction_limit"] if compaction_runtime is not None else []) + (["successor_limit"] if successor_runtime is not None else []) + (["fallback_limit"] if fallback_runtime is not None else []),
    )
