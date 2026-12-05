"""Design types for the proposed graphs, not released wire contracts.

Only JSON-compatible values belong in these types. Runtime validation, database
transactions and LangGraph node implementations are intentionally not supplied.
"""

from __future__ import annotations

from typing import Literal, TypedDict


Role = Literal["planner", "actor", "evaluator", "reporter", "compactor"]
PermissionPreset = Literal["deny", "ask", "allow"]


class ArtifactRef(TypedDict):
    artifact_id: str
    sha256: str
    size_bytes: int
    classification: Literal["restricted_raw", "redacted_projection"]


class ToolIdentity(TypedDict):
    tool_id: str
    version: int


class ToolRef(ToolIdentity):
    definition_digest: str
    definition_ref: ArtifactRef


class ToolCatalogSnapshot(TypedDict):
    catalog_id: str
    version: int
    catalog_digest: str
    manifest_ref: ArtifactRef


class ExecutionPolicySnapshot(TypedDict):
    policy_id: str
    version: int
    preset: PermissionPreset
    execution_mode: Literal["controlled_local", "isolated_container"]
    execution_policy_digest: str
    snapshot_ref: ArtifactRef


class RunIdentity(TypedDict):
    run_id: str
    session_id: str
    workspace_id: str
    graph_thread_id: str
    execution_epoch: int
    graph_version: str
    state_schema_version: int


class ConfirmedInput(TypedDict):
    applied_input_seq: int
    context_revision: int
    confirmation_ref: ArtifactRef | None


class GraphInputCursor(TypedDict):
    applied_input_seq: int
    context_revision: int
    last_batch_id: str | None


class InputBatch(TypedDict):
    batch_id: str
    execution_epoch: int
    expected_applied_input_seq: int
    from_seq: int
    to_seq: int
    previous_context_revision: int
    context_revision: int
    input_ids_hash: str
    inputs_ref: ArtifactRef


class SourceGuard(TypedDict):
    assembly_id: str
    source_validity_digest: str
    manifest_ref: ArtifactRef


class PlanPointer(TypedDict):
    plan_id: str
    version: int
    plan_ref: ArtifactRef


class StepPointer(TypedDict):
    plan: PlanPointer
    step_id: str
    ordinal: int


class DecisionBasis(TypedDict):
    run_id: str
    execution_epoch: int
    inputs: ConfirmedInput
    sources: SourceGuard
    plan: PlanPointer | None
    step: StepPointer | None
    evidence_digest: str


class DecisionSource(TypedDict):
    basis: DecisionBasis
    model_step_id: str
    attempt_id: str
    response_ref: ArtifactRef


class PlanStep(TypedDict):
    step_id: str
    ordinal: int
    objective: str
    depends_on: list[str]
    required: bool
    acceptance_criteria_ref: ArtifactRef
    constraints_ref: ArtifactRef


class PlanDocument(TypedDict):
    plan_id: str
    version: int
    basis: DecisionBasis
    parent: PlanPointer | None
    goals_ref: ArtifactRef
    steps: list[PlanStep]
    replan_reason_ref: ArtifactRef | None


class PlannedCall(TypedDict):
    call_id: str
    provider_call_id: str
    ordinal: int
    tool: ToolRef
    arguments_ref: ArtifactRef
    arguments_hash: str
    preconditions_ref: ArtifactRef
    execution_policy_digest: str
    basis: DecisionBasis


class ToolPermissionBinding(TypedDict):
    call_id: str
    tool: ToolRef
    arguments_hash: str
    target_identity_hash: str
    preconditions_hash: str
    execution_policy_digest: str
    basis: DecisionBasis


class PolicyAuthorization(TypedDict):
    kind: Literal["policy"]
    decision_ref: ArtifactRef


class ApprovalAuthorization(TypedDict):
    kind: Literal["approval"]
    approval_id: str
    approval_revision: int
    binding_hash: str
    decision_ref: ArtifactRef
    expires_at: str | None


ToolAuthorization = PolicyAuthorization | ApprovalAuthorization


class BoundPolicyDecision(TypedDict):
    binding: ToolPermissionBinding
    reason_code: str
    evidence_ref: ArtifactRef


class ToolAllowed(BoundPolicyDecision):
    kind: Literal["allow"]
    authorization: ToolAuthorization


class ToolApprovalRequired(BoundPolicyDecision):
    kind: Literal["require_approval"]
    request_ref: ArtifactRef


class ToolDenied(BoundPolicyDecision):
    kind: Literal["deny"]


class ToolPolicyStale(TypedDict):
    kind: Literal["stale"]
    reason_ref: ArtifactRef


class ToolPolicyFault(TypedDict):
    kind: Literal["fault"]
    fault: Fault


