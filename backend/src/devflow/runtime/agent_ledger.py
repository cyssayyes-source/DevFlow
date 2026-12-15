"""Transactional plans, semantic acceptance and bounded agent-loop history."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import replace
from datetime import datetime
import hashlib
import sqlite3
from typing import Any, cast
from uuid import uuid4

from contracts.validation import loads, validate
from devflow.agent.agent_documents import decode_agent_document, encode_agent_document, verify_loop_update
from devflow.agent.decisions import (
    AcceptStep, DecisionBasis, FinalReport, LoopEvent, LoopPolicy,
    LoopState, LoopUpdate, PlanDocument, PlanPointer, PlanProposal, PlanRequirements,
    QuestionProposal, ReplanDecision, ReplanRequest, RoleDecision, ToolDecision, record_loop_event,
    validate_plan, validate_role_decision,
)
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import AcceptanceEvidence, ObservationProgress, PlanSnapshot, PreparedModelStep
from devflow.context.ports import Role
from devflow.agent.state.ports import GraphIdentity
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.application.common.errors import IdempotencyConflict
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.tools.validation import canonical_bytes


_ROLE_SCHEMA = "https://schemas.devflow.invalid/agent/v1/role-output.schema.json"


def _encoded(value: Any, *, role: Role | None = None) -> str:
    return encode_agent_document(value, role=role).decode("utf-8")


def _decode(value: str, kind: type[Any]) -> Any:
    return decode_agent_document(value.encode("utf-8"), expected_type=kind)


class AgentLedger:
    """Only trusted composition supplies source and adopted-candidate verifiers.

    Callbacks operate on database facts only. Candidate bytes are read and decoded
    before opening a write transaction. This capability never completes a Run.
    """

    def __init__(self, scheduler: RunScheduler, store: LocalArtifactStore, *,
                 current_basis: Callable[[SqliteUnitOfWork, GraphIdentity], DecisionBasis],
                 source_check: Callable[[SqliteUnitOfWork, DecisionBasis, datetime], None],
                 decision_check: Callable[[SqliteUnitOfWork, GraphIdentity, RoleDecision], None],
                 acceptance_check: Callable[[SqliteUnitOfWork, DecisionBasis, DecisionBasis, datetime], None] | None = None,
                 tool_progress_check: Callable[[SqliteUnitOfWork, GraphIdentity, str, str], tuple[str, ObservationProgress]] | None = None,
                 tool_progress_prepare: Callable[[GraphIdentity, str, str], AbstractContextManager[None]] | None = None,
                 question_comparison_check: Callable[[SqliteUnitOfWork, GraphIdentity, QuestionProposal], str] | None = None) -> None:
        if not all(callable(item) for item in (current_basis, source_check, decision_check)):
            raise TypeError("Trusted source and decision verifiers are required")
        if acceptance_check is not None and not callable(acceptance_check):
            raise TypeError("Acceptance evidence verifier must be callable")
        if tool_progress_check is not None and not callable(tool_progress_check):
            raise TypeError("Tool progress verifier must be callable")
        if tool_progress_prepare is not None and (not callable(tool_progress_prepare) or tool_progress_check is None):
            raise TypeError("Tool progress preparation requires its verifier")
        if question_comparison_check is not None and not callable(question_comparison_check):
            raise TypeError("Question comparison verifier must be callable")
        self.scheduler, self.store = scheduler, store
        self.database = scheduler.database
        self.artifacts = SqliteArtifactRegistry(self.database)
        self._current, self._sources, self._decisions = current_basis, source_check, decision_check
        self._acceptances = acceptance_check
        self._tool_progress = tool_progress_check
        self._prepare_tool_progress = tool_progress_prepare
        self._question_comparison = question_comparison_check

    def _identity(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> sqlite3.Row:
        self.scheduler.lease.require_held()
        row = tx.execute("SELECT r.*,c.graph_version,c.state_schema_version,c.deadline_at FROM runs r JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?",
                         (identity.run_id,)).fetchone()
        if row is None or (row["execution_epoch"], row["worker_id"], row["graph_thread_id"],
                           row["graph_version"], row["state_schema_version"]) != (
                identity.execution_epoch, self.scheduler.worker_id, identity.graph_thread_id,
                identity.graph_version, identity.state_schema_version):
            raise AdmissionDenied("AGENT_IDENTITY_CONFLICT")
        return cast(sqlite3.Row, row)

    def _basis(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> DecisionBasis:
        row = self._identity(tx, identity)
        self.scheduler.require_ready()
        self.scheduler._admit(tx, identity)
        return self._basis_facts(tx, identity, row)

    def _basis_facts(self, tx: SqliteUnitOfWork, identity: GraphIdentity, row: sqlite3.Row) -> DecisionBasis:
        current = self._current(tx, identity)
        encode_agent_document(current)
        if (current.run_id, current.execution_epoch, current.applied_input_seq, current.context_revision) != (
                identity.run_id, identity.execution_epoch, row["applied_input_seq"], row["context_revision"]):
            raise AdmissionDenied("AGENT_BASIS_CONFLICT")
        self._sources(tx, current, self.scheduler.clock())
        head = tx.execute("SELECT plan_id,plan_version FROM agent_plan_heads WHERE run_id=?", (identity.run_id,)).fetchone()
        pointer = None if head is None or head["plan_id"] is None else PlanPointer(head["plan_id"], head["plan_version"])
        return replace(current, plan=pointer, step_id=current.step_id if pointer else None)

    def _observation_basis(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> DecisionBasis:
        """Account for an already completed group without admitting another action."""
        row = self._identity(tx, identity)
        self.scheduler.require_ready()
        self.scheduler._authorize_run(tx, identity.run_id)
        if self.scheduler.owner is not None:
            self.scheduler.owner.require_current(tx)
        if row["status"] != "running":
            raise AdmissionDenied("RUN_NOT_READY")
        if row["cancel_requested_at"] is not None or row["stop_reason"] is not None:
            raise AdmissionDenied("RUN_STOPPING")
        read_run_limits(tx, identity.run_id).require_time(self.scheduler.clock())
        if tx.execute("SELECT 1 FROM workspace_claims WHERE workspace_id=? AND run_id=?",
                      (row["workspace_id"], identity.run_id)).fetchone() is None:
            raise AdmissionDenied("WORKSPACE_CLAIM_CONFLICT")
        activity = self.scheduler._activity_for(tx, identity)
        if activity is not None:
            activity.ledger.require_available(tx, identity)
        return self._basis_facts(tx, identity, row)

    def configure(self, identity: GraphIdentity, requirements: PlanRequirements, policy: LoopPolicy | None) -> None:
        requirements_json = _encoded(requirements)
        state = None if policy is None else _encoded(LoopState(identity.run_id, policy.policy_id, policy.version))
        with self.database.transaction() as tx:
            self._identity(tx, identity)
            if policy is None:
                limits = read_run_limits(tx, identity.run_id)
                if (limits.mode != "loop_only.v1" or (identity.graph_version, identity.state_schema_version) not in {
                        (LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION),
                        (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)}):
                    raise AdmissionDenied("AGENT_LOOP_MODE_MISMATCH")
                config_hash = tx.execute("SELECT config_hash FROM run_configurations WHERE run_id=?",
                                         (identity.run_id,)).fetchone()[0]
                policy_json = canonical_bytes({"mode": "loop_only.v1", "limits_ref": config_hash,
                                               "max_loops": limits.max_loops}).decode()
            else:
                policy_json = _encoded(policy)
            prior = tx.execute("SELECT requirements,loop_policy FROM agent_configurations WHERE run_id=?", (identity.run_id,)).fetchone()
            if prior is not None:
                if tuple(prior) != (requirements_json, policy_json):
                    raise IdempotencyConflict("Run agent policy is already fixed")
                return
            self.scheduler.require_ready()
            self.scheduler._admit(tx, identity)
            tx.execute("INSERT INTO agent_configurations VALUES (?,?,?,?)",
                       (identity.run_id, requirements_json, policy_json, utc_timestamp(self.scheduler.clock())))
            tx.execute("INSERT INTO agent_plan_heads(run_id) VALUES (?)", (identity.run_id,))
            if state is not None:
                tx.execute("INSERT INTO agent_loop_states(run_id,document) VALUES (?,?)", (identity.run_id, state))
            self.scheduler.require_ready()
            tx.commit()

    @staticmethod
    def _requirements(tx: SqliteUnitOfWork, run_id: str) -> PlanRequirements:
        row = tx.execute("SELECT requirements FROM agent_configurations WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise AdmissionDenied("AGENT_CONFIGURATION_REQUIRED")
        return cast(PlanRequirements, _decode(row[0], PlanRequirements))

    def _adopted(self, tx: SqliteUnitOfWork, identity: GraphIdentity, decision: RoleDecision,
                 role: Role, current: DecisionBasis) -> None:
        self._adoption_facts(tx, identity, decision, role, current)
        self._decisions(tx, identity, decision)

    def _adoption_facts(self, tx: SqliteUnitOfWork, identity: GraphIdentity, decision: RoleDecision,
                        role: Role, current: DecisionBasis) -> None:
        validate_role_decision(role, decision, current)
        source = decision.source
        row = tx.execute("SELECT s.*,a.status AS attempt_status,a.response_ref AS attempt_response,"
                         "a.local_retirement_ref FROM model_steps s JOIN model_attempts a ON a.id=s.accepted_attempt_id WHERE s.id=?",
                         (source.model_step_id,)).fetchone()
        if (row is None or row["run_id"] != identity.run_id or row["role"] != role or row["status"] != "completed"
                or row["accepted_attempt_id"] != source.attempt_id or row["response_ref"] != source.response_ref
                or row["attempt_status"] != "completed" or row["attempt_response"] != source.response_ref
                or row["local_retirement_ref"] is None or _decode(row["basis"], DecisionBasis) != source.basis):
            raise AdmissionDenied("AGENT_MODEL_ADOPTION_REQUIRED")
        self._sources(tx, source.basis, self.scheduler.clock())

    @staticmethod
    def _candidate(decision: RoleDecision) -> str:
        for name in ("proposal_ref", "acceptance_ref", "report_ref", "reason_ref", "candidate_ref", "gaps_ref", "group_ref"):
            value = getattr(decision, name, None)
            if isinstance(value, str):
                return value
        raise AdmissionDenied("AGENT_DECISION_UNSUPPORTED")

    def register_decision(self, identity: GraphIdentity, decision: RoleDecision, *, role: Role) -> None:
        """Persist a candidate only after its trusted parser has verified adoption."""
        document = _encoded(decision, role=role)
        candidate = self.artifacts.get_artifact(self._candidate(decision))
        if candidate is None or candidate.run_id != identity.run_id or candidate.reference.classification != "restricted_raw":
            raise AdmissionDenied("AGENT_CANDIDATE_REQUIRED")
        content = self.store.read_internal(candidate.reference, run_id=identity.run_id)
        if isinstance(decision, PlanProposal):
            decode_agent_document(content, expected_type=PlanDocument)
        elif isinstance(decision, (AcceptStep, FinalReport, ReplanDecision, ReplanRequest)):
            validate(_ROLE_SCHEMA, loads(content), type(decision).__name__)
        candidate_document = canonical_bytes(loads(content)).decode()
        with self.database.transaction() as tx:
            self._identity(tx, identity)
            prior = tx.execute("SELECT document,candidate_hash FROM agent_decisions WHERE model_step_id=?", (decision.source.model_step_id,)).fetchone()
            if prior is not None:
                if tuple(prior) != (document, candidate.reference.sha256):
                    raise IdempotencyConflict("Adopted model response is already bound to another decision")
                return
            current = self._basis(tx, identity)
            self._adopted(tx, identity, decision, role, current)
            self._requirements(tx, identity.run_id)
            tx.execute("INSERT INTO agent_decisions VALUES (?,?,?,?,?,?,?,?,?,?)", (
                decision.source.model_step_id, identity.run_id, decision.source.attempt_id, decision.source.response_ref,
                role, document, candidate.reference.artifact_id, candidate.reference.sha256, candidate_document, utc_timestamp(self.scheduler.clock())))
            tx.commit()

    def _decision(self, tx: SqliteUnitOfWork, identity: GraphIdentity, decision: RoleDecision,
                  current: DecisionBasis) -> sqlite3.Row:
        row = self._stored_decision(tx, identity, decision)
        self._adopted(tx, identity, decision, cast(Role, row["role"]), current)
        return row

    @staticmethod
    def _stored_decision(tx: SqliteUnitOfWork, identity: GraphIdentity, decision: RoleDecision) -> sqlite3.Row:
        row = tx.execute("SELECT * FROM agent_decisions WHERE model_step_id=? AND run_id=?", (decision.source.model_step_id, identity.run_id)).fetchone()
        if row is None or row["document"] != _encoded(decision, role=cast(Role, row["role"])):
            raise AdmissionDenied("AGENT_REGISTERED_DECISION_REQUIRED")
        return cast(sqlite3.Row, row)

    def _invalidate_plan(self, tx: SqliteUnitOfWork, run_id: str, pointer: PlanPointer, reason: str) -> None:
        now = utc_timestamp(self.scheduler.clock())
        tx.execute("INSERT OR IGNORE INTO agent_plan_invalidations VALUES (?,?,?,?,?)", (run_id, pointer.plan_id, pointer.version, reason, now))
        tx.execute("INSERT OR IGNORE INTO agent_acceptance_invalidations SELECT id,?,? FROM agent_step_acceptances "
                   "WHERE run_id=? AND plan_id=? AND plan_version=?", (reason, now, run_id, pointer.plan_id, pointer.version))
        tx.execute("UPDATE agent_plan_heads SET plan_id=NULL,plan_version=NULL,generation=generation+1 WHERE run_id=? AND plan_id=? AND plan_version=?",
                   (run_id, pointer.plan_id, pointer.version))

    def _active(self, tx: SqliteUnitOfWork, identity: GraphIdentity, current: DecisionBasis) -> PlanDocument | None:
        if current.plan is None:
            return None
        row = tx.execute("SELECT document FROM agent_plans WHERE run_id=? AND plan_id=? AND version=?",
                         (identity.run_id, current.plan.plan_id, current.plan.version)).fetchone()
        if row is None:
            raise AdmissionDenied("AGENT_PLAN_CORRUPT")
        plan = cast(PlanDocument, _decode(row[0], PlanDocument))
        basis = plan.basis
        try:
            if (basis.execution_epoch, basis.applied_input_seq, basis.context_revision) != (
                    current.execution_epoch, current.applied_input_seq, current.context_revision):
                raise AdmissionDenied("AGENT_PLAN_SUPERSEDED")
            self._sources(tx, basis, self.scheduler.clock())
        except AdmissionDenied:
            self._invalidate_plan(tx, identity.run_id, plan.pointer, "basis_changed")
            return None
        return plan

    def _accepted(self, tx: SqliteUnitOfWork, identity: GraphIdentity, plan: PlanDocument,
                  current: DecisionBasis) -> frozenset[str]:
        rows = tx.execute("SELECT a.* FROM agent_step_acceptances a WHERE run_id=? AND plan_id=? AND plan_version=? "
                          "AND NOT EXISTS (SELECT 1 FROM agent_acceptance_invalidations i WHERE i.acceptance_id=a.id) ORDER BY rowid",
                          (identity.run_id, plan.pointer.plan_id, plan.pointer.version)).fetchall()
        accepted: set[str] = set()
        steps = {step.step_id: step for step in plan.steps}
        for row in rows:
            basis = cast(DecisionBasis, _decode(row["basis"], DecisionBasis))
            try:
                if (basis.execution_epoch, basis.applied_input_seq, basis.context_revision, basis.plan) != (
                        current.execution_epoch, current.applied_input_seq, current.context_revision, plan.pointer):
                    raise AdmissionDenied("AGENT_ACCEPTANCE_SUPERSEDED")
                self._sources(tx, basis, self.scheduler.clock())
                if self._acceptances is not None:
                    self._acceptances(tx, basis, current, self.scheduler.clock())
                elif basis.evidence_digest != current.evidence_digest:
                    raise AdmissionDenied("AGENT_ACCEPTANCE_SUPERSEDED")
                if row["step_id"] not in steps or not set(steps[row["step_id"]].depends_on) <= accepted:
                    raise AdmissionDenied("AGENT_ACCEPTANCE_SUPERSEDED")
            except AdmissionDenied:
                tx.execute("INSERT INTO agent_acceptance_invalidations VALUES (?,?,?)", (row["id"], "basis_changed", utc_timestamp(self.scheduler.clock())))
            else:
                accepted.add(row["step_id"])
        return frozenset(accepted)

    async def plan_snapshot(self, identity: GraphIdentity) -> PlanSnapshot:
        with self.database.transaction() as tx:
            current = self._basis(tx, identity)
            requirements = self._requirements(tx, identity.run_id)
            plan = self._active(tx, identity, current)
            if plan is None:
                current = replace(current, plan=None, step_id=None)
            accepted = frozenset() if plan is None else self._accepted(tx, identity, plan, current)
            result = PlanSnapshot(plan, requirements, current if plan is None else plan.basis, accepted)
            encode_agent_document(result)
            tx.commit()
            return result

    async def load_plan_proposal(self, identity: GraphIdentity, decision: PlanProposal) -> PlanDocument:
        record = self.artifacts.get_artifact(decision.proposal_ref)
        if record is None or record.run_id != identity.run_id or record.reference.classification != "restricted_raw":
            raise AdmissionDenied("AGENT_CANDIDATE_REQUIRED")
        plan = cast(PlanDocument, decode_agent_document(self.store.read_internal(record.reference, run_id=identity.run_id), expected_type=PlanDocument))
        with self.database.transaction() as tx:
            self._identity(tx, identity)
            accepted = tx.execute("SELECT proposal_ref,document FROM agent_plans WHERE model_step_id=? AND run_id=?",
                                  (decision.source.model_step_id, identity.run_id)).fetchone()
            if accepted is not None:
                self._stored_decision(tx, identity, decision)
                if tuple(accepted) != (decision.proposal_ref, _encoded(plan)):
                    raise IdempotencyConflict("Accepted plan differs from its original proposal")
                return plan
            current = self._basis(tx, identity)
            self._decision(tx, identity, decision, current)
            validate_plan(plan, self._requirements(tx, identity.run_id), current)
        return plan

    async def accept_plan(self, identity: GraphIdentity, decision: PlanProposal, plan: PlanDocument) -> str:
        record = self.artifacts.get_artifact(decision.proposal_ref)
        if record is None or record.run_id != identity.run_id or record.reference.classification != "restricted_raw":
            raise AdmissionDenied("AGENT_CANDIDATE_REQUIRED")
        if self.store.read_internal(record.reference, run_id=identity.run_id) != encode_agent_document(plan):
            raise AdmissionDenied("AGENT_PLAN_CONTENT_MISMATCH")
        with self.database.transaction() as tx:
            self._identity(tx, identity)
            existing = tx.execute("SELECT proposal_ref,document FROM agent_plans WHERE model_step_id=?", (decision.source.model_step_id,)).fetchone()
            if existing is not None:
                self._stored_decision(tx, identity, decision)
                if tuple(existing) != (decision.proposal_ref, _encoded(plan)):
                    raise IdempotencyConflict("Plan decision already accepted with different content")
                return decision.proposal_ref
            current = self._basis(tx, identity)
            self._decision(tx, identity, decision, current)
            validate_plan(plan, self._requirements(tx, identity.run_id), current)
            head = tx.execute("SELECT generation FROM agent_plan_heads WHERE run_id=?", (identity.run_id,)).fetchone()
            highest = tx.execute("SELECT plan_id,version FROM agent_plans WHERE run_id=? ORDER BY version DESC LIMIT 1", (identity.run_id,)).fetchone()
            if (highest is None and plan.pointer.version != 1) or (highest is not None and (
                    plan.pointer.plan_id != highest["plan_id"] or plan.pointer.version != highest["version"] + 1)):
                raise AdmissionDenied("AGENT_PLAN_VERSION_CONFLICT")
            if current.plan is not None:
                self._invalidate_plan(tx, identity.run_id, current.plan, "replanned")
                head = tx.execute("SELECT generation FROM agent_plan_heads WHERE run_id=?", (identity.run_id,)).fetchone()
            tx.execute("INSERT INTO agent_plans VALUES (?,?,?,?,?,?,?)", (identity.run_id, plan.pointer.plan_id, plan.pointer.version,
                decision.source.model_step_id, decision.proposal_ref, _encoded(plan), utc_timestamp(self.scheduler.clock())))
            changed = tx.execute("UPDATE agent_plan_heads SET plan_id=?,plan_version=?,generation=generation+1 WHERE run_id=? AND generation=?",
                                 (plan.pointer.plan_id, plan.pointer.version, identity.run_id, head[0]))
            if changed.rowcount != 1:
                raise AdmissionDenied("AGENT_PLAN_VERSION_CONFLICT")
            tx.commit()
        return decision.proposal_ref

    def _evidence(self, tx: SqliteUnitOfWork, identity: GraphIdentity, decision: AcceptStep,
                  current: DecisionBasis) -> tuple[PlanDocument, tuple[AcceptanceEvidence, ...]]:
        registered = self._decision(tx, identity, decision, current)
        plan = self._active(tx, identity, current)
        if plan is None or current.step_id is None:
            raise AdmissionDenied("AGENT_PLAN_REQUIRED")
        step = next((item for item in plan.steps if item.step_id == current.step_id), None)
        if step is None:
            raise AdmissionDenied("AGENT_STEP_REQUIRED")
        if not set(step.depends_on) <= self._accepted(tx, identity, plan, current):
            raise AdmissionDenied("AGENT_DEPENDENCY_NOT_ACCEPTED")
        if any(criterion.kind != "semantic" for criterion in step.acceptance):
            raise AdmissionDenied("AGENT_AUTHORITATIVE_EVIDENCE_UNAVAILABLE")
        candidate = loads(registered["candidate_document"])
        if set(candidate["criterion_ids"]) != {item.criterion_id for item in step.acceptance}:
            raise AdmissionDenied("AGENT_ACCEPTANCE_CRITERIA_MISMATCH")
        evidence = tuple(AcceptanceEvidence(item.criterion_id, "semantic", "passed", True, decision.acceptance_ref) for item in step.acceptance)
        return plan, evidence

    async def acceptance_evidence(self, identity: GraphIdentity, decision: AcceptStep) -> tuple[AcceptanceEvidence, ...]:
        with self.database.transaction() as tx:
            _, evidence = self._evidence(tx, identity, decision, self._basis(tx, identity))
            tx.commit()
            return evidence

    async def accept_step(self, identity: GraphIdentity, decision: AcceptStep) -> str:
        with self.database.transaction() as tx:
            self._identity(tx, identity)
            existing = tx.execute("SELECT id FROM agent_step_acceptances WHERE model_step_id=?", (decision.source.model_step_id,)).fetchone()
            if existing is not None:
                self._stored_decision(tx, identity, decision)
                return cast(str, existing[0])
            current = self._basis(tx, identity)
            plan, evidence = self._evidence(tx, identity, decision, current)
            identifier = "acceptance_" + uuid4().hex
            tx.execute("INSERT INTO agent_step_acceptances VALUES (?,?,?,?,?,?,?,?,?)", (
                identifier, identity.run_id, plan.pointer.plan_id, plan.pointer.version, current.step_id,
                decision.source.model_step_id, _encoded(current), canonical_bytes([loads(_encoded(item)) for item in evidence]).decode(), utc_timestamp(self.scheduler.clock())))
            tx.commit()
            return identifier

    def _replan_receipt(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                        decision: ReplanDecision | ReplanRequest) -> str | None:
        prior = tx.execute("SELECT run_id,reason_ref FROM agent_replans WHERE model_step_id=?",
                           (decision.source.model_step_id,)).fetchone()
        if prior is None:
            return None
        if (prior["run_id"] != identity.run_id or (decision.source.basis.run_id,
                decision.source.basis.execution_epoch) != (identity.run_id, identity.execution_epoch)):
            raise AdmissionDenied("AGENT_IDENTITY_CONFLICT")
        self._stored_decision(tx, identity, decision)
        if prior["reason_ref"] != decision.reason_ref:
            raise IdempotencyConflict("Replan decision already recorded")
        return decision.reason_ref

    async def committed_replan(self, identity: GraphIdentity, step: PreparedModelStep,
                               decision: ReplanDecision | ReplanRequest) -> str | None:
        with self.database.transaction() as tx:
            self._identity(tx, identity)
            receipt = self._replan_receipt(tx, identity, decision)
            if receipt is not None:
                row = tx.execute("SELECT request_id,id,role,input_artifact_id,input_hash FROM model_steps "
                                 "WHERE id=? AND run_id=?", (decision.source.model_step_id, identity.run_id)).fetchone()
                if row is None or tuple(row) != (step.request_id, step.model_step_id, step.role, step.input_ref, step.input_sha256):
                    raise AdmissionDenied("AGENT_ROLE_MODEL_MISMATCH")
            return receipt

    async def record_replan(self, identity: GraphIdentity, decision: ReplanDecision | ReplanRequest) -> str:
        with self.database.transaction() as tx:
            self._identity(tx, identity)
            prior = self._replan_receipt(tx, identity, decision)
            if prior is not None:
                return prior
            current = self._basis(tx, identity)
            self._decision(tx, identity, decision, current)
            if current.plan is not None:
                self._invalidate_plan(tx, identity.run_id, current.plan, "replan_requested")
            tx.execute("INSERT INTO agent_replans VALUES (?,?,?,?)", (decision.source.model_step_id, identity.run_id, decision.reason_ref, utc_timestamp(self.scheduler.clock())))
            tx.commit()
            return decision.reason_ref

    def _complete(self, tx: SqliteUnitOfWork, identity: GraphIdentity, current: DecisionBasis) -> PlanDocument | None:
        plan = self._active(tx, identity, current)
        if plan is None:
            return None
        requirements = self._requirements(tx, identity.run_id)
        validate_plan(plan, requirements, plan.basis)
        accepted = self._accepted(tx, identity, plan, current)
        if not {step.step_id for step in plan.steps if step.required} <= accepted:
            return None
        if any(item.kind != "semantic" for item in requirements.acceptance):
            return None
        if tx.execute("SELECT 1 FROM tool_calls WHERE run_id=? AND status IN ('planned','started','unknown')", (identity.run_id,)).fetchone():
            return None
        if tx.execute("SELECT 1 FROM model_attempts WHERE run_id=? AND local_retirement_ref IS NULL", (identity.run_id,)).fetchone():
            return None
        return plan

    async def completion_ready(self, identity: GraphIdentity) -> bool:
        with self.database.transaction() as tx:
            current = self._basis(tx, identity)
            result = self._direct_complete(tx, identity, current) or self._complete(tx, identity, current) is not None
            tx.commit()
            return result

    def _direct_complete(self, tx: SqliteUnitOfWork, identity: GraphIdentity, current: DecisionBasis) -> bool:
        """A plan-free answer cannot discard a previously adopted plan or required evidence."""
        if current.plan is not None or current.step_id is not None:
            return False
        if any(item.kind != "semantic" for item in self._requirements(tx, identity.run_id).acceptance):
            return False
        for query in (
            "SELECT 1 FROM agent_plans WHERE run_id=?",
            "SELECT 1 FROM tool_calls WHERE run_id=? AND status IN ('planned','started','unknown')",
            "SELECT 1 FROM model_attempts WHERE run_id=? AND local_retirement_ref IS NULL",
            "SELECT 1 FROM approvals WHERE run_id=? AND settled=0",
            "SELECT 1 FROM questions WHERE run_id=? AND settled=0",
        ):
            if tx.execute(query + " LIMIT 1", (identity.run_id,)).fetchone():
                return False
        return True

    async def stage_completion(self, identity: GraphIdentity, decision: FinalReport) -> str:
        with self.database.transaction() as tx:
            self._identity(tx, identity)
            prior = tx.execute("SELECT id,report_ref FROM agent_completion_candidates WHERE model_step_id=?", (decision.source.model_step_id,)).fetchone()
            if prior is not None:
                self._stored_decision(tx, identity, decision)
                if prior[1] != decision.report_ref:
                    raise IdempotencyConflict("Completion decision already recorded")
                return cast(str, prior[0])
            current = self._basis(tx, identity)
            registered = self._decision(tx, identity, decision, current)
            plan = self._complete(tx, identity, current)
            if plan is None and (registered["role"] != "planner" or not self._direct_complete(tx, identity, current)):
                raise AdmissionDenied("AGENT_COMPLETION_NOT_READY")
            identifier = "completion_" + uuid4().hex
            tx.execute("INSERT INTO agent_completion_candidates VALUES (?,?,?,?,?,?,?,?)", (identifier, identity.run_id,
                None if plan is None else plan.pointer.plan_id, None if plan is None else plan.pointer.version,
                decision.source.model_step_id, decision.report_ref,
                _encoded(current), utc_timestamp(self.scheduler.clock())))
            tx.commit()
            return identifier

    def _loop(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> tuple[LoopState, LoopPolicy, int]:
        self._identity(tx, identity)
        row = tx.execute("SELECT s.document,s.version,c.loop_policy FROM agent_loop_states s JOIN agent_configurations c USING(run_id) WHERE run_id=?",
                         (identity.run_id,)).fetchone()
        if row is None:
            raise AdmissionDenied("AGENT_CONFIGURATION_REQUIRED")
        return cast(LoopState, _decode(row[0], LoopState)), cast(LoopPolicy, _decode(row[2], LoopPolicy)), row[1]

    async def loop_snapshot(self, identity: GraphIdentity) -> tuple[LoopState, LoopPolicy]:
        with self.database.transaction() as tx:
            state, policy, _ = self._loop(tx, identity)
            return state, policy

    def _loop_source(self, tx: SqliteUnitOfWork, identity: GraphIdentity, event: LoopEvent) -> str:
        step_id, separator, suffix = event.event_id.rpartition(":")
        if separator and suffix == "observation":
            row = tx.execute("SELECT evidence_ref FROM tool_group_results WHERE group_ref=? AND run_id=?",
                             (step_id, identity.run_id)).fetchone()
            if row is None:
                raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_REQUIRED")
            model_step_id, step, progress = self._observation(tx, identity, step_id, row["evidence_ref"])
            expected = LoopEvent(event.event_id, "observation", step, progress.action_digest,
                                 progress.preconditions_digest, progress.evidence_digest)
            if event != expected:
                raise AdmissionDenied("AGENT_LOOP_EVENT_CONFLICT")
            return model_step_id
        if not separator or suffix not in {"actor", "question", "replan", "plan-revision"}:
            raise AdmissionDenied("AGENT_LOOP_SOURCE_UNAVAILABLE")
        row = tx.execute("SELECT * FROM agent_decisions WHERE model_step_id=? AND run_id=?", (step_id, identity.run_id)).fetchone()
        if row is None:
            raise AdmissionDenied("AGENT_REGISTERED_DECISION_REQUIRED")
        decision = cast(RoleDecision, decode_agent_document(row["document"].encode()))
        current = self._basis(tx, identity)
        self._decision(tx, identity, decision, current)
        action = hashlib.sha256(decision.source.response_ref.encode()).hexdigest()
        kind = "actor_round" if suffix == "actor" else "question" if suffix == "question" else "replan"
        if suffix == "actor" and row["role"] != "actor":
            raise AdmissionDenied("AGENT_LOOP_SOURCE_UNAVAILABLE")
        if suffix == "question":
            if not isinstance(decision, QuestionProposal):
                raise AdmissionDenied("AGENT_LOOP_SOURCE_UNAVAILABLE")
            if self._question_comparison is None:
                raise AdmissionDenied("AGENT_QUESTION_COMPARISON_REQUIRED")
            action = self._question_comparison(tx, identity, decision)
            if type(action) is not str or len(action) != 64 or any(char not in "0123456789abcdef" for char in action):
                raise AdmissionDenied("AGENT_QUESTION_COMPARISON_INVALID")
        elif suffix == "replan" and not isinstance(decision, (ReplanDecision, ReplanRequest)):
            raise AdmissionDenied("AGENT_LOOP_SOURCE_UNAVAILABLE")
        elif suffix == "plan-revision" and (not isinstance(decision, PlanProposal) or current.plan is None):
            raise AdmissionDenied("AGENT_LOOP_SOURCE_UNAVAILABLE")
        expected = LoopEvent(event.event_id, cast(Any, kind), "run" if suffix == "plan-revision" else current.step_id or "run",
                             action, current.sources.source_validity_digest, current.evidence_digest)
        if event != expected or suffix == "actor" and current.step_id is None:
            raise AdmissionDenied("AGENT_LOOP_EVENT_CONFLICT")
        return step_id

    async def persist_loop_update(self, identity: GraphIdentity, previous: LoopState, update: LoopUpdate) -> None:
        previous_json, update_json = _encoded(previous), _encoded(update)
        if not update.state.events:
            raise AdmissionDenied("AGENT_LOOP_EVENT_REQUIRED")
        additions = tuple(item for item in update.state.events if item.event_id not in {entry.event_id for entry in previous.events})
        if len(additions) == 1:
            event = additions[0]
        elif not additions and update.replayed and update.state == previous:
            with self.database.transaction() as tx:
                state, policy, _ = self._loop(tx, identity)
                if state.events[:len(previous.events)] != previous.events:
                    raise AdmissionDenied("AGENT_LOOP_VERSION_CONFLICT")
                if not any(record_loop_event(previous, item, policy) == update for item in previous.events):
                    raise AdmissionDenied("AGENT_LOOP_EVENT_CONFLICT")
            return
        else:
            raise AdmissionDenied("AGENT_LOOP_EVENT_REQUIRED")
        progress_scope: AbstractContextManager[None] = nullcontext()
        if event.kind == "observation" and event.event_id.endswith(":observation"):
            group_ref = event.event_id.removesuffix(":observation")
            with self.database.snapshot() as connection:
                committed = connection.execute("SELECT 1 FROM agent_loop_events WHERE run_id=? AND event_id=?",
                    (identity.run_id, event.event_id)).fetchone()
                result = connection.execute("SELECT evidence_ref FROM tool_group_results WHERE group_ref=? AND run_id=?",
                    (group_ref, identity.run_id)).fetchone()
            if committed is None and result is not None:
                progress_scope = self._progress_scope(identity, group_ref, result["evidence_ref"])
        with progress_scope, self.database.transaction() as tx:
            state, policy, version = self._loop(tx, identity)
            verify_loop_update(update, previous=previous, event=event, policy=policy)
            prior = tx.execute("SELECT event,previous_state,update_document FROM agent_loop_events WHERE run_id=? AND event_id=?", (identity.run_id, event.event_id)).fetchone()
            if prior is not None:
                if prior[0] != _encoded(event) or (not update.replayed and tuple(prior)[1:] != (previous_json, update_json)):
                    raise IdempotencyConflict("Loop event already recorded with different content")
                return
            if state != previous:
                raise AdmissionDenied("AGENT_LOOP_VERSION_CONFLICT")
            source = self._loop_source(tx, identity, event)
            expected = record_loop_event(state, event, policy)
            if expected != update:
                raise AdmissionDenied("AGENT_LOOP_EVENT_CONFLICT")
            tx.execute("INSERT INTO agent_loop_events VALUES (?,?,?,?,?,?,?,?)", (identity.run_id, event.event_id, version + 1,
                _encoded(event), previous_json, update_json, source, utc_timestamp(self.scheduler.clock())))
            changed = tx.execute("UPDATE agent_loop_states SET document=?,version=version+1 WHERE run_id=? AND version=?",
                                 (_encoded(update.state), identity.run_id, version))
            if changed.rowcount != 1:
                raise AdmissionDenied("AGENT_LOOP_VERSION_CONFLICT")
            tx.commit()

    async def observation_progress(self, identity: GraphIdentity, group_ref: str, evidence_ref: str) -> ObservationProgress:
        with self._progress_scope(identity, group_ref, evidence_ref), self.database.transaction() as tx:
            return self._observation(tx, identity, group_ref, evidence_ref)[2]

    def _progress_scope(self, identity: GraphIdentity, group_ref: str,
                        evidence_ref: str) -> AbstractContextManager[None]:
        return nullcontext() if self._prepare_tool_progress is None else self._prepare_tool_progress(identity, group_ref, evidence_ref)

    def _observation(self, tx: SqliteUnitOfWork, identity: GraphIdentity, group_ref: str,
                     evidence_ref: str) -> tuple[str, str, ObservationProgress]:
        if self._tool_progress is None:
            raise AdmissionDenied("AGENT_TOOL_GROUP_LEDGER_REQUIRED")
        current = self._observation_basis(tx, identity)
        model_step_id, progress = self._tool_progress(tx, identity, group_ref, evidence_ref)
        row = tx.execute("SELECT document FROM agent_decisions WHERE model_step_id=? AND run_id=?",
                         (model_step_id, identity.run_id)).fetchone()
        if row is None:
            raise AdmissionDenied("AGENT_REGISTERED_DECISION_REQUIRED")
        decision = decode_agent_document(row["document"].encode())
        if not isinstance(decision, ToolDecision) or decision.group_ref != group_ref:
            raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
        # The progress verifier revalidates the original adopted candidate and
        # every mapped result. Fresh decision admission would reject a pause
        # between physical completion and this original group's accounting.
        registered = self._stored_decision(tx, identity, decision)
        self._adoption_facts(tx, identity, decision, cast(Role, registered["role"]), current)
        if (current.step_id is None and registered["role"] != "planner") or not isinstance(progress, ObservationProgress):
            raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
        return model_step_id, current.step_id or "run", progress
