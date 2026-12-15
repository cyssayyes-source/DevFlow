"""Commit a verified completion boundary and its formal result atomically."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict
import hashlib
import sqlite3
from typing import Any, TypeVar, cast
from uuid import uuid4

from contracts.validation import loads, validate
from devflow.agent.agent_documents import decode_agent_document
from devflow.agent.decisions import DecisionBasis, FinalReport
from devflow.agent.graph_documents import decode_graph_document
from devflow.infrastructure.sqlite.repositories.messages import MessageRepository
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.agent_ledger import AgentLedger
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRecord
from devflow.agent.state.ports import DrainEvidence, GraphIdentity, GraphPosition
from devflow.infrastructure.sqlite.repositories.events import append_run_event
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.validation_records import _encoded
from devflow.runtime.workspace_validation import (
    ValidationCompletionObservation, WorkspaceValidationPolicies,
)
from devflow.tools.validation import canonical_bytes


_PhaseResult = TypeVar("_PhaseResult")


class RunFinalizer:
    """Only trusted composition supplies the stopped-checkpoint verifier.

    This first path completes a current, successful semantic plan. Unknown effects,
    recovery takeover and forced failure require their own verified dispositions.
    """

    def __init__(self, scheduler: RunScheduler, ledger: AgentLedger, store: LocalArtifactStore, *,
                 verify_completion: Callable[[GraphPosition, str], Awaitable[None]],
                 projection_policy: ApprovalRedactionPolicy,
                 validation: WorkspaceValidationPolicies | None = None,
                 settle_failed_validation: Callable[
                     [GraphIdentity, str, str, ValidationCompletionObservation], Awaitable[dict[str, Any]]
                 ] | None = None) -> None:
        if ledger.scheduler is not scheduler or not isinstance(projection_policy, ApprovalRedactionPolicy):
            raise ValueError("Finalization requires the same scheduler and trusted projection policy")
        self.scheduler, self.ledger, self.store = scheduler, ledger, store
        self.database, self.registry = scheduler.database, SqliteArtifactRegistry(scheduler.database)
        self.messages = MessageRepository(self.database)
        self._verify, self._policy = verify_completion, projection_policy
        self.validation = validation or WorkspaceValidationPolicies(scheduler, store)
        self._settle_failed_validation = settle_failed_validation
        if self.validation.scheduler is not scheduler or self.validation.store is not store:
            raise ValueError("Finalization requires the original validation services")

    async def _storage_phase(self, work: Callable[[], _PhaseResult]) -> _PhaseResult:
        def execute() -> _PhaseResult:
            with self.database.read_session(), self.database.write_session():
                return work()

        worker = asyncio.create_task(asyncio.to_thread(execute))
        cancelled = False
        # The outer lifecycle operation retains this stage until its writer exits.
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                cancelled = True
        result = worker.result()
        if cancelled:
            raise asyncio.CancelledError
        return result

    def _barrier(self, tx: SqliteUnitOfWork, identity: GraphIdentity, segment_id: str,
                 candidate_id: str) -> tuple[sqlite3.Row, sqlite3.Row, GraphPosition]:
        self.scheduler.require_ready()
        self.scheduler._admit(tx, identity)
        run = self.ledger._identity(tx, identity)
        if run["received_input_seq"] != run["applied_input_seq"]:
            raise AdmissionDenied("COMPLETION_INPUT_PENDING")
        segment = tx.execute("SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                             (identity.run_id,)).fetchone()
        if (segment is None or segment["id"] != segment_id or segment["status"] != "settled"
                or segment["execution_epoch"] != identity.execution_epoch
                or segment["worker_id"] != self.scheduler.worker_id):
            raise AdmissionDenied("COMPLETION_BOUNDARY_REQUIRED")
        position = decode_graph_document(segment["position"].encode(), expected_type=GraphPosition)
        drain = decode_graph_document(segment["drain"].encode(), expected_type=DrainEvidence)
        if (position.identity != identity or position.kind != "completion_candidate" or position.waits
                or drain.identity != identity or drain.checkpoint_id != position.checkpoint_id
                or not drain.driver_stopped or not drain.writers_stopped
                or drain.pending_writes != 0 or drain.write_failures != 0):
            raise AdmissionDenied("COMPLETION_DRAIN_UNVERIFIED")
        for query in (
            "SELECT 1 FROM graph_segments WHERE run_id=? AND status<>'settled'",
            "SELECT 1 FROM model_attempts WHERE run_id=? AND local_retirement_ref IS NULL",
            "SELECT 1 FROM tool_calls WHERE run_id=? AND status IN ('planned','started','unknown')",
            "SELECT 1 FROM input_applications WHERE run_id=? AND status NOT IN ('confirmed','abandoned')",
            "SELECT 1 FROM approvals WHERE run_id=? AND settled=0",
            "SELECT 1 FROM questions WHERE run_id=? AND settled=0",
        ):
            if tx.execute(query + " LIMIT 1", (identity.run_id,)).fetchone():
                raise AdmissionDenied("COMPLETION_EXECUTION_UNSETTLED")
        if tx.execute("SELECT 1 FROM process_plans p JOIN tool_calls c ON c.id=p.call_id "
            "LEFT JOIN process_results r USING(call_id) WHERE p.run_id=? AND c.reservation_id IS NOT NULL "
            "AND (r.call_id IS NULL OR r.disposed<>1 OR r.outcome='unknown') LIMIT 1", (identity.run_id,)).fetchone():
            raise AdmissionDenied("COMPLETION_PROCESS_UNSETTLED")
        if tx.execute("SELECT 1 FROM file_changes f JOIN change_sets s ON s.id=f.change_set_id "
            "WHERE s.run_id=? AND f.status IN ('planned','started','unknown') LIMIT 1", (identity.run_id,)).fetchone():
            raise AdmissionDenied("COMPLETION_FILE_UNSETTLED")
        candidate = tx.execute("SELECT c.*,d.document,d.candidate_hash FROM agent_completion_candidates c "
            "JOIN agent_decisions d ON d.model_step_id=c.model_step_id WHERE c.id=? AND c.run_id=?",
            (candidate_id, identity.run_id)).fetchone()
        if candidate is None:
            raise AdmissionDenied("COMPLETION_CANDIDATE_REQUIRED")
        decision = decode_agent_document(candidate["document"].encode(), expected_type=FinalReport)
        basis = decode_agent_document(candidate["basis"].encode(), expected_type=DecisionBasis)
        if (decision.source.basis != basis or decision.report_ref != candidate["report_ref"]
                or basis.run_id != identity.run_id or basis.execution_epoch != identity.execution_epoch):
            raise AdmissionDenied("COMPLETION_CANDIDATE_MISMATCH")
        current = self.ledger._basis(tx, identity)
        registered = self.ledger._decision(tx, identity, decision, current)
        plan = self.ledger._complete(tx, identity, current)
        if candidate["plan_id"] is None:
            ready = (candidate["plan_version"] is None and registered["role"] == "planner"
                     and self.ledger._direct_complete(tx, identity, current))
        else:
            ready = plan is not None and (plan.pointer.plan_id, plan.pointer.version) == (
                candidate["plan_id"], candidate["plan_version"])
        if not ready:
            raise AdmissionDenied("AGENT_COMPLETION_NOT_READY")
        return run, candidate, position

    def _prior(self, tx: SqliteUnitOfWork, identity: GraphIdentity, request: dict[str, Any]) -> dict[str, Any] | None:
        receipt = tx.find_receipt("run_completion:" + identity.run_id, request["candidate_id"], request)
        if receipt is None:
            return None
        row = tx.execute("SELECT status,result_message_id FROM runs WHERE id=?", (identity.run_id,)).fetchone()
        response = cast(dict[str, Any], receipt.response_body)
        if row is None or tuple(row) != ("succeeded", response["result_message_id"]):
            raise AdmissionDenied("COMPLETION_RECEIPT_MISMATCH")
        return response

    async def complete(self, identity: GraphIdentity, *, segment_id: str, candidate_id: str) -> dict[str, Any]:
        with self.scheduler.health.lifecycle.operation():
            return await self._complete(identity, segment_id=segment_id, candidate_id=candidate_id)

    async def _complete(self, identity: GraphIdentity, *, segment_id: str, candidate_id: str) -> dict[str, Any]:
        validate("common.schema.json", candidate_id, "Id", version=2)
        validate("common.schema.json", segment_id, "Id", version=2)
        request = {"identity": asdict(identity), "segment_id": segment_id, "candidate_id": candidate_id}
        checked = await self._storage_phase(lambda: self._inspect(identity, segment_id, candidate_id, request))
        if isinstance(checked, dict):
            return checked
        version, candidate, position, artifact = checked
        await self._verify(position, candidate_id)
        observation = await self._storage_phase(lambda: self.validation.observe_completion(identity))
        if observation.status == "failed" and self._settle_failed_validation is not None:
            return await self._settle_failed_validation(identity, segment_id, candidate_id, observation)
        return await self._storage_phase(lambda: self._publish_and_commit(
            identity, segment_id, candidate_id, request, version, candidate, position, artifact, observation))

    def _inspect(self, identity: GraphIdentity, segment_id: str, candidate_id: str, request: dict[str, Any]
                 ) -> dict[str, Any] | tuple[int, sqlite3.Row, GraphPosition, ArtifactRecord]:
        with self.database.transaction() as tx:
            self.scheduler.lease.require_held()
            prior = self._prior(tx, identity, request)
            if prior is not None:
                return prior
            run, candidate, position = self._barrier(tx, identity, segment_id, candidate_id)
            version = run["version"]
            artifact = self.registry.get_artifact(candidate["report_ref"])
        if (artifact is None or artifact.run_id != identity.run_id or artifact.reference.classification != "restricted_raw"
                or artifact.reference.sha256 != candidate["candidate_hash"]):
            raise AdmissionDenied("COMPLETION_REPORT_MISMATCH")
        return version, candidate, position, artifact

    def _publish_and_commit(self, identity: GraphIdentity, segment_id: str, candidate_id: str,
                            request: dict[str, Any], version: int, candidate: sqlite3.Row,
                            position: GraphPosition, artifact: ArtifactRecord,
                            observation: ValidationCompletionObservation) -> dict[str, Any]:
        if self.scheduler.protection is not None:
            self.scheduler.protection.terminal(identity.run_id)
        with self.database.transaction() as tx:
            self.validation.recheck_completion(tx, observation)
        report = loads(self.store.read_internal(artifact.reference, run_id=identity.run_id))
        validate("https://schemas.devflow.invalid/agent/v1/role-output.schema.json", report, "FinalReport")
        text = cast(str, report["report"])
        # Classified structured fields cannot safely be mapped into free text.
        if self._policy.classified_pointers:
            text = "[redacted]"
        else:
            for secret in sorted(self._policy.known_secrets, key=len, reverse=True):
                text = text.replace(secret, "[redacted]")
        projection = self.store.publish_projection(identity.run_id, text.encode(),
            projection_rule_version=self._policy.projection_rule_version, source_artifact_id=artifact.reference.artifact_id)
        validation_evidence = self.store.publish_raw(identity.run_id, _encoded({
            "profile": "devflow.run-validation-assessment.v1", "identity": asdict(identity),
            "validation_status": observation.status,
            "frozen": asdict(observation.frozen) if observation.frozen else None,
            "assessment": asdict(observation.assessment) if observation.assessment else None,
            "source_stamp_sha256": hashlib.sha256(observation.source_stamp).hexdigest(),
        }))
        evidence = self.store.publish_raw(identity.run_id, canonical_bytes({
            **request, "run_version": version, "checkpoint_id": position.checkpoint_id,
            "report_ref": asdict(artifact.reference), "projection_ref": asdict(projection.reference),
            "projection_policy": self._policy.version,
            "validation_status": observation.status,
            "validation_assessment_ref": asdict(validation_evidence.reference),
        }))
        with self.database.transaction() as tx:
            prior = self._prior(tx, identity, request)
            if prior is not None:
                return prior
            current_run, current_candidate, current_position = self._barrier(tx, identity, segment_id, candidate_id)
            if (current_run["version"] != version or dict(candidate) != dict(current_candidate) or current_position != position):
                raise AdmissionDenied("COMPLETION_BASIS_CHANGED")
            self.validation.recheck_completion(tx, observation)
            activity = self.scheduler._activity_for(tx, identity)
            if activity is not None:
                activity.close_terminal(tx, identity, {"request": request, "run_version": version,
                    "checkpoint_id": current_position.checkpoint_id})
            now, message_id = utc_timestamp(self.scheduler.clock()), "message_" + uuid4().hex
            self.registry.register(tx, projection, kind="run_result", created_at=now)
            self.registry.register(tx, evidence, kind="run_terminal_evidence", created_at=now)
            self.registry.register(tx, validation_evidence, kind="run_validation_assessment", created_at=now)
            tx.execute("INSERT INTO run_validation_assessments VALUES (?,?,?,?,?)", (
                identity.run_id, validation_evidence.reference.artifact_id, observation.status,
                observation.frozen.policy_sha256 if observation.frozen else None, now))
            tx.execute("UPDATE runs SET status='succeeded',finished_at=?,validation_status=?,version=version+1 "
                       "WHERE id=?", (now, observation.status, identity.run_id))
            self.messages.create(tx, {"id": message_id, "session_id": current_run["session_id"], "run_id": identity.run_id,
                "role": "assistant", "status": "final", "version": 1,
                "content_ref": projection.reference.artifact_id, "content_hash": hashlib.sha256(text.encode()).hexdigest(),
                "content_offset": len(text), "created_at": now, "source_model_step_id": None,
                "source_attempt_id": None, "source_input_entry_id": None,
                "based_input_seq": current_run["applied_input_seq"], "context_revision": current_run["context_revision"],
                "usage_class": "run_result", "superseded_reason": None})
            tx.execute("UPDATE runs SET result_message_id=? WHERE id=?", (message_id, identity.run_id))
            append_run_event(tx, identity.run_id, "run.status_changed", {"from": current_run["status"], "to": "succeeded"}, now)
            append_run_event(tx, identity.run_id, "run.finished", {"status": "succeeded", "validation_status": observation.status,
                "finished_at": now, "result_message_id": message_id}, now)
            removed = tx.execute("DELETE FROM workspace_claims WHERE run_id=? AND workspace_id=?",
                                 (identity.run_id, current_run["workspace_id"])).rowcount
            if removed != 1:
                raise AdmissionDenied("WORKSPACE_CLAIM_CONFLICT")
            response = {"run_id": identity.run_id, "status": "succeeded", "result_message_id": message_id,
                        "evidence_ref": evidence.reference.artifact_id}
            tx.store_receipt("run_completion:" + identity.run_id, candidate_id, request, 200, response, now)
            tx.commit()
        if self.scheduler.protection is not None:
            self.scheduler.protection.prune(current_run["workspace_id"])
        return response