ToolPolicyDecision = ToolAllowed | ToolApprovalRequired | ToolDenied
ToolPolicyResult = ToolPolicyDecision | ToolPolicyStale | ToolPolicyFault


class ToolGroup(TypedDict):
    group_id: str
    source: DecisionSource
    assistant_message_id: str
    calls: list[PlannedCall]
    next_ordinal: int
    results_ref: ArtifactRef


class PlanProposal(DecisionSource):
    kind: Literal["plan_proposal"]
    proposal_ref: ArtifactRef


class QuestionProposal(DecisionSource):
    kind: Literal["ask_question"]
    question_key: str
    proposal_ref: ArtifactRef


class ToolDecision(DecisionSource):
    kind: Literal["tool_calls"]
    group: ToolGroup


class StepCandidate(DecisionSource):
    kind: Literal["step_candidate"]
    candidate_ref: ArtifactRef


class ReplanRequest(DecisionSource):
    kind: Literal["replan_request"]
    reason_ref: ArtifactRef


class AcceptStep(DecisionSource):
    kind: Literal["accept_step"]
    acceptance_ref: ArtifactRef


class ContinueStep(DecisionSource):
    kind: Literal["continue_step"]
    gaps_ref: ArtifactRef


class ReplanDecision(DecisionSource):
    kind: Literal["replan"]
    reason_ref: ArtifactRef


class FinalReport(DecisionSource):
    kind: Literal["final_report"]
    report_ref: ArtifactRef


class SummaryCandidate(DecisionSource):
    kind: Literal["summary_candidate"]
    compaction_id: str
    summary_ref: ArtifactRef
    coverage_ref: ArtifactRef


PlannerDecision = PlanProposal | QuestionProposal
ActorDecision = ToolDecision | QuestionProposal | StepCandidate | ReplanRequest
EvaluationDecision = AcceptStep | ContinueStep | ReplanDecision | QuestionProposal
RoleDecision = PlannerDecision | ActorDecision | EvaluationDecision | FinalReport | SummaryCandidate


class ModelRequest(TypedDict):
    role: Role
    model_step_id: str
    expected_step_version: int
    basis: DecisionBasis
    input_ref: ArtifactRef
    input_hash: str
    profile_ref: ArtifactRef
    output_schema_ref: ArtifactRef
    tool_catalog: ToolCatalogSnapshot
    tool_exposure_ref: ArtifactRef
    max_output_tokens: int


class AcceptedModel(TypedDict):
    kind: Literal["accepted"]
    decision: RoleDecision


class RetryModel(TypedDict):
    kind: Literal["retry_wait"]
    model_step_id: str
    retired_attempt_id: str
    retry_at: str
    retirement_ref: ArtifactRef


class StaleModel(TypedDict):
    kind: Literal["stale"]
    model_step_id: str
    reason_ref: ArtifactRef


class UnavailableModel(TypedDict):
    kind: Literal["unavailable"]
    model_step_id: str
    reason_ref: ArtifactRef


ModelOutcome = AcceptedModel | RetryModel | StaleModel | UnavailableModel


class QuestionWait(TypedDict):
    kind: Literal["question"]
    question_id: str
    question_revision: int
    basis: DecisionBasis
    wait_ref: ArtifactRef


class ApprovalWait(TypedDict):
    kind: Literal["approval"]
    approval_id: str
    approval_revision: int
    call_id: str
    basis: DecisionBasis
    permission_binding: ToolPermissionBinding
    wait_ref: ArtifactRef


WaitBinding = QuestionWait | ApprovalWait


class ResumeIntentSource(TypedDict):
    intent_id: str
    expected_checkpoint_ref: str
    expected_interrupt_ref: str
    payload_ref: ArtifactRef


class QuestionResumeIntent(ResumeIntentSource):
    kind: Literal["answer", "withdraw"]
    binding: QuestionWait


class ApprovalResumeIntent(ResumeIntentSource):
    kind: Literal["decision", "refresh", "withdraw"]
    binding: ApprovalWait


ResumeIntent = QuestionResumeIntent | ApprovalResumeIntent


class WaitResult(TypedDict):
    kind: Literal["consumed", "unentered_withdrawal"]
    binding: WaitBinding
    consumption_ref: ArtifactRef


class Observation(TypedDict):
    observation_id: str
    call_id: str
    result: Literal["succeeded", "failed", "cancelled", "not_executed"]
    tool_result_ref: ArtifactRef
    evidence_ref: ArtifactRef
    before_manifest_ref: ArtifactRef | None
    after_manifest_ref: ArtifactRef | None
    validation_refs: list[ArtifactRef]


