"""Candidate B-owned agent capability values; no graph framework imports.

A implements transactional business semantics and reviews publication. These
protocols require only immutable values, ordinary Python types and async calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from devflow.agent.decisions import (
    AcceptStep, DecisionBasis, FinalReport, LoopPolicy, LoopState, LoopUpdate,
    PlanDocument, PlanProposal, PlanRequirements, QuestionProposal,
    ReplanDecision, ReplanRequest, RoleDecision,
)
from devflow.context.ports import Role
from devflow.agent.state.ports import GraphIdentity, GraphPosition, WaitBinding

class WaitProtocolError(ValueError):
    pass


def _identifier(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 512


@dataclass(frozen=True, slots=True)
class WaitRequest:
    request_id: str
    kind: Literal["approval", "question"]
    proposal_ref: str
    based_input_seq: int
    context_revision: int

    def __post_init__(self) -> None:
        if (
            not all(_identifier(value) for value in (self.request_id, self.proposal_ref))
            or self.kind not in {"approval", "question"}
            or any(type(value) is not int or value < 0 for value in (
                self.based_input_seq, self.context_revision,
            ))
        ):
            raise WaitProtocolError("Invalid wait request")


@dataclass(frozen=True, slots=True)
class WaitEntry:
    binding: WaitBinding
    dispatch_id: str
    outcome: Literal["enter", "withdrawn_unentered"]
    evidence_ref: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.binding, WaitBinding)
            or not all(_identifier(value) for value in (self.dispatch_id, self.evidence_ref))
            or self.outcome not in {"enter", "withdrawn_unentered"}
        ):
            raise WaitProtocolError("Invalid wait-entry evidence")


@dataclass(frozen=True, slots=True)
class WaitConsumption:
    binding: WaitBinding
    intent_id: str
    kind: Literal["decision", "answer", "refresh", "withdraw"]
    payload_ref: str

    def __post_init__(self) -> None:
        if not isinstance(self.binding, WaitBinding):
            raise WaitProtocolError("Invalid wait binding")
        allowed = {"decision", "refresh", "withdraw"} if self.binding.kind == "approval" else {"answer", "withdraw"}
        if self.kind not in allowed or not all(_identifier(value) for value in (self.intent_id, self.payload_ref)):
            raise WaitProtocolError("Invalid wait consumption")


WaitRoute = Literal["proceed", "input_sync", "paused", "stopping", "recovery_required"]


class HumanRuntime(Protocol):
    async def prepare_wait(self, identity: GraphIdentity, request: WaitRequest) -> WaitBinding:
        """Idempotently prepare the same request after checking its current basis."""
        ...

    async def recheck_wait_entry(
        self, identity: GraphIdentity, request: WaitRequest, binding: WaitBinding,
        position: GraphPosition,
    ) -> WaitEntry:
        """Atomically arbitrate entry against withdrawal, expiry and input changes.

        Position is the verified original advance cursor, including root/child
        checkpoints, namespaces and tasks. Runtime binds entry to that position.
        An unentered result references coordinator evidence from the previous
        parked boundary, with no earlier in-flight resume or uncertain writer.
        It never asserts that the node's currently executing driver is stopped.
        """
        ...

    async def inspect_wait_entry(
        self, identity: GraphIdentity, entry: WaitEntry, position: GraphPosition,
    ) -> WaitEntry:
        """Reconcile a dispatched entry before interrupt or its reentry.

        Once a real interrupt exists or a resume was dispatched, return enter for
        that original dispatch even when the business wait is now withdrawn.
        """
        ...

    async def settle_unentered_wait(self, identity: GraphIdentity, entry: WaitEntry) -> None:
        """Record an unentered result against the already verified parked origin.

        This is not writer-stop evidence. Final release/withdrawal confirmation
        requires the coordinator's subsequent persisted boundary and drain check.
        """
        ...

    async def after_wait(
        self, identity: GraphIdentity, request: WaitRequest,
        consumption: WaitConsumption | None, entry: WaitEntry,
    ) -> WaitRoute:
        """Require runtime-confirmed durable consumption, then read control facts.

        The coordinator confirms the graph receipt at the preceding checkpoint
        boundary. Stop/recovery takes priority over pause, input sync and proceed.
        This method does not authorize a subsequent tool or model request.
        """
        ...


class ModelGraphError(ValueError):
    pass


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 512


@dataclass(frozen=True, slots=True)
class ModelRoleRequest:
    request_id: str
    role: Role
    purpose_ref: str

    def __post_init__(self) -> None:
        if self.role not in {"planner", "actor", "evaluator", "reporter", "compactor"} or not all(
            _text(value) for value in (self.request_id, self.purpose_ref)
        ):
            raise ModelGraphError("Invalid model role request")


@dataclass(frozen=True, slots=True)
class PreparedModelStep:
    request_id: str
    model_step_id: str
    role: Role
    input_ref: str
    input_sha256: str

    def __post_init__(self) -> None:
        if (
            not all(_text(value) for value in (self.request_id, self.model_step_id, self.input_ref))
            or self.role not in {"planner", "actor", "evaluator", "reporter", "compactor"}
            or not isinstance(self.input_sha256, str) or len(self.input_sha256) != 64
            or any(char not in "0123456789abcdef" for char in self.input_sha256)
        ):
            raise ModelGraphError("Invalid prepared model step")


@dataclass(frozen=True, slots=True)
class ModelOutcome:
    model_step_id: str
    kind: Literal["accepted", "stale", "unavailable", "retry_wait", "fault"]
    attempt_id: str | None = None
    response_ref: str | None = None
    retry_ref: str | None = None
    error_code: str | None = None

    def __post_init__(self) -> None:
        if not _text(self.model_step_id) or self.kind not in {"accepted", "stale", "unavailable", "retry_wait", "fault"}:
            raise ModelGraphError("Invalid model outcome")
        if self.kind == "accepted":
            valid = _text(self.attempt_id) and _text(self.response_ref) and self.retry_ref is None and self.error_code is None
        elif self.kind == "retry_wait":
            valid = _text(self.attempt_id) and _text(self.retry_ref) and self.response_ref is None and _text(self.error_code)
        else:
            valid = self.response_ref is None and self.retry_ref is None and _text(self.error_code) and (self.attempt_id is None or _text(self.attempt_id))
        if not valid:
            raise ModelGraphError("Model outcome fields do not match its kind")


class ModelCallRuntime(Protocol):
    async def prepare_model_step(self, identity: GraphIdentity, request: ModelRoleRequest) -> PreparedModelStep:
        """Idempotently freeze ContextBuilder output under the original request ID."""
        ...

    async def request_model_once(self, identity: GraphIdentity, step: PreparedModelStep) -> ModelOutcome:
        """Use A's Gateway once or return the already adopted original response.

        This call must never spawn an untracked attempt or sleep through retries.
        It validates completion, settles available usage and persists the result.
        """
        ...

    async def model_retry_ready(self, identity: GraphIdentity, step: PreparedModelStep, outcome: ModelOutcome) -> bool:
        """Check time, original-attempt retirement and fresh admission; do not sleep."""
        ...

    async def load_role_decision(self, identity: GraphIdentity, outcome: ModelOutcome) -> RoleDecision:
        """Resolve the already adopted immutable response into its typed decision.

        Reading an existing registered decision does not reapply its effect.
        A changed plan head must not prevent reading that original decision;
        current_decision_basis separately checks whether it can act now.
        """
        ...

    async def current_decision_basis(self, identity: GraphIdentity, step: PreparedModelStep) -> DecisionBasis:
        """Read current facts and verify SourceGuard expiry/revocation independently."""
        ...


class ToolCycleError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ToolGroup:
    group_ref: str
    call_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if (
            not _text(self.group_ref) or not isinstance(self.call_ids, tuple)
            or not self.call_ids or not all(_text(value) for value in self.call_ids)
            or len(set(self.call_ids)) != len(self.call_ids)
        ):
            raise ToolCycleError("Invalid immutable tool group")


@dataclass(frozen=True, slots=True)
class ToolCallState:
    call_id: str
    kind: Literal["execute", "approval", "known", "denied", "stale", "unknown"]
    evidence_ref: str
    wait_request: WaitRequest | None = None

    def __post_init__(self) -> None:
        if not _text(self.call_id) or not _text(self.evidence_ref) or self.kind not in {"execute", "approval", "known", "denied", "stale", "unknown"}:
            raise ToolCycleError("Invalid tool call state")
        if self.kind == "approval":
            valid = isinstance(self.wait_request, WaitRequest) and self.wait_request.kind == "approval"
        else:
            valid = self.wait_request is None
        if not valid:
            raise ToolCycleError("Tool call wait does not match disposition")


@dataclass(frozen=True, slots=True)
class ToolObservation:
    call_id: str
    kind: Literal["known", "stale", "unknown"]
    evidence_ref: str

    def __post_init__(self) -> None:
        if not _text(self.call_id) or not _text(self.evidence_ref) or self.kind not in {"known", "stale", "unknown"}:
            raise ToolCycleError("Invalid tool observation")


class ToolCycleRuntime(HumanRuntime, Protocol):
    async def load_tool_group(self, identity: GraphIdentity, group_ref: str) -> ToolGroup:
        """Read the immutable adopted group without granting execution permission.

        Read original identities even if their sources no longer permit new work,
        so inspection can recover existing outcomes before considering new calls.
        """
        ...

    async def inspect_tool_call(self, identity: GraphIdentity, group: ToolGroup, call_id: str) -> ToolCallState:
        """Resolve existing outcomes before checking basis/policy for new work.

        A denied revision remains denied. Unknown side effects remain unknown;
        neither is translated to a fresh execute disposition on graph reentry.
        """
        ...

    async def execute_tool_once(self, identity: GraphIdentity, group: ToolGroup, call: ToolCallState) -> ToolObservation:
        """Use A's ToolGateway for one call, including reservation and observation.

        The Gateway rechecks policy, source validity and admission atomically.
        It must reconcile existing reservations and never blindly replay a call.
        Reentry can resume this node without repeating inspect_tool_call, so this
        method must also reuse an existing outcome before preparing execution.
        """
        ...

    async def record_tool_denied(self, identity: GraphIdentity, group: ToolGroup, call: ToolCallState) -> ToolObservation:
        """Idempotently record not_executed; retain the real denied ledger state."""
        ...

    async def close_tool_group(self, identity: GraphIdentity, group: ToolGroup) -> None:
        """Close only unreserved remaining calls after new input invalidated them."""
        ...

    async def verify_tool_group(self, identity: GraphIdentity, group: ToolGroup) -> str:
        """Require one persisted result per original call and return group evidence."""
        ...


class RunGraphError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class PlanSnapshot:
    """Selection view of the immutable plan and its freshly rechecked basis.

    When a plan exists, current_basis verifies its original assembly against
    current runtime facts. It is not a replacement with the latest role's
    assembly. Each role decision has its own current_decision_basis check.
    """

    plan: PlanDocument | None
    requirements: PlanRequirements
    current_basis: DecisionBasis
    accepted_step_ids: frozenset[str]


@dataclass(frozen=True, slots=True)
class AcceptanceEvidence:
    criterion_id: str
    kind: Literal["machine", "human", "semantic"]
    status: Literal["passed", "failed", "inconclusive", "not_run"]
    current: bool
    evidence_ref: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.criterion_id, str) or not self.criterion_id.strip()
            or not isinstance(self.evidence_ref, str) or not self.evidence_ref.strip()
            or type(self.current) is not bool
            or self.kind not in {"machine", "human", "semantic"}
            or self.status not in {"passed", "failed", "inconclusive", "not_run"}
        ):
            raise RunGraphError("Invalid acceptance evidence")


@dataclass(frozen=True, slots=True)
class ObservationProgress:
    action_digest: str
    preconditions_digest: str
    evidence_digest: str

    def __post_init__(self) -> None:
        if any(not isinstance(value, str) or len(value) != 64 or any(char not in "0123456789abcdef" for char in value) for value in (
            self.action_digest, self.preconditions_digest, self.evidence_digest,
        )):
            raise RunGraphError("Observation progress requires canonical digests")


class AgentRuntime(ModelCallRuntime, ToolCycleRuntime, Protocol):
    async def require_confirmed_inputs(
        self, identity: GraphIdentity, cursor: dict[str, int], batch: dict[str, Any] | None,
    ) -> Literal["ready", "pending", "paused", "stopping", "recovery_required"]:
        """Reconcile old observations and require A's confirmation of graph input writes.

        Pending means return to input_sync for GraphAdapter.apply_inputs. No user
        message is appended by a model node or by human interrupt consumption.
        """
        ...

    async def plan_snapshot(self, identity: GraphIdentity) -> PlanSnapshot:
        """Return current plan/evidence; invalidate obsolete acceptances before return."""
        ...

    async def prepare_role_request(
        self, identity: GraphIdentity, role: Role, trigger_ref: str, step_id: str | None,
    ) -> ModelRoleRequest:
        """Persist a stable role request using the trigger and current input basis."""
        ...

    async def load_plan_proposal(self, identity: GraphIdentity, decision: PlanProposal) -> PlanDocument:
        ...

    async def accept_plan(self, identity: GraphIdentity, decision: PlanProposal, plan: PlanDocument) -> str:
        """Conditionally publish the validated plan after a fresh transactional check."""
        ...

    async def prepare_question(self, identity: GraphIdentity, decision: QuestionProposal) -> WaitRequest:
        ...

    async def question_comparison_digest(self, identity: GraphIdentity, decision: QuestionProposal) -> str:
        """Return the versioned content digest of the original registered proposal.

        Use role_output.question_comparison_digest on verified original content.
        Counter persistence must recheck those bytes in its committing transaction.
        Assigned question keys and source context do not determine comparison.
        """
        ...

    async def acceptance_evidence(self, identity: GraphIdentity, decision: AcceptStep) -> tuple[AcceptanceEvidence, ...]:
        ...

    async def accept_step(self, identity: GraphIdentity, decision: AcceptStep) -> str:
        """Recheck evidence/basis and conditionally persist the accepted step."""
        ...

    async def record_replan(self, identity: GraphIdentity, decision: ReplanDecision | ReplanRequest) -> str:
        """Idempotently supersede pending work; preserve actual execution and counts."""
        ...

    async def committed_replan(self, identity: GraphIdentity, step: PreparedModelStep,
                               decision: ReplanDecision | ReplanRequest) -> str | None:
        """Read an exact original receipt, or None if the replan has not committed.

        Check execution identity, the exact prepared step and full registered
        decision even after its own plan invalidation. No new action is admitted.
        """
        ...

    async def completion_ready(self, identity: GraphIdentity) -> bool:
        """Check original goals, current global evidence and all required acceptance."""
        ...

    async def stage_completion(self, identity: GraphIdentity, decision: FinalReport) -> str:
        """Persist a candidate only; validate report facts and recheck all basis."""
        ...

    async def loop_snapshot(self, identity: GraphIdentity) -> tuple[LoopState, LoopPolicy]:
        ...

    async def persist_loop_update(self, identity: GraphIdentity, previous: LoopState, update: LoopUpdate) -> None:
        """CAS the authoritative counters with their stable source action facts."""
        ...

    async def observation_progress(self, identity: GraphIdentity, group_ref: str, evidence_ref: str) -> ObservationProgress:
        """Verify original mapping, complete group results and current source facts.

        The graph counts group_ref + ':observation' once. Counter persistence
        must recheck this same group/result binding in its committing transaction.
        """
        ...


__all__ = [
    "AcceptanceEvidence",
    "AgentRuntime",
    "HumanRuntime",
    "ModelCallRuntime",
    "ModelGraphError",
    "ModelOutcome",
    "ModelRoleRequest",
    "ObservationProgress",
    "PlanSnapshot",
    "PreparedModelStep",
    "RunGraphError",
    "ToolCallState",
    "ToolCycleError",
    "ToolCycleRuntime",
    "ToolGroup",
    "ToolObservation",
    "WaitConsumption",
    "WaitEntry",
    "WaitProtocolError",
    "WaitRequest",
    "WaitRoute",
]
