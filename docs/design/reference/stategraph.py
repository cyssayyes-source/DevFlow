"""Proposed StateGraph wiring with application nodes supplied by the caller.

This is a design reference, not a backend or an execution authorization layer.
No model, tool, database or interrupt handler implementation is provided here.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, cast

from . import graph_state as state

if TYPE_CHECKING:
    from langgraph.checkpoint.base import BaseCheckpointSaver
    from langgraph.graph.state import CompiledStateGraph

    GraphState = (
        state.ModelCallState | state.CompactionState | state.ContextState
        | state.HumanState | state.InputSyncState | state.PlanningState
        | state.ToolCycleState | state.EvaluationState | state.StepState
        | state.FinalizeState | state.RunState
    )
    GraphInput = (
        state.ModelCallInput | state.CompactionInput | state.ContextInput
        | state.HumanInput | state.InputSyncInput | state.PlanningInput
        | state.ToolCycleInput | state.EvaluationInput | state.StepInput
        | state.FinalizeInput | state.RunInput
    )
    GraphOutput = (
        state.ModelCallOutput | state.CompactionOutput | state.ContextOutput
        | state.HumanOutput | state.InputSyncOutput | state.PlanningOutput
        | state.ToolCycleOutput | state.EvaluationOutput | state.StepOutput
        | state.FinalizeOutput | state.RunOutput
    )
    CompiledGraph = CompiledStateGraph[GraphState, None, GraphInput, GraphOutput]
    RunCompiledGraph = CompiledStateGraph[state.RunState, None, state.RunInput, state.RunOutput]


START = "__start__"
END = "__end__"
Node = Callable[..., object]
Route = Callable[..., str]
Wrapper = Callable[[str, "CompiledGraph"], Node]


@dataclass(frozen=True)
class Branch:
    source: str
    route: str
    targets: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Child:
    node: str
    graph: str


@dataclass(frozen=True)
class GraphSpec:
    name: str
    schema: type
    input_schema: type
    output_schema: type
    entry: str
    nodes: tuple[str, ...]
    edges: tuple[tuple[str, str], ...]
    branches: tuple[Branch, ...] = ()
    children: tuple[Child, ...] = ()
    before: tuple[str, ...] = ()
    after: tuple[str, ...] = ()


_SPECS = (
    GraphSpec(
        "ModelCallGraph", state.ModelCallState, state.ModelCallInput, state.ModelCallOutput,
        "prepare_model_step",
        ("prepare_model_step", "request_once", "retry_gate", "return_result", "report_control"),
        (("prepare_model_step", "request_once"), ("retry_gate", "request_once"), ("return_result", END)),
        (Branch("request_once", "model_outcome", (("accepted", "return_result"), ("stale", "return_result"), ("unavailable", "return_result"), ("retry_wait", "retry_gate"), ("fault", "report_control"))),),
        before=("request_once", "retry_gate"), after=("request_once",),
    ),
    GraphSpec(
        "CompactionGraph", state.CompactionState, state.CompactionInput, state.CompactionOutput,
        "load_compaction",
        ("load_compaction", "compose_summary_input", "summary_model", "validate_summary", "save_ready", "record_unavailable", "return_ready", "return_unavailable", "return_stale", "report_control"),
        (("compose_summary_input", "summary_model"), ("save_ready", "return_ready"), ("record_unavailable", "return_unavailable"), ("return_ready", END), ("return_unavailable", END), ("return_stale", END)),
        (
            Branch("load_compaction", "compaction_phase", (("prepared", "compose_summary_input"), ("ready", "return_ready"), ("stale", "return_stale"), ("unavailable", "return_unavailable"), ("fault", "report_control"))),
            Branch("summary_model", "summary_model_outcome", (("accepted", "validate_summary"), ("stale", "return_stale"), ("unavailable", "record_unavailable"), ("fault", "report_control"))),
            Branch("validate_summary", "summary_validity", (("valid", "save_ready"), ("invalid", "record_unavailable"))),
        ),
        (Child("summary_model", "ModelCallGraph"),), after=("save_ready",),
    ),
    GraphSpec(
        "ContextGraph", state.ContextState, state.ContextInput, state.ContextOutput,
        "load_confirmed_sources",
        ("load_confirmed_sources", "verify_context_basis", "select_role_material", "compose_model_input", "validate_and_bound_input", "prepare_compaction", "compact", "restore_role", "freeze_model_input", "link_compaction_adoption", "require_adopted", "return_ready", "return_stale", "report_control"),
        (("load_confirmed_sources", "verify_context_basis"), ("select_role_material", "compose_model_input"), ("compose_model_input", "validate_and_bound_input"), ("prepare_compaction", "compact"), ("restore_role", "compose_model_input"), ("link_compaction_adoption", "require_adopted"), ("require_adopted", "return_ready"), ("return_ready", END), ("return_stale", END)),
        (
            Branch("verify_context_basis", "context_basis", (("valid", "select_role_material"), ("stale", "return_stale"), ("fault", "report_control"))),
            Branch("validate_and_bound_input", "context_capacity", (("ready", "freeze_model_input"), ("compact", "prepare_compaction"), ("stale", "return_stale"), ("fault", "report_control"))),
            Branch("compact", "compaction_result", (("ready", "restore_role"), ("unavailable", "restore_role"), ("needs_sync", "return_stale"))),
            Branch("freeze_model_input", "adoption_required", (("yes", "link_compaction_adoption"), ("no", "return_ready"))),
        ),
        (Child("compact", "CompactionGraph"),),
        before=("prepare_compaction", "require_adopted"), after=("link_compaction_adoption",),
    ),
    GraphSpec(
        "HumanInteractionGraph", state.HumanState, state.HumanInput, state.HumanOutput,
        "validate_wait_basis",
        ("validate_wait_basis", "prepare_wait", "recheck_wait_entry", "settle_unentered_wait", "await_human", "record_wait_consumption", "post_wait_boundary"),
        (("validate_wait_basis", "prepare_wait"), ("prepare_wait", "recheck_wait_entry"), ("settle_unentered_wait", END), ("record_wait_consumption", "post_wait_boundary"), ("post_wait_boundary", END)),
        (
            Branch("recheck_wait_entry", "before_wait", (("withdrawn_unentered", "settle_unentered_wait"), ("wait", "await_human"))),
            Branch("await_human", "wait_entry_outcome", (("withdrawn_unentered", "settle_unentered_wait"), ("consumed", "record_wait_consumption"))),
        ),
        before=("prepare_wait",), after=("prepare_wait", "record_wait_consumption"),
    ),
    GraphSpec(
        "InputSyncGraph", state.InputSyncState, state.InputSyncInput, state.InputSyncOutput,
        "reconcile_observations",
        ("reconcile_observations", "inspect_pending_inputs", "prepare_input_batch", "append_inputs_once", "require_confirmed_batch", "invalidate_old_basis", "return_synced", "report_control"),
        (("reconcile_observations", "inspect_pending_inputs"), ("prepare_input_batch", "append_inputs_once"), ("append_inputs_once", "require_confirmed_batch"), ("invalidate_old_basis", "inspect_pending_inputs"), ("return_synced", END)),
        (
            Branch("inspect_pending_inputs", "pending_inputs", (("none", "return_synced"), ("pending", "prepare_input_batch"))),
            Branch("require_confirmed_batch", "batch_confirmation", (("confirmed", "invalidate_old_basis"), ("fault", "report_control"))),
        ),
        before=("prepare_input_batch",), after=("append_inputs_once",),
    ),
    GraphSpec(
        "PlanningGraph", state.PlanningState, state.PlanningInput, state.PlanningOutput,
        "compose_context",
        ("compose_context", "planner_model", "validate_question", "validate_plan", "accept_plan_revision", "record_plan_feedback", "return_question", "return_plan", "return_stale", "report_control"),
        (("validate_question", "return_question"), ("accept_plan_revision", "return_plan"), ("record_plan_feedback", "compose_context"), ("return_question", END), ("return_plan", END), ("return_stale", END)),
        (
            Branch("compose_context", "context_result", (("ready", "planner_model"), ("needs_sync", "return_stale"))),
            Branch("planner_model", "planning_decision", (("plan_proposal", "validate_plan"), ("ask_question", "validate_question"), ("stale", "return_stale"), ("fault", "report_control"))),
            Branch("validate_plan", "plan_validity", (("valid", "accept_plan_revision"), ("feedback", "record_plan_feedback"), ("stale", "return_stale"), ("fault", "report_control"))),
        ),
        (Child("compose_context", "ContextGraph"), Child("planner_model", "ModelCallGraph")),
        before=("accept_plan_revision", "record_plan_feedback"), after=("accept_plan_revision",),
    ),
    GraphSpec(
        "ToolCycleGraph", state.ToolCycleState, state.ToolCycleInput, state.ToolCycleOutput,
        "select_call",
        ("select_call", "validate_call", "approval", "recheck_after_wait", "record_not_executed", "reserve_tool_start", "execute_one_tool", "validate_tool_result", "persist_tool_observation", "close_unexecuted_calls", "verify_message_group", "report_control"),
        (("select_call", "validate_call"), ("approval", "recheck_after_wait"), ("record_not_executed", "persist_tool_observation"), ("reserve_tool_start", "execute_one_tool"), ("execute_one_tool", "validate_tool_result"), ("close_unexecuted_calls", "verify_message_group"), ("verify_message_group", END)),
        (
            Branch("validate_call", "tool_policy", (("require_approval", "approval"), ("deny", "record_not_executed"), ("allow", "reserve_tool_start"), ("stale", "close_unexecuted_calls"), ("fault", "report_control"))),
            Branch("recheck_after_wait", "wait_basis", (("valid", "validate_call"), ("stale", "close_unexecuted_calls"), ("fault", "report_control"))),
            Branch("validate_tool_result", "tool_certainty", (("known", "persist_tool_observation"), ("unknown", "report_control"))),
            Branch("persist_tool_observation", "next_call", (("next", "select_call"), ("stale", "close_unexecuted_calls"), ("closed", "verify_message_group"))),
        ),
        (Child("approval", "HumanInteractionGraph"),),
        before=("reserve_tool_start", "record_not_executed", "close_unexecuted_calls"), after=("persist_tool_observation",),
    ),
    GraphSpec(
        "EvaluationGraph", state.EvaluationState, state.EvaluationInput, state.EvaluationOutput,
        "inspect_acceptance_evidence",
        ("inspect_acceptance_evidence", "compose_context", "evaluator_model", "validate_evaluation", "return_evaluation", "return_stale", "report_control"),
        (("inspect_acceptance_evidence", "compose_context"), ("validate_evaluation", "return_evaluation"), ("return_evaluation", END), ("return_stale", END)),
        (
            Branch("compose_context", "context_result", (("ready", "evaluator_model"), ("needs_sync", "return_stale"))),
            Branch("evaluator_model", "evaluation_outcome", (("accepted", "validate_evaluation"), ("stale", "return_stale"), ("fault", "report_control"))),
        ),
        (Child("compose_context", "ContextGraph"), Child("evaluator_model", "ModelCallGraph")),
    ),
    GraphSpec(
        "StepAgentGraph", state.StepState, state.StepInput, state.StepOutput,
        "sync_inputs",
        ("sync_inputs", "check_step_basis", "compose_context", "actor_model", "tools", "record_observation", "question", "evaluate", "return_acceptance", "return_replan", "return_stale", "report_control"),
        (("sync_inputs", "check_step_basis"), ("tools", "record_observation"), ("question", "sync_inputs"), ("return_acceptance", END), ("return_replan", END), ("return_stale", END)),
        (
            Branch("check_step_basis", "step_basis", (("valid", "compose_context"), ("stale", "return_stale"))),
            Branch("compose_context", "context_result", (("ready", "actor_model"), ("needs_sync", "return_stale"))),
            Branch("actor_model", "actor_decision", (("tool_calls", "tools"), ("ask_question", "question"), ("step_candidate", "evaluate"), ("replan_request", "return_replan"), ("stale", "return_stale"), ("fault", "report_control"))),
            Branch("record_observation", "progress_route", (("continue", "sync_inputs"), ("evaluate", "evaluate"), ("stale", "return_stale"), ("fault", "report_control"))),
            Branch("evaluate", "evaluation_decision", (("accept_step", "return_acceptance"), ("continue_step", "sync_inputs"), ("replan", "return_replan"), ("ask_question", "question"), ("needs_sync", "return_stale"))),
        ),
        (Child("sync_inputs", "InputSyncGraph"), Child("compose_context", "ContextGraph"), Child("actor_model", "ModelCallGraph"), Child("tools", "ToolCycleGraph"), Child("question", "HumanInteractionGraph"), Child("evaluate", "EvaluationGraph")),
    ),
    GraphSpec(
        "FinalizeGraph", state.FinalizeState, state.FinalizeInput, state.FinalizeOutput,
        "verify_run_completion",
        ("verify_run_completion", "compose_context", "reporter_model", "validate_final_report", "stage_completion", "record_report_feedback", "return_completion", "return_stale", "report_control"),
        (("stage_completion", "return_completion"), ("record_report_feedback", "compose_context"), ("return_completion", END), ("return_stale", END)),
        (
            Branch("verify_run_completion", "completion_basis", (("valid", "compose_context"), ("stale", "return_stale"), ("fault", "report_control"))),
            Branch("compose_context", "context_result", (("ready", "reporter_model"), ("needs_sync", "return_stale"))),
            Branch("reporter_model", "report_outcome", (("accepted", "validate_final_report"), ("stale", "return_stale"), ("fault", "report_control"))),
            Branch("validate_final_report", "report_validity", (("valid", "stage_completion"), ("feedback", "record_report_feedback"), ("stale", "return_stale"), ("fault", "report_control"))),
        ),
        (Child("compose_context", "ContextGraph"), Child("reporter_model", "ModelCallGraph")),
        before=("stage_completion", "record_report_feedback"), after=("stage_completion",),
    ),
    GraphSpec(
        "RunGraph", state.RunState, state.RunInput, state.RunOutput,
        "initialize_run",
        ("initialize_run", "sync_inputs", "inspect_plan", "planning", "select_ready_step", "step_agent", "question", "accept_step", "record_replan_reason", "finalize", "completion_boundary", "completion_gate", "report_control"),
        (("initialize_run", "sync_inputs"), ("sync_inputs", "inspect_plan"), ("select_ready_step", "step_agent"), ("question", "sync_inputs"), ("accept_step", "sync_inputs"), ("record_replan_reason", "sync_inputs"), ("completion_boundary", "completion_gate"), ("completion_gate", "sync_inputs")),
        (
            Branch("inspect_plan", "plan_route", (("plan", "planning"), ("execute", "select_ready_step"), ("finalize", "finalize"), ("blocked", "record_replan_reason"), ("invalid", "report_control"))),
            Branch("planning", "planning_result", (("plan_accepted", "sync_inputs"), ("ask_question", "question"), ("needs_sync", "sync_inputs"))),
            Branch("step_agent", "step_result", (("accept_step", "accept_step"), ("replan", "record_replan_reason"), ("needs_sync", "sync_inputs"))),
            Branch("finalize", "finalize_result", (("completion_candidate", "completion_boundary"), ("needs_sync", "sync_inputs"))),
        ),
        (Child("sync_inputs", "InputSyncGraph"), Child("planning", "PlanningGraph"), Child("step_agent", "StepAgentGraph"), Child("question", "HumanInteractionGraph"), Child("finalize", "FinalizeGraph")),
        before=("accept_step", "record_replan_reason", "completion_gate"), after=("initialize_run", "accept_step"),
    ),
)


# A control error is not a successful subgraph return. A broken reporter that
# returns is parked instead of allowing the graph to complete implicitly.
SPECS = tuple(
    replace(
        spec,
        edges=(*spec.edges, ("report_control", "report_control")),
        after=(*spec.after, "report_control"),
    ) if "report_control" in spec.nodes else spec
    for spec in _SPECS
)


def validate_specs() -> None:
    specs = {spec.name: spec for spec in SPECS}
    if len(specs) != len(SPECS):
        raise ValueError("Duplicate graph name")
    for spec in SPECS:
        nodes = set(spec.nodes)
        if len(nodes) != len(spec.nodes) or spec.entry not in nodes:
            raise ValueError(f"Invalid node set: {spec.name}")
        all_edges = list(spec.edges)
        for branch in spec.branches:
            labels = [label for label, _ in branch.targets]
            if len(labels) != len(set(labels)):
                raise ValueError(f"Duplicate route label: {spec.name}.{branch.route}")
            all_edges.extend((branch.source, target) for _, target in branch.targets)
        branch_sources = [branch.source for branch in spec.branches]
        edge_sources = [source for source, _ in spec.edges]
        if len(branch_sources) != len(set(branch_sources)) or set(branch_sources) & set(edge_sources):
            raise ValueError(f"Ambiguous routing: {spec.name}")
        if len(edge_sources) != len(set(edge_sources)):
            raise ValueError(f"Parallel edges require a separate design: {spec.name}")
        for source, target in all_edges:
            if source not in nodes or target not in nodes | {END}:
                raise ValueError(f"Unknown edge endpoint: {spec.name}: {source} -> {target}")
            if spec.name == "RunGraph" and target == END:
                raise ValueError("Root completion must keep a resumable position")
        if not set(spec.before + spec.after) <= nodes:
            raise ValueError(f"Unknown boundary: {spec.name}")
        children = [child.node for child in spec.children]
        if len(children) != len(set(children)) or not set(children) <= nodes:
            raise ValueError(f"Invalid child call site: {spec.name}")
        if any(child.graph not in specs for child in spec.children):
            raise ValueError(f"Unknown child graph: {spec.name}")
        seen = {spec.entry}
        while True:
            expanded = seen | {target for source, target in all_edges if source in seen}
            if expanded == seen:
                break
            seen = expanded
        if not nodes <= seen:
            raise ValueError(f"Unreachable nodes: {spec.name}: {sorted(nodes - seen)}")
        leaves = nodes - {source for source, _ in all_edges}
        if leaves - {"report_control"}:
            raise ValueError(f"Implicit graph termination: {spec.name}: {sorted(leaves)}")


def build_run_graph(
    nodes: Mapping[str, Node],
    routes: Mapping[str, Route],
    wrap: Wrapper,
    checkpointer: BaseCheckpointSaver[str],
    *,
    enable_model_compaction: bool = False,
) -> RunCompiledGraph:
    """Compile wiring only; require real, validated application implementations.

    Keys are '<GraphName>.<node-or-route>'. The wrapper factory implements pure
    per-call-site I/O projection; it must not create IDs or execute business work.
    Child graphs inherit the root checkpointer using invocation-local namespaces.
    A report_control node must raise a typed control error after recording its
    evidence; it must never return a normal successful child output.
    """
    from langgraph.graph import StateGraph

    validate_specs()
    specs = {spec.name: spec for spec in SPECS}

    def compile_one(name: str) -> CompiledGraph:
        spec = specs[name]
        graph: StateGraph[GraphState, None, GraphInput, GraphOutput] = StateGraph(
            cast("type[GraphState]", spec.schema),
            input_schema=cast("type[GraphInput]", spec.input_schema),
            output_schema=cast("type[GraphOutput]", spec.output_schema),
        )
        children = {child.node: child.graph for child in spec.children}
        for node in spec.nodes:
            key = f"{name}.{node}"
            if node in children:
                action = wrap(key, compile_one(children[node]))
            else:
                action = nodes[key]
            graph.add_node(node, action)
        graph.add_edge(START, spec.entry)
        for source, target in spec.edges:
            graph.add_edge(source, target)
        for branch in spec.branches:
            route = routes[f"{name}.{branch.route}"]
            paths: dict[Hashable, str] = dict(branch.targets)
            if name == "ContextGraph" and branch.route == "context_capacity" and not enable_model_compaction:
                def deterministic_capacity(value: object, select: Route = route) -> str:
                    result = select(value)
                    return "fault" if result == "compact" else result
                route = deterministic_capacity
            graph.add_conditional_edges(branch.source, route, paths)
        return graph.compile(
            checkpointer=checkpointer if name == "RunGraph" else None,
            interrupt_before=list(spec.before), interrupt_after=list(spec.after),
            name=name,
        )

    return cast("RunCompiledGraph", compile_one("RunGraph"))