class CompactionCursor(TypedDict):
    compaction_id: str
    phase: Literal["prepared", "ready", "checkpoint_linked", "adopted", "superseded", "failed"]
    task_ref: ArtifactRef
    source_set_hash: str
    basis: DecisionBasis
    return_role: Literal["planner", "actor", "evaluator", "reporter"]
    return_request_ref: ArtifactRef
    candidate_ref: ArtifactRef | None
    adoption_evidence_ref: ArtifactRef | None


class LoopView(TypedDict):
    policy_ref: ArtifactRef
    counters_ref: ArtifactRef
    counters_version: int


class CompletionCandidate(TypedDict):
    completion_id: str
    basis: DecisionBasis
    report_ref: ArtifactRef
    acceptance_ref: ArtifactRef
    validation_status: Literal["passed", "failed", "inconclusive", "not_run"]


class Fault(TypedDict):
    kind: Literal["failure", "recovery_required", "storage_fault"]
    code: str
    evidence_ref: ArtifactRef | None


class Boundary(TypedDict):
    boundary_id: str
    reason: Literal["prepared_model", "model_finished", "tool_finished", "input_confirmation", "compaction_adoption", "completion"]
    evidence_ref: ArtifactRef


class GraphFrame(TypedDict):
    identity: RunIdentity
    execution_policy: ExecutionPolicySnapshot
    tool_catalog: ToolCatalogSnapshot
    confirmed: ConfirmedInput
    graph_input: GraphInputCursor
    initial_context_ref: ArtifactRef
    plan: PlanPointer | None
    step: StepPointer | None
    messages_ref: ArtifactRef
    observations_ref: ArtifactRef
    acceptance_ref: ArtifactRef
    loop: LoopView


class SyncResult(TypedDict):
    frame: GraphFrame
    changed: bool
    invalidation_ref: ArtifactRef | None


class PlanAccepted(TypedDict):
    kind: Literal["plan_accepted"]
    plan: PlanPointer


class NeedsSync(TypedDict):
    kind: Literal["needs_sync"]
    reason_ref: ArtifactRef


PlanningResult = PlanAccepted | QuestionProposal | NeedsSync
StepResult = AcceptStep | ReplanRequest | ReplanDecision | NeedsSync


class Finalized(TypedDict):
    kind: Literal["completion_candidate"]
    candidate: CompletionCandidate


FinalizeResult = Finalized | NeedsSync


class RunInput(TypedDict):
    identity: RunIdentity
    initial_context_ref: ArtifactRef
    policy_ref: ArtifactRef
    execution_policy: ExecutionPolicySnapshot
    tool_catalog: ToolCatalogSnapshot


class RunState(RunInput):
    frame: GraphFrame
    plan_readiness: Literal["plan", "execute", "finalize", "blocked", "invalid"] | None
    planning_result: PlanningResult | None
    step_result: StepResult | None
    human_result: WaitResult | None
    finalize_result: FinalizeResult | None
    completion: CompletionCandidate | None
    replan_reason_ref: ArtifactRef | None
    boundary: Boundary | None
    fault: Fault | None


class RunOutput(TypedDict):
    completion: CompletionCandidate | None


class RunUpdate(TypedDict, total=False):
    frame: GraphFrame
    plan_readiness: Literal["plan", "execute", "finalize", "blocked", "invalid"] | None
    planning_result: PlanningResult | None
    step_result: StepResult | None
    human_result: WaitResult | None
    finalize_result: FinalizeResult | None
    completion: CompletionCandidate | None
    replan_reason_ref: ArtifactRef | None
    boundary: Boundary | None
    fault: Fault | None


class InputSyncInput(TypedDict):
    frame: GraphFrame


class InputSyncOutput(TypedDict):
    sync_result: SyncResult


class InputSyncState(InputSyncInput, InputSyncOutput):
    pending_batch: InputBatch | None
    checkpoint_evidence_ref: ArtifactRef | None
    confirmation_ref: ArtifactRef | None
    pending_input_status: Literal["none", "pending"] | None
    confirmation_status: Literal["confirmed", "fault"] | None


class ContextInput(TypedDict):
    frame: GraphFrame
    role: Role
    request_ref: ArtifactRef


class ContextOutput(TypedDict):
    context_result: ContextReady | NeedsSync


class ContextReady(TypedDict):
    kind: Literal["ready"]
    model_request: ModelRequest


class ContextState(ContextInput, ContextOutput):
    selection_ref: ArtifactRef | None
    input_draft_ref: ArtifactRef | None
    compaction: CompactionCursor | None
    return_request_ref: ArtifactRef | None
    model_request: ModelRequest | None
    compaction_result: CompactionReady | CompactionUnavailable | NeedsSync | None
    basis_status: Literal["valid", "stale", "fault"] | None
    capacity_result: Literal["ready", "compact", "stale", "fault"] | None
    adoption_required: bool


