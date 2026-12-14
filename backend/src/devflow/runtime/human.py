"""Business approval ledger; graph entry and consumption need stopped evidence."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
import sqlite3
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import uuid4

from contracts.validation import loads, validate
from devflow.agent.decisions import QuestionProposal
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.agent.graph_recovery_documents import encode_graph_recovery_document
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork, request_digest
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import WaitConsumption, WaitEntry, WaitRequest, WaitRoute
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.graph import (
    DrainEvidence, GraphIdentity, GraphPosition, ResumeIntent, WaitBinding, WaitEvidence, WaitPosition,
)
from devflow.application.common.errors import IdempotencyConflict
from devflow.runtime.run_limits import read_run_limits
from devflow.runtime.ports.graph_recovery import UnenteredWaitProof
from devflow.application.runs.projections import run_projection
from devflow.runtime.approval_arguments import ApprovalArguments
from devflow.runtime.scheduler import RunScheduler, _event, _stamp
from devflow.tools.validation import canonical_bytes

if TYPE_CHECKING:
    from devflow.runtime.inputs import QuestionWaitService


def _json(value: Any) -> str:
    return canonical_bytes(value).decode("utf-8")


def _graph(value: Any) -> str:
    return encode_graph_document(value).decode("utf-8")


class HumanWaitService:
    """Trusted runtime capability. Approval is never an execution reservation."""

    wait_kind: Literal["approval", "question"] = "approval"
    wait_table = "approvals"
    intent_table = "human_resume_intents"
    intent_column = "approval_id"
    slot_column = "blocking_approval_id"

    def __init__(self, scheduler: RunScheduler, store: LocalArtifactStore, *,
                 question_source_check: Callable[[SqliteUnitOfWork, GraphIdentity, QuestionProposal, dict[str, Any]], None] | None = None) -> None:
        self.scheduler, self.store = scheduler, store
        self.database = scheduler.database
        self.registry = SqliteArtifactRegistry(self.database)
        self.question_source_check = question_source_check

    def _questions(self) -> QuestionWaitService:
        from devflow.runtime.inputs import QuestionWaitService
        if self.wait_kind != "approval":
            raise AdmissionDenied("WAIT_BINDING_CONFLICT")
        return QuestionWaitService(self.scheduler, self.store, question_source_check=self.question_source_check)

    def stage_question(self, identity: GraphIdentity, *, request_id: str, question_key: str,
                       prompt: str, response_schema: dict[str, Any], allow_skip: bool,
                       based_input_seq: int, context_revision: int, expires_at: str | None = None,
                       expiry_action: Literal["replan", "fail_run"] | None = None,
                       source: QuestionProposal | None = None) -> WaitRequest:
        return self._questions().stage_question(identity, request_id=request_id, question_key=question_key,
            prompt=prompt, response_schema=response_schema, allow_skip=allow_skip,
            based_input_seq=based_input_seq, context_revision=context_revision,
            expires_at=expires_at, expiry_action=expiry_action, source=source)

    def answer(self, identity: GraphIdentity, binding: WaitBinding, request: dict[str, Any], *,
               idempotency_key: str) -> dict[str, Any]:
        return self._questions().answer(identity, binding, request, idempotency_key=idempotency_key)

    def _run(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> sqlite3.Row:
        self.scheduler.lease.require_held()
        row = tx.execute("SELECT r.*,c.graph_version,c.state_schema_version,c.execution_policy_digest,"
                         "c.deadline_at,c.config_snapshot FROM runs r JOIN run_configurations c ON c.run_id=r.id "
                         "WHERE r.id=?", (identity.run_id,)).fetchone()
        if row is None or (row["graph_thread_id"], row["execution_epoch"], row["graph_version"],
                           row["state_schema_version"], row["worker_id"]) != (
                               identity.graph_thread_id, identity.execution_epoch, identity.graph_version,
                               identity.state_schema_version, self.scheduler.worker_id):
            raise AdmissionDenied("EXECUTION_IDENTITY_CONFLICT")
        if not tx.execute("SELECT 1 FROM workspace_claims WHERE run_id=? AND workspace_id=?",
                          (identity.run_id, row["workspace_id"])).fetchone():
            raise AdmissionDenied("WORKSPACE_CLAIM_REQUIRED")
        return cast(sqlite3.Row, row)

    def stage_approval(self, identity: GraphIdentity, *, request_id: str, call_id: str,
                       arguments_ref: ArtifactRef, review: dict[str, Any],
                       based_input_seq: int, context_revision: int,
                       expires_at: str | None = None) -> WaitRequest:
        """Bind trusted preflight arguments and a reviewed display before graph I/O.

        The caller owns redaction and call preparation. This entry point is not
        an HTTP command, and neither it nor a user decision can authorize writes.
        """
        for value in (request_id, call_id):
            validate("common.schema.json", value, "Id", version=2)
        validate("../approval-v2/approval.schema.json", review, "ApprovalReview", version=2)
        if type(review["tool_version"]) is not int:
            raise ValueError("Approval tool version requires an integer")
        for counter in (based_input_seq, context_revision):
            if type(counter) is not int or not 0 <= counter <= 9007199254740991:
                raise ValueError("Approval basis requires integer counters")
        validate("common.schema.json", expires_at, "NullableTimestamp", version=2)
        if arguments_ref.classification != "restricted_raw" or review["arguments_hash"] != arguments_ref.sha256:
            raise AdmissionDenied("APPROVAL_ARGUMENTS_MISMATCH")
        if arguments_ref.size_bytes > 1048576:
            raise AdmissionDenied("APPROVAL_ARGUMENTS_TOO_LARGE")
        arguments = loads(self.store.read_internal(arguments_ref, run_id=identity.run_id))
        display = review["arguments_display"]
        if display["mode"] == "reference":
            self.store.read_projection(display["content_ref"]["artifact_id"], run_id=identity.run_id)
            registered = self.registry.get_artifact(display["content_ref"]["artifact_id"])
            if (registered is None or asdict(registered.reference) != display["content_ref"]
                    or registered.source_artifact_id != arguments_ref.artifact_id):
                raise AdmissionDenied("APPROVAL_REVIEW_MISMATCH")
        proposal = {"identity": asdict(identity), "request_id": request_id, "call_id": call_id,
                    "arguments_ref": asdict(arguments_ref), "review": review,
                    "based_input_seq": based_input_seq, "context_revision": context_revision,
                    "expires_at": expires_at}
        binding_hash = request_digest(proposal)
        with self.database.snapshot() as connection:
            prior = connection.execute("SELECT * FROM human_proposals WHERE request_id=?", (request_id,)).fetchone()
        if prior is not None:
            if prior["binding_hash"] != binding_hash:
                raise IdempotencyConflict("Approval request already binds another proposal")
            return WaitRequest(**loads(prior["request"]))
        checked_arguments = ApprovalArguments.prepare(self.database, self.store, identity,
            worker_id=self.scheduler.worker_id, call_id=call_id, arguments_ref=arguments_ref, arguments=arguments,
            review=review, based_input_seq=based_input_seq, context_revision=context_revision)
        record = self.store.publish_raw(identity.run_id, canonical_bytes(proposal))
        request = WaitRequest(request_id, "approval", record.reference.artifact_id, based_input_seq, context_revision)
        with self.database.transaction() as tx:
            self.scheduler._ready()
            self.scheduler._admit(tx, identity)
            run = self._run(tx, identity)
            checked_arguments.recheck(tx, run)
            if (run["received_input_seq"], run["applied_input_seq"], run["context_revision"]) != (
                    based_input_seq, based_input_seq, context_revision):
                raise AdmissionDenied("CONTEXT_SUPERSEDED")
            if review["execution_policy_digest"] != run["execution_policy_digest"]:
                raise AdmissionDenied("POLICY_CHANGED")
            if expires_at is not None and self.scheduler.clock() >= datetime.fromisoformat(expires_at.replace("Z", "+00:00")):
                raise AdmissionDenied("APPROVAL_EXPIRED")
            prior = tx.execute("SELECT * FROM human_proposals WHERE request_id=?", (request_id,)).fetchone()
            if prior is not None:
                if prior["binding_hash"] != binding_hash:
                    raise IdempotencyConflict("Approval request already binds another proposal")
                return WaitRequest(**loads(prior["request"]))
            now = _stamp(self.scheduler.clock())
            self.registry.register(tx, record, kind="approval_proposal", created_at=now)
            tx.execute("INSERT INTO human_proposals VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (request_id, identity.run_id, identity.execution_epoch, call_id, request.proposal_ref,
                        arguments_ref.artifact_id, _json(asdict(request)), _json(review), binding_hash, expires_at, now))
            tx.commit()
        return request

    def _approval(self, tx: SqliteUnitOfWork, identity: GraphIdentity, binding: WaitBinding) -> sqlite3.Row:
        self._run(tx, identity)
        row = tx.execute("SELECT a.*,p.request,p.proposal_ref,p.binding_hash,p.review,p.expires_at "
                         "FROM approvals a JOIN human_proposals p USING(request_id) WHERE a.id=?", (binding.wait_id,)).fetchone()
        if row is None or binding.kind != "approval" or (
                row["run_id"], row["execution_epoch"], row["revision"]) != (
                    identity.run_id, identity.execution_epoch, binding.revision):
            raise AdmissionDenied("WAIT_BINDING_CONFLICT")
        return cast(sqlite3.Row, row)

    def _reason(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                run: sqlite3.Row, row: sqlite3.Row) -> str | None:
        request = loads(row["request"])
        if run["cancel_requested_at"] is not None or run["stop_reason"] is not None or run["status"] == "cancelling":
            return "RUN_STOPPING"
        if read_run_limits(tx, identity.run_id).deadline_exceeded(self.scheduler.clock()):
            return "RUN_DEADLINE_EXCEEDED"
        if row["expires_at"] and self.scheduler.clock() >= datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00")):
            return "APPROVAL_EXPIRED"
        if (run["received_input_seq"], run["applied_input_seq"], run["context_revision"]) != (
                request["based_input_seq"], request["based_input_seq"], request["context_revision"]):
            return "CONTEXT_SUPERSEDED"
        if loads(row["review"])["execution_policy_digest"] != run["execution_policy_digest"]:
            return "POLICY_CHANGED"
        return None

    async def prepare_wait(self, identity: GraphIdentity, request: WaitRequest) -> WaitBinding:
        if request.kind != "approval":
            return await self._questions().prepare_wait(identity, request)
        with self.database.transaction() as tx:
            self.scheduler._ready()
            run = self._run(tx, identity)
            proposal = tx.execute("SELECT * FROM human_proposals WHERE request_id=? AND run_id=? AND execution_epoch=?",
                                  (request.request_id, identity.run_id, identity.execution_epoch)).fetchone()
            if proposal is None or proposal["request"] != _json(asdict(request)):
                raise AdmissionDenied("APPROVAL_PROPOSAL_REQUIRED")
            prior = tx.execute("SELECT id,revision FROM approvals WHERE request_id=?", (request.request_id,)).fetchone()
            if prior is not None:
                return WaitBinding("approval", prior["id"], prior["revision"])
            if run["blocking_approval_id"] is not None or run["blocking_question_id"] is not None:
                raise AdmissionDenied("RUN_WAIT_SLOT_OCCUPIED")
            self.scheduler._admit(tx, identity)
            reason = self._reason(tx, identity, run, proposal)
            if reason:
                raise AdmissionDenied(reason)
            revision = tx.execute("SELECT coalesce(max(revision),0)+1 FROM approvals WHERE run_id=? AND call_id=?",
                                  (identity.run_id, proposal["call_id"])).fetchone()[0]
            wait_id = "approval_" + uuid4().hex
            tx.execute("INSERT INTO approvals (id,request_id,run_id,execution_epoch,call_id,revision,status,created_at) "
                       "VALUES (?,?,?,?,?,?,'preparing',?)", (wait_id, request.request_id, identity.run_id,
                        identity.execution_epoch, proposal["call_id"], revision, _stamp(self.scheduler.clock())))
            tx.execute("UPDATE runs SET blocking_approval_id=?,version=version+1 WHERE id=?", (wait_id, identity.run_id))
            tx.commit()
            return WaitBinding("approval", wait_id, revision)

    def _parked(self, tx: SqliteUnitOfWork, identity: GraphIdentity, position: GraphPosition,
                segment_id: str | None = None) -> sqlite3.Row:
        if position.identity != identity:
            raise AdmissionDenied("GRAPH_IDENTITY_CONFLICT")
        row = tx.execute("SELECT * FROM graph_segments WHERE run_id=? AND status='settled' ORDER BY rowid DESC LIMIT 1",
                         (identity.run_id,)).fetchone()
        if row is None or row["execution_epoch"] != identity.execution_epoch or row["position"] != _graph(position):
            raise AdmissionDenied("WAIT_STOPPED_POSITION_REQUIRED")
        if segment_id is not None and row["id"] != segment_id:
            raise AdmissionDenied("WAIT_SEGMENT_CONFLICT")
        drain = cast(DrainEvidence, decode_graph_document(row["drain"].encode(), expected_type=DrainEvidence,
                                                         expected_identity=identity))
        if not drain.driver_stopped or not drain.writers_stopped or drain.pending_writes or drain.write_failures or drain.checkpoint_id != position.checkpoint_id:
            raise AdmissionDenied("WAIT_STOPPED_POSITION_REQUIRED")
        return cast(sqlite3.Row, row)

    async def recheck_wait_entry(self, identity: GraphIdentity, request: WaitRequest, binding: WaitBinding,
                                 position: GraphPosition) -> WaitEntry:
        if binding.kind != self.wait_kind:
            return await self._questions().recheck_wait_entry(identity, request, binding, position)
        with self.database.transaction() as tx:
            row = self._approval(tx, identity, binding)
            if row["request"] != _json(asdict(request)):
                raise AdmissionDenied("WAIT_REQUEST_CONFLICT")
            if row["entry_dispatch_id"] is not None:
                if row["entry_origin"] != _graph(position):
                    raise AdmissionDenied("WAIT_ORIGINAL_POSITION_REQUIRED")
                return self._entry(row)
            self._parked(tx, identity, position)
            if position.waits or row["settled"]:
                raise AdmissionDenied("WAIT_ENTRY_CONFLICT")
            run = self._run(tx, identity)
            reason = self._reason(tx, identity, run, row)
            if reason:
                self._invalidate(tx, identity, row, reason)
            outcome = "withdrawn_unentered" if reason or row["status"] in ("invalidated", "withdrawn", "expired") else "enter"
            tx.execute(f"UPDATE {self.wait_table} SET entry_dispatch_id=?,entry_origin=?,entry_outcome=? WHERE id=?",
                       ("entry_" + uuid4().hex, _graph(position), outcome, binding.wait_id))
            entry = self._entry(self._approval(tx, identity, binding))
            tx.commit()
            return entry

    @staticmethod
    def _entry(row: sqlite3.Row) -> WaitEntry:
        return WaitEntry(WaitBinding("approval", row["id"], row["revision"]), row["entry_dispatch_id"],
                         row["entry_outcome"], row["entry_dispatch_id"])

    async def inspect_wait_entry(self, identity: GraphIdentity, entry: WaitEntry,
                                 position: GraphPosition) -> WaitEntry:
        if entry.binding.kind != self.wait_kind:
            return await self._questions().inspect_wait_entry(identity, entry, position)
        with self.database.transaction() as tx:
            row = self._approval(tx, identity, entry.binding)
            if self._entry(row) != entry:
                raise AdmissionDenied("WAIT_ENTRY_CONFLICT")
            self._parked(tx, identity, position)
            retirement = tx.execute("SELECT * FROM human_entry_retirements WHERE dispatch_id=?",
                                    (entry.dispatch_id,)).fetchone()
            if retirement is not None:
                if retirement["position"] != _graph(position) or position.waits:
                    raise AdmissionDenied("WAIT_ORIGINAL_POSITION_REQUIRED")
                return self._effective_entry(tx, row)
            if _graph(position) != row["entry_origin"]:
                if row["wait_position"] is None or loads(row["wait_position"]) not in [loads(_graph(wait)) for wait in position.waits]:
                    raise AdmissionDenied("WAIT_ORIGINAL_POSITION_REQUIRED")
            return entry

    def _effective_entry(self, tx: SqliteUnitOfWork, row: sqlite3.Row) -> WaitEntry:
        original = self._entry(row)
        retirement = tx.execute("SELECT id FROM human_entry_retirements WHERE dispatch_id=?",
                                (original.dispatch_id,)).fetchone()
        return original if retirement is None else WaitEntry(original.binding, original.dispatch_id,
                                                              "withdrawn_unentered", retirement["id"])

    def _unentered_recorded(self, tx: SqliteUnitOfWork, row: sqlite3.Row) -> bool:
        if row["unentered_recorded"]:
            return True
        return tx.execute("SELECT 1 FROM human_entry_retirements r JOIN human_unentered_receipts u "
                          "ON u.retirement_id=r.id WHERE r.dispatch_id=?", (row["entry_dispatch_id"],)).fetchone() is not None

    def retire_unentered(self, identity: GraphIdentity, proof: UnenteredWaitProof, segment_id: str) -> WaitEntry:
        """Consume a stopped adapter proof; do not release the slot before graph receipt."""
        if proof.entry.binding.kind != self.wait_kind:
            return self._questions().retire_unentered(identity, proof, segment_id)
        encoded = encode_graph_recovery_document(proof).decode("utf-8")
        with self.database.transaction() as tx:
            row = self._approval(tx, identity, proof.entry.binding)
            if self._entry(row) != proof.entry or row["entry_origin"] != _graph(proof.origin):
                raise AdmissionDenied("WAIT_ENTRY_CONFLICT")
            segment = self._parked(tx, identity, proof.position, segment_id)
            if segment["operation"] != "advance" or loads(segment["request"]).get("expected") != loads(row["entry_origin"]):
                raise AdmissionDenied("WAIT_ORIGINAL_POSITION_REQUIRED")
            if tx.execute("SELECT 1 FROM graph_segments WHERE run_id=? AND status IN ('reserved','unknown')",
                          (identity.run_id,)).fetchone():
                raise AdmissionDenied("WAIT_GRAPH_UNSETTLED")
            if row["wait_position"] is not None or tx.execute(
                    f"SELECT 1 FROM {self.intent_table} WHERE {self.intent_column}=?", (row["id"],)).fetchone():
                raise AdmissionDenied("WAIT_UNENTERED_UNVERIFIED")
            prior = tx.execute("SELECT * FROM human_entry_retirements WHERE dispatch_id=?",
                               (proof.entry.dispatch_id,)).fetchone()
            if prior is not None:
                if prior["proof"] != encoded or prior["segment_id"] != segment_id:
                    raise AdmissionDenied("WAIT_RETIREMENT_CONFLICT")
                return self._effective_entry(tx, row)
            if row["settled"]:
                raise AdmissionDenied("WAIT_ALREADY_SETTLED")
            reason = self._reason(tx, identity, self._run(tx, identity), row)
            if reason:
                self._invalidate(tx, identity, row, reason)
            elif row["status"] not in ("invalidated", "withdrawn", "expired"):
                raise AdmissionDenied("WAIT_WITHDRAWAL_REQUIRED")
            retirement_id = "retirement_" + uuid4().hex
            tx.execute("INSERT INTO human_entry_retirements VALUES (?,?,?,?,?,?,?,?)",
                       (retirement_id, proof.entry.dispatch_id,
                        row["id"] if self.wait_kind == "approval" else None,
                        row["id"] if self.wait_kind == "question" else None, segment_id, encoded,
                        _graph(proof.position), _stamp(self.scheduler.clock())))
            tx.execute(f"UPDATE {self.wait_table} SET confirmed_segment_id=? WHERE id=?", (segment_id, row["id"]))
            result = self._effective_entry(tx, row)
            tx.commit()
            return result

    async def settle_unentered_wait(self, identity: GraphIdentity, entry: WaitEntry) -> None:
        if entry.binding.kind != self.wait_kind:
            return await self._questions().settle_unentered_wait(identity, entry)
        with self.database.transaction() as tx:
            row = self._approval(tx, identity, entry.binding)
            if self._effective_entry(tx, row) != entry or entry.outcome != "withdrawn_unentered" or row["wait_position"] is not None:
                raise AdmissionDenied("WAIT_UNENTERED_UNVERIFIED")
            if row["entry_outcome"] == "withdrawn_unentered":
                tx.execute(f"UPDATE {self.wait_table} SET unentered_recorded=1 WHERE id=?", (entry.binding.wait_id,))
            elif not self._unentered_recorded(tx, row):
                tx.execute("INSERT INTO human_unentered_receipts VALUES (?,?)", (entry.evidence_ref, _stamp(self.scheduler.clock())))
            tx.commit()

    def _intent(self, tx: SqliteUnitOfWork, row: sqlite3.Row, kind: str, payload: dict[str, Any]) -> str:
        prior = tx.execute(f"SELECT id FROM {self.intent_table} WHERE {self.intent_column}=?", (row["id"],)).fetchone()
        if prior is not None:
            return cast(str, prior["id"])
        if row["wait_position"] is None:
            raise AdmissionDenied("WAIT_INTERRUPT_REQUIRED")
        intent_id = "intent_" + uuid4().hex
        tx.execute(f"INSERT INTO {self.intent_table} (id,{self.intent_column},kind,target,payload,status,created_at) "
                   "VALUES (?,?,?,?,?,'pending',?)", (intent_id, row["id"], kind, row["wait_position"],
                    _json(payload), _stamp(self.scheduler.clock())))
        return intent_id

    def _invalidate(self, tx: SqliteUnitOfWork, identity: GraphIdentity, row: sqlite3.Row, reason: str) -> None:
        if row["status"] in ("preparing", "pending", "approved"):
            status = "expired" if reason in ("APPROVAL_EXPIRED", "RUN_DEADLINE_EXCEEDED") else "invalidated"
            tx.execute("UPDATE approvals SET status=?,version=version+1,invalidation_reason=? WHERE id=?",
                       (status, reason, row["id"]))
            tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (identity.run_id,))
            _event(tx, identity.run_id, "approval.invalidated", {"approval_id": row["id"],
                   "approval_revision": row["revision"], "version": row["version"] + 1, "reason": reason},
                   _stamp(self.scheduler.clock()))
        if row["wait_position"] is not None and not row["settled"]:
            self._intent(tx, row, "withdraw" if reason == "RUN_STOPPING" else "refresh", {"reason": reason})
            self._running(tx, identity)

    def _running(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> None:
        run = self._run(tx, identity)
        if run["status"] == "waiting_approval":
            tx.execute("UPDATE runs SET status='running',version=version+1 WHERE id=?", (identity.run_id,))
            _event(tx, identity.run_id, "run.status_changed", {"from": "waiting_approval", "to": "running"},
                   _stamp(self.scheduler.clock()))

    def reconcile_control(self, identity: GraphIdentity, binding: WaitBinding) -> None:
        """Persist invalidation even while paused; never replace an existing decision."""
        if binding.kind != self.wait_kind:
            return self._questions().reconcile_control(identity, binding)
        with self.database.transaction() as tx:
            row = self._approval(tx, identity, binding)
            reason = self._reason(tx, identity, self._run(tx, identity), row)
            if reason:
                self._invalidate(tx, identity, row, reason)
            tx.commit()

    def confirm_wait(self, identity: GraphIdentity, binding: WaitBinding, evidence: WaitEvidence,
                     segment_id: str) -> None:
        """Called by the coordinator with actual graph inspection after settling."""
        if binding.kind != self.wait_kind:
            return self._questions().confirm_wait(identity, binding, evidence, segment_id)
        encode_graph_document(evidence)
        if evidence.binding != binding or evidence.position is None:
            raise AdmissionDenied("WAIT_EVIDENCE_REQUIRED")
        with self.database.transaction() as tx:
            row = self._approval(tx, identity, binding)
            segment = self._parked(tx, identity, evidence.position, segment_id)
            if tx.execute("SELECT 1 FROM graph_segments WHERE run_id=? AND status IN ('reserved','unknown')",
                          (identity.run_id,)).fetchone():
                raise AdmissionDenied("WAIT_GRAPH_UNSETTLED")
            if row["settled"]:
                if row["confirmed_segment_id"] == segment_id:
                    return
                raise AdmissionDenied("WAIT_ALREADY_SETTLED")
            run = self._run(tx, identity)
            if evidence.status == "entered":
                if (row["entry_outcome"] != "enter" or evidence.target is None or tx.execute(
                        "SELECT 1 FROM human_entry_retirements WHERE dispatch_id=?", (row["entry_dispatch_id"],)).fetchone()):
                    raise AdmissionDenied("WAIT_ENTRY_UNVERIFIED")
                if row["wait_position"] is None and (segment["operation"] != "advance"
                        or loads(segment["request"]).get("expected") != loads(row["entry_origin"])):
                    raise AdmissionDenied("WAIT_ORIGINAL_POSITION_REQUIRED")
                target = _graph(evidence.target)
                if row["wait_position"] is not None and row["wait_position"] != target:
                    raise AdmissionDenied("WAIT_ORIGINAL_POSITION_REQUIRED")
                tx.execute(f"UPDATE {self.wait_table} SET wait_position=?,confirmed_segment_id=? WHERE id=?",
                           (target, segment_id, binding.wait_id))
                row = self._approval(tx, identity, binding)
                reason = self._reason(tx, identity, run, row)
                if reason or row["status"] in ("invalidated", "withdrawn", "expired"):
                    self._invalidate(tx, identity, row, reason or row["invalidation_reason"])
                elif row["status"] == "preparing":
                    self._publish_wait(tx, identity, binding, row, run)
            elif evidence.status == "consumed":
                intent = tx.execute(f"SELECT * FROM {self.intent_table} WHERE {self.intent_column}=?", (binding.wait_id,)).fetchone()
                if intent is None or intent["id"] != evidence.intent_id or intent["status"] != "dispatched" or intent["dispatch_segment_id"] != segment_id or segment["operation"] != "resume":
                    raise AdmissionDenied("WAIT_CONSUMPTION_UNVERIFIED")
                reason = self._reason(tx, identity, run, row)
                if reason:
                    self._invalidate(tx, identity, row, reason)
                tx.execute(f"UPDATE {self.intent_table} SET status='settled',settled_at=? WHERE id=?",
                           (_stamp(self.scheduler.clock()), intent["id"]))
                self._release(tx, identity, binding, segment_id)
            elif evidence.status in ("not_entered", "unverified"):
                if row["wait_position"] is not None or evidence.position.waits or segment["operation"] != "advance":
                    raise AdmissionDenied("WAIT_UNENTERED_UNVERIFIED")
                if not self._unentered_recorded(tx, row):
                    self._confirm_retirement_boundary(tx, row, evidence.position, segment)
                    tx.commit()
                    return
                self._release(tx, identity, binding, segment_id)
            else:
                raise AdmissionDenied("WAIT_EVIDENCE_REQUIRED")
            tx.commit()

    def _confirm_retirement_boundary(self, tx: SqliteUnitOfWork, row: sqlite3.Row,
                                     position: GraphPosition, segment: sqlite3.Row) -> None:
        """The retired await node stops before its separate receipt node."""
        retirement = tx.execute("SELECT position FROM human_entry_retirements WHERE dispatch_id=?",
                                (row["entry_dispatch_id"],)).fetchone()
        if retirement is None:
            raise AdmissionDenied("WAIT_UNENTERED_UNVERIFIED")
        origin = cast(GraphPosition, decode_graph_document(retirement["position"].encode(), expected_type=GraphPosition))
        if (loads(segment["request"]).get("expected") != loads(retirement["position"])
                or position.identity != origin.identity or position.checkpoint_id != origin.checkpoint_id
                or position.next_nodes != origin.next_nodes or position.tasks[:-1] != origin.tasks[:-1]
                or len(position.tasks) != len(origin.tasks) or not position.tasks
                or position.tasks[-1].node != "settle_unentered_wait"
                or position.tasks[-1].checkpoint_namespace != origin.tasks[-1].checkpoint_namespace
                or position.tasks[-1].checkpoint_id == origin.tasks[-1].checkpoint_id):
            raise AdmissionDenied("WAIT_UNENTERED_UNVERIFIED")
        # This permits only the receipt node's next bounded segment. The slot
        # remains held until settle_unentered_wait writes its durable receipt.
        tx.execute(f"UPDATE {self.wait_table} SET confirmed_segment_id=? WHERE id=?", (segment["id"], row["id"]))

    def _publish_wait(self, tx: SqliteUnitOfWork, identity: GraphIdentity, binding: WaitBinding,
                      row: sqlite3.Row, run: sqlite3.Row) -> None:
        if run["status"] != "running":
            raise AdmissionDenied("WAIT_RUN_STATE_CONFLICT")
        tx.execute("UPDATE approvals SET status='pending',version=version+1 WHERE id=?", (binding.wait_id,))
        tx.execute("UPDATE runs SET status='waiting_approval',version=version+1 WHERE id=?", (identity.run_id,))
        now = _stamp(self.scheduler.clock())
        request = loads(row["request"])
        _event(tx, identity.run_id, "approval.requested", {"approval_id": row["id"], "call_id": row["call_id"],
               "approval_revision": row["revision"], "version": row["version"] + 1, "status": "pending",
               "context_revision": request["context_revision"], "based_input_seq": request["based_input_seq"]}, now)
        _event(tx, identity.run_id, "run.status_changed", {"from": "running", "to": "waiting_approval",
               "approval_id": binding.wait_id}, now)

    def _release(self, tx: SqliteUnitOfWork, identity: GraphIdentity, binding: WaitBinding, segment_id: str) -> None:
        changed = tx.execute(f"UPDATE runs SET {self.slot_column}=NULL,version=version+1 WHERE id=? AND {self.slot_column}=?",
                             (identity.run_id, binding.wait_id))
        if changed.rowcount != 1:
            raise AdmissionDenied("RUN_WAIT_SLOT_CONFLICT")
        tx.execute(f"UPDATE {self.wait_table} SET settled=1,confirmed_segment_id=? WHERE id=?", (segment_id, binding.wait_id))

    def _projection(self, row: sqlite3.Row) -> dict[str, Any]:
        request = loads(row["request"])
        result = {"id": row["id"], "run_id": row["run_id"], "call_id": row["call_id"],
                  "approval_revision": row["revision"], "version": row["version"], "status": row["status"],
                  "decision": row["decision"], "decided_at": row["decided_at"],
                  "context_revision": request["context_revision"], "based_input_seq": request["based_input_seq"],
                  "binding_hash": row["binding_hash"], "expires_at": row["expires_at"], "review": loads(row["review"])}
        if row["invalidation_reason"] is not None:
            result["invalidation_reason"] = row["invalidation_reason"]
        validate("../approval-v2/approval.schema.json", result, "Approval", version=2)
        return result

    def get(self, identity: GraphIdentity, binding: WaitBinding) -> dict[str, Any]:
        if binding.kind != self.wait_kind:
            return self._questions().get(identity, binding)
        with self.database.transaction() as tx:
            return self._projection(self._approval(tx, identity, binding))

    def pending_bindings(self, identity: GraphIdentity) -> tuple[WaitBinding, ...]:
        """Only dispatched entries need coordinator inspection at the next stop."""
        with self.database.transaction() as tx:
            self._run(tx, identity)
            rows = tx.execute(f"SELECT id,revision FROM {self.wait_table} WHERE run_id=? AND execution_epoch=? AND settled=0 "
                              "AND (entry_outcome='enter' OR unentered_recorded=1)",
                              (identity.run_id, identity.execution_epoch)).fetchall()
            bindings = tuple(WaitBinding(self.wait_kind, row["id"], row["revision"]) for row in rows)
        return bindings + self._questions().pending_bindings(identity) if self.wait_kind == "approval" else bindings

    def check_advance(self, tx: SqliteUnitOfWork, identity: GraphIdentity, expected: GraphPosition) -> None:
        """Do not reserve another segment across unconfirmed human evidence."""
        self._run(tx, identity)
        segment = self._parked(tx, identity, expected)
        row = tx.execute(f"SELECT entry_dispatch_id,confirmed_segment_id FROM {self.wait_table} "
                         "WHERE run_id=? AND execution_epoch=? AND settled=0",
                         (identity.run_id, identity.execution_epoch)).fetchone()
        if row is not None and row["entry_dispatch_id"] is not None and row["confirmed_segment_id"] != segment["id"]:
            raise AdmissionDenied("WAIT_CONFIRMATION_REQUIRED")
        if self.wait_kind == "approval":
            self._questions().check_advance(tx, identity, expected)

    def _receipt_binding(self, tx: SqliteUnitOfWork, identity: GraphIdentity, binding: WaitBinding) -> None:
        """A historical receipt retains its scope after execution ownership changes."""
        self.scheduler.lease.require_held()
        row = tx.execute(f"SELECT w.run_id,w.revision,r.graph_thread_id,c.graph_version,c.state_schema_version "
                         f"FROM {self.wait_table} w JOIN runs r ON r.id=w.run_id "
                         "JOIN run_configurations c ON c.run_id=r.id WHERE w.id=?", (binding.wait_id,)).fetchone()
        if row is None or binding.kind != self.wait_kind or tuple(row) != (
                identity.run_id, binding.revision, identity.graph_thread_id,
                identity.graph_version, identity.state_schema_version):
            raise AdmissionDenied("WAIT_BINDING_CONFLICT")

    def decide(self, identity: GraphIdentity, binding: WaitBinding, request: dict[str, Any], *,
               idempotency_key: str) -> dict[str, Any]:
        with self.scheduler.health.lifecycle.operation():
            return self._decide(identity, binding, request, idempotency_key=idempotency_key)

    def _decide(self, identity: GraphIdentity, binding: WaitBinding, request: dict[str, Any], *,
                idempotency_key: str, admit: Callable[[SqliteUnitOfWork], None] | None = None) -> dict[str, Any]:
        validate("api.schema.json", request, "ApprovalDecisionRequest", version=2)
        for key in ("approval_revision", "expected_run_version", "expected_approval_version"):
            if type(request[key]) is not int:
                raise ValueError("Decision counters must be integers")
        scope = "approval:" + binding.wait_id
        with self.database.transaction() as tx:
            self._receipt_binding(tx, identity, binding)
            prior = tx.find_receipt(scope, idempotency_key, request)
            if prior is not None:
                return cast(dict[str, Any], prior.response_body)
            if admit is not None:
                admit(tx)
            self.scheduler._ready()
            row = self._approval(tx, identity, binding)
            run = self._run(tx, identity)
            if run["status"] != "waiting_approval" or row["status"] != "pending" or row["wait_position"] is None or run["blocking_approval_id"] != binding.wait_id:
                raise AdmissionDenied("APPROVAL_NOT_PENDING")
            if (request["approval_revision"], request["expected_approval_version"], request["expected_run_version"]) != (
                    row["revision"], row["version"], run["version"]):
                raise AdmissionDenied("APPROVAL_VERSION_CONFLICT")
            reason = self._reason(tx, identity, run, row)
            if reason:
                raise AdmissionDenied(reason)
            decision = request["decision"]
            now = _stamp(self.scheduler.clock())
            tx.execute("UPDATE approvals SET status=?,decision=?,decided_at=?,version=version+1 WHERE id=?",
                       ("approved" if decision == "approve" else "denied", decision, now, binding.wait_id))
            intent_id = self._intent(tx, row, "decision", {"decision": decision, "binding_hash": row["binding_hash"]})
            self._running(tx, identity)
            _event(tx, identity.run_id, "approval.decided", {"approval_id": binding.wait_id,
                   "approval_revision": binding.revision, "version": row["version"] + 1, "decision": decision}, now)
            run = self._run(tx, identity)
            response = {"approval": self._projection(self._approval(tx, identity, binding)),
                        "run": run_projection(run, loads(run["config_snapshot"])), "resume_intent_id": intent_id}
            validate("../approval-v2/approval.schema.json", response, "ApprovalResponse", version=2)
            tx.store_receipt(scope, idempotency_key, request, 200, response, now)
            tx.commit()
            return response

    def pending_intent(self, identity: GraphIdentity, binding: WaitBinding) -> ResumeIntent:
        if binding.kind != self.wait_kind:
            return self._questions().pending_intent(identity, binding)
        with self.database.transaction() as tx:
            self._approval(tx, identity, binding)
            row = tx.execute(f"SELECT * FROM {self.intent_table} WHERE {self.intent_column}=?", (binding.wait_id,)).fetchone()
            if row is None or row["status"] == "settled":
                raise AdmissionDenied("WAIT_INTENT_UNAVAILABLE")
            return self._resume(row)

    @staticmethod
    def _resume(row: sqlite3.Row) -> ResumeIntent:
        target = cast(WaitPosition, decode_graph_document(row["target"].encode(), expected_type=WaitPosition))
        return ResumeIntent(row["id"], target, row["kind"], row["id"])

    def reserve_resume(self, tx: SqliteUnitOfWork, identity: GraphIdentity, intent: ResumeIntent,
                       expected: GraphPosition, segment_id: str) -> None:
        """Hook called inside the coordinator's graph reservation transaction."""
        if intent.target.binding.kind != self.wait_kind:
            return self._questions().reserve_resume(tx, identity, intent, expected, segment_id)
        row = self._approval(tx, identity, intent.target.binding)
        self.scheduler._ready()
        self.scheduler._admit(tx, identity)
        self._parked(tx, identity, expected)
        prior = tx.execute(f"SELECT * FROM {self.intent_table} WHERE {self.intent_column}=?", (row["id"],)).fetchone()
        if prior is None or self._resume(prior) != intent or intent.target not in expected.waits or row["wait_position"] != _graph(intent.target):
            raise AdmissionDenied("WAIT_INTENT_CONFLICT")
        if prior["status"] != "pending":
            raise AdmissionDenied("WAIT_INTENT_ALREADY_DISPATCHED")
        tx.execute(f"UPDATE {self.intent_table} SET status='dispatched',dispatch_segment_id=? WHERE id=?",
                   (segment_id, intent.intent_id))

    async def after_wait(self, identity: GraphIdentity, request: WaitRequest,
                         consumption: WaitConsumption | None, entry: WaitEntry) -> WaitRoute:
        if entry.binding.kind != self.wait_kind:
            return await self._questions().after_wait(identity, request, consumption, entry)
        with self.database.transaction() as tx:
            row = self._approval(tx, identity, entry.binding)
            if row["request"] != _json(asdict(request)) or self._effective_entry(tx, row) != entry or not row["settled"]:
                raise AdmissionDenied("WAIT_CONSUMPTION_UNCONFIRMED")
            if consumption is None:
                if not self._unentered_recorded(tx, row):
                    raise AdmissionDenied("WAIT_CONSUMPTION_UNCONFIRMED")
            else:
                intent = tx.execute(f"SELECT * FROM {self.intent_table} WHERE {self.intent_column}=?", (row["id"],)).fetchone()
                if intent is None or intent["status"] != "settled" or consumption != WaitConsumption(
                        entry.binding, intent["id"], intent["kind"], intent["id"]):
                    raise AdmissionDenied("WAIT_CONSUMPTION_UNCONFIRMED")
            run = self._run(tx, identity)
            if run["status"] in ("recovering", "recovery_required"):
                return "recovery_required"
            if (run["cancel_requested_at"] is not None or run["stop_reason"] is not None
                    or run["status"] in ("cancelling", "cancelled", "failed", "succeeded")
                    or read_run_limits(tx, identity.run_id).deadline_exceeded(self.scheduler.clock())):
                return "stopping"
            if run["pause_status"] != "active":
                return "paused"
            if run["received_input_seq"] != run["applied_input_seq"]:
                return "input_sync"
            return "proceed"
