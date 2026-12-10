"""Pure graph-domain checks; persistence and admission remain runtime concerns.

Artifact references below are opaque, trusted references. Their content and
ownership must be verified by the runtime before constructing these values.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Literal, TypeAlias

from devflow.runtime.ports.context import Role, SourceGuard


class DecisionError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise DecisionError(code)


def _text(value: str) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _integer(value: int, minimum: int = 0) -> bool:
    return type(value) is int and value >= minimum


def _string_set(value: frozenset[str]) -> bool:
    return isinstance(value, frozenset) and all(_text(item) for item in value)


@dataclass(frozen=True, slots=True)
class PlanPointer:
    plan_id: str
    version: int

    def __post_init__(self) -> None:
        _require(_text(self.plan_id) and _integer(self.version, 1), "INVALID_PLAN_POINTER")


@dataclass(frozen=True, slots=True)
class DecisionBasis:
    run_id: str
    execution_epoch: int
    applied_input_seq: int
    context_revision: int
    sources: SourceGuard
    evidence_digest: str
    plan: PlanPointer | None = None
    step_id: str | None = None

    def __post_init__(self) -> None:
        _require(_text(self.run_id), "INVALID_DECISION_BASIS")
        _require(all(_integer(value) for value in (
            self.execution_epoch, self.applied_input_seq, self.context_revision,
        )), "INVALID_DECISION_BASIS")
        _require(isinstance(self.sources, SourceGuard) and _text(self.evidence_digest), "INVALID_DECISION_BASIS")
        _require(self.plan is None or isinstance(self.plan, PlanPointer), "INVALID_DECISION_BASIS")
        _require(self.step_id is None or (self.plan is not None and _text(self.step_id)), "INVALID_DECISION_BASIS")


def require_current_basis(basis: DecisionBasis, current: DecisionBasis) -> None:
    """Compare against a freshly verified runtime snapshot, including sources.

    The caller must verify SourceGuard expiry/revocation before providing
    ``current``; a checkpoint copy is not an authoritative current snapshot.
    """
    _require(isinstance(basis, DecisionBasis) and isinstance(current, DecisionBasis), "INVALID_DECISION_BASIS")
    _require(basis == current, "STALE_DECISION_BASIS")


@dataclass(frozen=True, slots=True)
class DecisionSource:
    basis: DecisionBasis
    model_step_id: str
    attempt_id: str
    response_ref: str

    def __post_init__(self) -> None:
        _require(isinstance(self.basis, DecisionBasis), "INVALID_DECISION_SOURCE")
        _require(all(_text(value) for value in (
            self.model_step_id, self.attempt_id, self.response_ref,
        )), "INVALID_DECISION_SOURCE")


@dataclass(frozen=True, slots=True)
class PlanProposal:
    source: DecisionSource
    proposal_ref: str
    kind: Literal["plan_proposal"] = field(default="plan_proposal", init=False)


@dataclass(frozen=True, slots=True)
class QuestionProposal:
    source: DecisionSource
    question_key: str
    proposal_ref: str
    kind: Literal["ask_question"] = field(default="ask_question", init=False)


@dataclass(frozen=True, slots=True)
class ToolDecision:
    source: DecisionSource
    group_ref: str
    kind: Literal["tool_calls"] = field(default="tool_calls", init=False)


@dataclass(frozen=True, slots=True)
class StepCandidate:
    source: DecisionSource
    candidate_ref: str
    kind: Literal["step_candidate"] = field(default="step_candidate", init=False)


@dataclass(frozen=True, slots=True)
class ReplanRequest:
    source: DecisionSource
    reason_ref: str
    kind: Literal["replan_request"] = field(default="replan_request", init=False)


@dataclass(frozen=True, slots=True)
class AcceptStep:
    source: DecisionSource
    acceptance_ref: str
    kind: Literal["accept_step"] = field(default="accept_step", init=False)


@dataclass(frozen=True, slots=True)
class ContinueStep:
    source: DecisionSource
    gaps_ref: str
    kind: Literal["continue_step"] = field(default="continue_step", init=False)


@dataclass(frozen=True, slots=True)
class ReplanDecision:
    source: DecisionSource
    reason_ref: str
    kind: Literal["replan"] = field(default="replan", init=False)


@dataclass(frozen=True, slots=True)
class FinalReport:
    source: DecisionSource
    report_ref: str
    kind: Literal["final_report"] = field(default="final_report", init=False)


@dataclass(frozen=True, slots=True)
class SummaryCandidate:
    source: DecisionSource
    compaction_id: str
    summary_ref: str
    coverage_ref: str
    kind: Literal["summary_candidate"] = field(default="summary_candidate", init=False)


PlannerDecision: TypeAlias = PlanProposal | QuestionProposal | ToolDecision | FinalReport
ActorDecision: TypeAlias = ToolDecision | QuestionProposal | StepCandidate | ReplanRequest
EvaluationDecision: TypeAlias = AcceptStep | ContinueStep | ReplanDecision | QuestionProposal
RoleDecision: TypeAlias = PlannerDecision | ActorDecision | EvaluationDecision | FinalReport | SummaryCandidate

_ROLE_TYPES: dict[str, tuple[type, ...]] = {
    "planner": (PlanProposal, QuestionProposal, ToolDecision, FinalReport),
    "actor": (ToolDecision, QuestionProposal, StepCandidate, ReplanRequest),
    "evaluator": (AcceptStep, ContinueStep, ReplanDecision, QuestionProposal),
    "reporter": (FinalReport,),
    "compactor": (SummaryCandidate,),
}


def validate_role_decision(role: Role, decision: RoleDecision, current: DecisionBasis) -> None:
    _require(role in _ROLE_TYPES and type(decision) in _ROLE_TYPES[role], "INVALID_ROLE_DECISION")
    _require(isinstance(decision.source, DecisionSource), "INVALID_DECISION_SOURCE")
    for value in (
        getattr(decision, name) for name in decision.__dataclass_fields__
        if name not in {"source", "kind"}
    ):
        _require(_text(value), "INVALID_DECISION_PAYLOAD")
    require_current_basis(decision.source.basis, current)


CriterionKind = Literal["machine", "human", "semantic"]


@dataclass(frozen=True, slots=True)
class AcceptanceCriterion:
    criterion_id: str
    kind: CriterionKind
    requirement_ref: str

    def __post_init__(self) -> None:
        _require(_text(self.criterion_id) and _text(self.requirement_ref), "INVALID_ACCEPTANCE_CRITERION")
        _require(self.kind in {"machine", "human", "semantic"}, "INVALID_ACCEPTANCE_CRITERION")


@dataclass(frozen=True, slots=True)
class PlanStep:
    step_id: str
    ordinal: int
    objective: str
    goal_ids: tuple[str, ...]
    depends_on: tuple[str, ...]
    required: bool
    acceptance: tuple[AcceptanceCriterion, ...]
    constraints: frozenset[str]
    capabilities: frozenset[str]


@dataclass(frozen=True, slots=True)
class PlanDocument:
    pointer: PlanPointer
    basis: DecisionBasis
    steps: tuple[PlanStep, ...]


@dataclass(frozen=True, slots=True)
class PlanRequirements:
    goal_ids: frozenset[str]
    acceptance: tuple[AcceptanceCriterion, ...]
    constraints: frozenset[str]
    available_capabilities: frozenset[str]
    max_steps: int


def validate_plan(plan: PlanDocument, requirements: PlanRequirements, current: DecisionBasis) -> tuple[str, ...]:
    """Return stable topological order; this does not accept a business plan."""
    _require(isinstance(plan, PlanDocument) and isinstance(requirements, PlanRequirements), "INVALID_PLAN")
    require_current_basis(plan.basis, current)
    _require(isinstance(plan.pointer, PlanPointer), "INVALID_PLAN_POINTER")
    _require(_integer(requirements.max_steps, 1), "INVALID_PLAN_LIMIT")
    _require(isinstance(plan.steps, tuple) and 0 < len(plan.steps) <= requirements.max_steps, "PLAN_STEP_LIMIT")
    _require(_string_set(requirements.goal_ids) and bool(requirements.goal_ids), "MISSING_REQUIRED_GOALS")
    _require(_string_set(requirements.constraints) and _string_set(requirements.available_capabilities), "INVALID_PLAN_REQUIREMENTS")
    _require(isinstance(requirements.acceptance, tuple) and all(isinstance(item, AcceptanceCriterion) for item in requirements.acceptance), "INVALID_PLAN_REQUIREMENTS")
    _require(all(isinstance(step, PlanStep) for step in plan.steps), "INVALID_PLAN_STEP")
    ids = [step.step_id for step in plan.steps]
    _require(all(_text(value) for value in ids) and len(set(ids)) == len(ids), "DUPLICATE_OR_EMPTY_STEP")
    ordinals = [step.ordinal for step in plan.steps]
    _require(all(_integer(value) for value in ordinals) and len(set(ordinals)) == len(ordinals), "INVALID_STEP_ORDINAL")
    covered_goals: set[str] = set()
    covered_criteria: dict[str, AcceptanceCriterion] = {}
    seen_criteria: dict[str, AcceptanceCriterion] = {}
    required_criteria = {criterion.criterion_id: criterion for criterion in requirements.acceptance}
    _require(len(required_criteria) == len(requirements.acceptance), "DUPLICATE_ACCEPTANCE_CRITERION")
    for step in plan.steps:
        _require(_text(step.objective) and type(step.required) is bool, "INVALID_PLAN_STEP")
        _require(isinstance(step.goal_ids, tuple) and bool(step.goal_ids), "MISSING_STEP_GOALS")
        _require(all(_text(value) for value in step.goal_ids), "INVALID_STEP_GOAL")
        _require(isinstance(step.depends_on, tuple), "INVALID_STEP_DEPENDENCY")
        _require(len(set(step.depends_on)) == len(step.depends_on), "DUPLICATE_STEP_DEPENDENCY")
        _require(all(_text(value) and value in ids and value != step.step_id for value in step.depends_on), "INVALID_STEP_DEPENDENCY")
        _require(_string_set(step.constraints) and requirements.constraints <= step.constraints, "MISSING_REQUIRED_CONSTRAINT")
        _require(_string_set(step.capabilities) and step.capabilities <= requirements.available_capabilities, "PLAN_CAPABILITY_UNAVAILABLE")
        _require(isinstance(step.acceptance, tuple) and bool(step.acceptance), "MISSING_STEP_ACCEPTANCE")
        _require(all(isinstance(item, AcceptanceCriterion) for item in step.acceptance), "INVALID_ACCEPTANCE_CRITERION")
        criterion_ids = [item.criterion_id for item in step.acceptance]
        _require(len(set(criterion_ids)) == len(criterion_ids), "DUPLICATE_ACCEPTANCE_CRITERION")
        for criterion in step.acceptance:
            original = required_criteria.get(criterion.criterion_id)
            _require(original is None or original == criterion, "WEAKENED_ACCEPTANCE_CRITERION")
            previous = seen_criteria.get(criterion.criterion_id)
            _require(previous is None or previous == criterion, "INCONSISTENT_ACCEPTANCE_CRITERION")
            seen_criteria[criterion.criterion_id] = criterion
            if step.required:
                covered_criteria[criterion.criterion_id] = criterion
        if step.required:
            covered_goals.update(step.goal_ids)
    _require(requirements.goal_ids <= covered_goals, "MISSING_REQUIRED_GOALS")
    _require(set(required_criteria) <= covered_criteria.keys(), "MISSING_REQUIRED_ACCEPTANCE")
    ordered: list[str] = []
    remaining = sorted(plan.steps, key=lambda step: step.ordinal)
    while remaining:
        ready = next((step for step in remaining if set(step.depends_on) <= set(ordered)), None)
        _require(ready is not None, "CYCLIC_PLAN")
        assert ready is not None
        ordered.append(ready.step_id)
        remaining.remove(ready)
    return tuple(ordered)


CounterKind = Literal["actor_round", "observation", "replan", "question", "approval_refresh", "report_revision"]


@dataclass(frozen=True, slots=True)
class LoopPolicy:
    policy_id: str
    version: int
    max_events: int
    max_step_rounds: int
    max_no_progress: int
    max_replans: int
    max_repeated_questions: int
    max_approval_refreshes: int
    max_report_revisions: int

    def __post_init__(self) -> None:
        _require(_text(self.policy_id) and all(_integer(value, 1) for value in (
            self.version, self.max_events, self.max_step_rounds, self.max_no_progress,
            self.max_replans, self.max_repeated_questions, self.max_approval_refreshes,
            self.max_report_revisions,
        )), "INVALID_LOOP_POLICY")


@dataclass(frozen=True, slots=True)
class LoopEvent:
    event_id: str
    kind: CounterKind
    step_id: str
    action_digest: str
    preconditions_digest: str
    evidence_digest: str

    def __post_init__(self) -> None:
        _require(self.kind in {"actor_round", "observation", "replan", "question", "approval_refresh", "report_revision"}, "INVALID_COUNTER_KIND")
        _require(all(_text(value) for value in (
            self.event_id, self.step_id, self.action_digest,
            self.preconditions_digest, self.evidence_digest,
        )), "INVALID_COUNTER_EVENT")


@dataclass(frozen=True, slots=True)
class LoopState:
    run_id: str
    policy_id: str
    policy_version: int
    events: tuple[LoopEvent, ...] = ()


@dataclass(frozen=True, slots=True)
class LoopUpdate:
    state: LoopState
    replayed: bool
    limits_reached: frozenset[str]


def _loop_counts(events: tuple[LoopEvent, ...], *, step_id: str | None = None) -> dict[str, int]:
    rounds: Counter[str] = Counter()
    questions: Counter[str] = Counter()
    no_progress: Counter[str] = Counter()
    previous: dict[str, tuple[str, str]] = {}
    kinds: Counter[str] = Counter()
    for event in events:
        kinds[event.kind] += 1
        if event.kind == "actor_round":
            rounds[event.step_id] += 1
        elif event.kind == "question":
            questions[event.action_digest] += 1
        elif event.kind == "observation":
            evidence = (event.preconditions_digest, event.evidence_digest)
            no_progress[event.step_id] = no_progress[event.step_id] + 1 if previous.get(event.step_id) == evidence else 0
            previous[event.step_id] = evidence
    return {
        "events": len(events),
        "step_rounds": max(rounds.values(), default=0) if step_id is None else rounds[step_id],
        "no_progress": max(no_progress.values(), default=0) if step_id is None else no_progress[step_id],
        "replans": kinds["replan"],
        "repeated_questions": max(questions.values(), default=0),
        "approval_refreshes": kinds["approval_refresh"],
        "report_revisions": kinds["report_revision"],
    }


def _validate_loop_state(state: LoopState, policy: LoopPolicy) -> None:
    _require(_text(state.run_id) and state.policy_id == policy.policy_id and _integer(state.policy_version, 1) and state.policy_version == policy.version, "LOOP_POLICY_MISMATCH")
    _require(isinstance(state.events, tuple) and len(state.events) <= policy.max_events, "INVALID_LOOP_STATE")
    _require(all(isinstance(item, LoopEvent) for item in state.events), "INVALID_LOOP_STATE")
    _require(len({item.event_id for item in state.events}) == len(state.events), "DUPLICATE_COUNTER_EVENT")


def _loop_limits(policy: LoopPolicy) -> dict[str, int]:
    return {
        "events": policy.max_events, "step_rounds": policy.max_step_rounds,
        "no_progress": policy.max_no_progress, "replans": policy.max_replans,
        "repeated_questions": policy.max_repeated_questions,
        "approval_refreshes": policy.max_approval_refreshes,
        "report_revisions": policy.max_report_revisions,
    }


def loop_limits_reached(state: LoopState, policy: LoopPolicy, *, step_id: str | None) -> frozenset[str]:
    """Inspect persistent limits before work; local limits belong to one step."""
    _validate_loop_state(state, policy)
    _require(step_id is None or _text(step_id), "INVALID_COUNTER_STEP")
    limits = _loop_limits(policy)
    counts = _loop_counts(state.events)
    _require(all(counts[key] <= limit for key, limit in limits.items()), "LOOP_LIMIT_EXCEEDED")
    if step_id is not None:
        counts = _loop_counts(state.events, step_id=step_id)
    else:
        counts = {key: value for key, value in counts.items() if key not in {"step_rounds", "no_progress"}}
    return frozenset(key for key, value in counts.items() if value >= limits[key])


def record_loop_event(state: LoopState, event: LoopEvent, policy: LoopPolicy) -> LoopUpdate:
    """Compute an immutable update for runtime to commit with its stable action.

    The runtime persists the returned state atomically with its action record.
    Replanning changes neither the policy nor prior events. Event IDs belong to
    runtime actions, never wrapper invocations or model-provided random IDs.
    """
    _validate_loop_state(state, policy)
    _require(isinstance(event, LoopEvent), "INVALID_LOOP_STATE")
    prior = next((item for item in state.events if item.event_id == event.event_id), None)
    _require(prior is None or prior == event, "COUNTER_EVENT_CONFLICT")
    events = state.events if prior else (*state.events, event)
    counts = _loop_counts(events)
    limits = _loop_limits(policy)
    _require(all(counts[key] <= limit for key, limit in limits.items()), "LOOP_LIMIT_EXCEEDED")
    updated = state if prior else LoopState(state.run_id, state.policy_id, state.policy_version, events)
    local_counts = _loop_counts(events, step_id=event.step_id)
    return LoopUpdate(updated, prior is not None, frozenset(key for key, limit in limits.items() if local_counts[key] >= limit))