class ModelCallInput(TypedDict):
    model_request: ModelRequest


class ModelCallOutput(TypedDict):
    model_outcome: ModelOutcome


class ModelCallState(ModelCallInput, ModelCallOutput):
    current_attempt_id: str | None
    attempt_result_ref: ArtifactRef | None


class PlanningInput(TypedDict):
    frame: GraphFrame
    replan_reason_ref: ArtifactRef | None


class PlanningOutput(TypedDict):
    planning_result: PlanningResult


class PlanningState(PlanningInput, PlanningOutput):
    context_result: ContextReady | NeedsSync | None
    model_request: ModelRequest | None
    decision: PlannerDecision | None
    validation_ref: ArtifactRef | None
    feedback_ref: ArtifactRef | None
    model_outcome: ModelOutcome | None
    plan_validity: Literal["valid", "feedback", "stale", "fault"] | None


class StepInput(TypedDict):
    frame: GraphFrame


class StepOutput(TypedDict):
    frame: GraphFrame
    step_result: StepResult


class StepState(StepInput):
    step_result: StepResult
    context_result: ContextReady | NeedsSync | None
    model_request: ModelRequest | None
    actor_decision: ActorDecision | None
    tool_result: ToolCycleOutput | None
    evaluation: EvaluationDecision | NeedsSync | None
    wait_result: WaitResult | None
    model_outcome: ModelOutcome | None
    basis_status: Literal["valid", "stale"] | None
    progress_result: Literal["continue", "evaluate", "stale", "fault"] | None


class ToolCycleInput(TypedDict):
    frame: GraphFrame
    group: ToolGroup


class ToolCycleOutput(TypedDict):
    closed_group_ref: ArtifactRef
    observations_ref: ArtifactRef
    messages_ref: ArtifactRef
    invalidation_ref: ArtifactRef | None


class ToolCycleState(ToolCycleInput, ToolCycleOutput):
    current_call: PlannedCall | None
    wait_result: WaitResult | None
    reservation_ref: ArtifactRef | None
    tool_result_ref: ArtifactRef | None
    policy_result: ToolPolicyResult | None
    wait_basis: Literal["valid", "stale", "fault"] | None
    result_certainty: Literal["known", "unknown"] | None
    group_route: Literal["next", "stale", "closed"] | None


class HumanInput(TypedDict):
    frame: GraphFrame
    request_ref: ArtifactRef


class HumanOutput(TypedDict):
    wait_result: WaitResult


class HumanState(HumanInput, HumanOutput):
    wait_binding: WaitBinding | None
    resume_intent: ResumeIntent | None
    wait_route: Literal["withdrawn_unentered", "wait"] | None
    entry_outcome: Literal["withdrawn_unentered", "consumed"] | None


class EvaluationInput(TypedDict):
    frame: GraphFrame
    trigger: Literal["step_candidate", "progress_limit"]
    candidate_ref: ArtifactRef | None


class EvaluationOutput(TypedDict):
    evaluation: EvaluationDecision | NeedsSync


class EvaluationState(EvaluationInput, EvaluationOutput):
    context_result: ContextReady | NeedsSync | None
    evidence_check_ref: ArtifactRef | None
    model_request: ModelRequest | None
    evaluation_check_ref: ArtifactRef | None
    model_outcome: ModelOutcome | None


class FinalizeInput(TypedDict):
    frame: GraphFrame


class FinalizeOutput(TypedDict):
    finalize_result: FinalizeResult


class FinalizeState(FinalizeInput, FinalizeOutput):
    context_result: ContextReady | NeedsSync | None
    completion_check_ref: ArtifactRef | None
    model_request: ModelRequest | None
    report: FinalReport | None
    feedback_ref: ArtifactRef | None
    model_outcome: ModelOutcome | None
    completion_basis: Literal["valid", "stale", "fault"] | None
    report_validity: Literal["valid", "feedback", "stale", "fault"] | None


class CompactionInput(TypedDict):
    frame: GraphFrame
    cursor: CompactionCursor


class CompactionReady(TypedDict):
    kind: Literal["ready"]
    cursor: CompactionCursor


class CompactionUnavailable(TypedDict):
    kind: Literal["unavailable"]
    cursor: CompactionCursor
    reason_ref: ArtifactRef


class CompactionOutput(TypedDict):
    compaction_result: CompactionReady | CompactionUnavailable | NeedsSync


class CompactionState(CompactionInput, CompactionOutput):
    model_request: ModelRequest | None
    summary: SummaryCandidate | None
    validation_ref: ArtifactRef | None
    model_outcome: ModelOutcome | None
    phase_route: Literal["prepared", "ready", "stale", "unavailable", "fault"] | None
    summary_validity: Literal["valid", "invalid"] | None
