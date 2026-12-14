"""Transactional decisions for the explicitly versioned model retry gate."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

from collections.abc import Awaitable, Callable
from dataclasses import asdict
from datetime import datetime
import sqlite3
from typing import Any, Literal, cast

from contracts.validation import loads
from devflow.agent.agent_documents import decode_agent_document, encode_agent_document
from devflow.agent.decisions import DecisionBasis, DecisionSource, PlanDocument
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork, request_digest
from devflow.runtime.agent_sources import AgentSourceService
from devflow.runtime.models import ModelGateway, ModelProtocol, _MAX, _RETRYABLE
from devflow.runtime.compaction_attempts import require_compaction_preparation
from devflow.runtime.compaction_successor_authority import require_adopted_successor
from devflow.runtime.compaction_successor_records import require_successor_record
from devflow.runtime.compaction_fallback_authority import fallback_for_step, require_fallback_preparation
from devflow.runtime.compaction_versions import COMPACTION_GRAPHS
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelOutcome, PreparedModelStep
from devflow.runtime.ports.controlled_run import CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.compaction_link import PreparedCompactionLink
from devflow.runtime.ports.compaction_fallback import PreparedCompactionFallback
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from devflow.runtime.ports.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.runtime.ports.model_retry_resolution import ModelRetryResolution
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.scheduler import _stamp
from devflow.tools.validation import canonical_bytes


Disposition = Literal["wait", "ready", "superseded"]
_FORMAT = "devflow.model-retry-decision.v1"
_SOURCE_CHANGES = frozenset({"CONTEXT_SOURCE_CHANGED", "CONTEXT_SOURCE_EXPIRED", "CONTEXT_SUPERSEDED"})


class ModelRetryService:
    def __init__(self, gateway: ModelGateway, sources: AgentSourceService, *,
                 checkpoint_check: Callable[[GraphIdentity, PreparedModelStep, ModelOutcome], Awaitable[GraphPosition]] | None = None,
                 compaction_checkpoint_check: Callable[[GraphIdentity, CompactionRequest, PreparedModelStep, ModelOutcome],
                                                       Awaitable[GraphPosition]] | None = None,
                 successor_checkpoint_check: Callable[[GraphIdentity, PreparedCompactionLink, ModelOutcome],
                                                      Awaitable[GraphPosition]] | None = None,
                 fallback_checkpoint_check: Callable[[GraphIdentity, PreparedCompactionFallback, ModelOutcome],
                                                     Awaitable[GraphPosition]] | None = None) -> None:
        if gateway.scheduler is not sources.scheduler or gateway._sources != sources.source_check:
            raise ValueError("Retry decisions require the original model and source services")
        self.gateway, self.sources = gateway, sources
        self.scheduler, self.database = gateway.scheduler, gateway.database
        self._checkpoint = checkpoint_check
        self._compaction_checkpoint = compaction_checkpoint_check
        self._successor_checkpoint = successor_checkpoint_check
        self._fallback_checkpoint = fallback_checkpoint_check

    def _fault(self) -> None:
        if self.scheduler.health.snapshot().status != "storage_fault":
            self.scheduler.health.storage_fault("MODEL_RETRY_STORAGE_UNAVAILABLE")

    def _position(self, tx: SqliteUnitOfWork, identity: GraphIdentity, *, active: bool,
                  expected: GraphPosition | None = None) -> GraphPosition:
        version = identity.graph_version, identity.state_schema_version
        logical = version in {(LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION),
                              *COMPACTION_GRAPHS}
        if (version not in {(CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION),
                            (LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION),
                            *COMPACTION_GRAPHS}
                or logical != (self.gateway.protocol is ModelProtocol.ATTEMPT_V1)):
            raise AdmissionDenied("MODEL_RETRY_GRAPH_UNSUPPORTED")
        self.scheduler.lease.require_held()
        run = tx.execute("SELECT r.execution_epoch,r.worker_id,r.graph_thread_id,c.graph_version,c.state_schema_version "
            "FROM runs r JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (identity.run_id,)).fetchone()
        if run is None or tuple(run) != (identity.execution_epoch, self.scheduler.worker_id,
                identity.graph_thread_id, identity.graph_version, identity.state_schema_version):
            raise AdmissionDenied("MODEL_RETRY_IDENTITY_CONFLICT")
        row = tx.execute("SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                         (identity.run_id,)).fetchone()
        if (row is None or (row["execution_epoch"], row["worker_id"]) != (
                identity.execution_epoch, self.scheduler.worker_id)
                or row["status"] != ("reserved" if active else "settled")
                or active and row["operation"] != "advance"):
            raise AdmissionDenied("MODEL_RETRY_GRAPH_ORIGIN_REQUIRED")
        try:
            document = loads(row["request"])["expected"] if active else loads(row["position"])
            position = cast(GraphPosition, decode_graph_document(canonical_bytes(document), expected_type=GraphPosition))
        except (ValueError, TypeError, KeyError) as error:
            raise StorageError("MODEL_RETRY_GRAPH_RECORD_CORRUPT") from error
        if (position.identity != identity or position.kind != "boundary" or position.waits
                or not position.tasks or position.tasks[-1].node != "retry_gate"
                or expected is not None and position != expected):
            raise AdmissionDenied("MODEL_RETRY_GRAPH_ORIGIN_REQUIRED")
        return position

    def _facts(self, tx: SqliteUnitOfWork, identity: GraphIdentity, prepared: PreparedModelStep,
               outcome: ModelOutcome) -> tuple[sqlite3.Row, sqlite3.Row, dict[str, Any]]:
        try:
            step = self.gateway._read_step(tx, prepared)
        except AdmissionDenied:
            raise
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            raise StorageError("MODEL_RETRY_STEP_CORRUPT") from error
        self.gateway._attempt_limits(tx, identity, step, require_preparation=True)
        attempt = tx.execute("SELECT * FROM model_attempts WHERE id=? AND model_step_id=? AND run_id=?",
            (outcome.attempt_id, prepared.model_step_id, identity.run_id)).fetchone()
        if (outcome.kind != "retry_wait" or outcome.model_step_id != prepared.model_step_id
                or step["run_id"] != identity.run_id or attempt is None
                or (attempt["execution_epoch"], attempt["worker_id"]) != (
                    identity.execution_epoch, self.scheduler.worker_id)
                or attempt["retry_ref"] != outcome.retry_ref or not outcome.retry_ref
                or attempt["error_code"] != outcome.error_code or outcome.error_code not in _RETRYABLE
                or attempt["status"] not in {"failed", "unknown"} or attempt["retry_at"] is None
                or attempt["result"] is None or attempt["local_finished_at"] is None):
            raise AdmissionDenied("MODEL_RETRY_BINDING_MISMATCH")
        retirement = tx.execute("SELECT * FROM model_retirements WHERE id=?", (attempt["local_retirement_ref"],)).fetchone()
        if (retirement is None or (retirement["attempt_id"], retirement["execution_epoch"], retirement["worker_id"],
                retirement["request_task_done"], retirement["provider_closed"]) != (
                attempt["id"], identity.execution_epoch, self.scheduler.worker_id, 1, 1)):
            raise AdmissionDenied("MODEL_RETIREMENT_UNVERIFIED")
        try:
            request, result = loads(attempt["request"]), loads(attempt["result"])
            if not isinstance(request, dict) or not isinstance(result, dict):
                raise ValueError("Original retry attempt documents must be objects")
            self.gateway._validate("ModelAttemptRequest", request)
            self.gateway._validate("ModelAttemptResult", result, request=request)
            original = loads(step["request"])
            fingerprint = request_digest({"request": original, "basis": loads(step["basis"]),
                "role": step["role"], "schema": step["expected_output_schema"],
                "bound": step["input_bound"], "counter": step["counter_version"]})
            original["expected_step_version"] = request["step"]["expected_step_version"]
            retry_at = datetime.fromisoformat(attempt["retry_at"].replace("Z", "+00:00"))
            if (retry_at.tzinfo is None or result["status"] != attempt["status"]
                    or result["error_code"] != outcome.error_code or result["response_complete"]
                    or fingerprint != step["request_hash"]
                    or canonical_bytes(request["step"]) != canonical_bytes(original)
                    or request["request_id"] != attempt["request_id"]
                    or request["attempt_id"] != attempt["id"] or request["attempt_no"] != attempt["attempt_no"]
                    or request["execution_epoch"] != identity.execution_epoch
                    or request["step"]["model_step_id"] != prepared.model_step_id
                    or request["step"]["context"]["run_id"] != identity.run_id):
                raise ValueError("Original retry attempt differs")
            facts = {"step_request_hash": step["request_hash"], "attempt_request_hash": request_digest(request),
                "attempt_result_hash": request_digest(result), "retirement": dict(retirement),
                "retry_at": attempt["retry_at"]}
        except (ValueError, TypeError, KeyError) as error:
            raise StorageError("MODEL_RETRY_ATTEMPT_CORRUPT") from error
        return step, attempt, facts

    @staticmethod
    def _request(position: GraphPosition, prepared: PreparedModelStep, outcome: ModelOutcome) -> dict[str, Any]:
        return {"identity": asdict(position.identity), "step": asdict(prepared), "outcome": asdict(outcome),
                "origin": loads(encode_graph_document(position))}

    def _prior(self, tx: SqliteUnitOfWork, request: dict[str, Any], facts: dict[str, Any]) -> ModelRetryResolution | None:
        key = request_digest(request)
        try:
            prior = tx.find_receipt("model_retry:" + request["outcome"]["attempt_id"], key, request)
            if prior is None:
                return None
            body = prior.response_body
            if (prior.response_status != 200 or type(body) is not dict
                    or set(body) != {"format", "request", "facts", "resolution", "reason"}
                    or body["format"] != _FORMAT
                    or canonical_bytes(body["request"]) != canonical_bytes(request)
                    or canonical_bytes(body["facts"]) != canonical_bytes(facts)):
                raise ValueError("Original retry receipt differs")
            value = body["resolution"]
            resolution = ModelRetryResolution(GraphIdentity(**value["identity"]), PreparedModelStep(**value["step"]),
                ModelOutcome(**value["original_outcome"]), value["disposition"], value["decision_ref"])
            encode_graph_document(resolution.identity)
            encode_agent_document(resolution.step)
            encode_agent_document(resolution.original_outcome)
            if (body["reason"] is not None if resolution.disposition != "superseded" else
                    body["reason"] not in _SOURCE_CHANGES | {"MODEL_CONTEXT_SUPERSEDED", "CONTEXT_SOURCE_INVALIDATED",
                        "AGENT_PLAN_SUPERSEDED", "AGENT_EVIDENCE_SUPERSEDED"}):
                raise ValueError("Original retry reason differs")
            if canonical_bytes(asdict(resolution)) != canonical_bytes(value) or resolution.decision_ref != "retry_decision_" + key or (
                    value["identity"], value["step"], value["original_outcome"]) != (
                    request["identity"], request["step"], request["outcome"]):
                raise ValueError("Original retry decision differs")
            return resolution
        except IdempotencyConflict as error:
            # The key is derived from this request, so a different hash is corrupt storage.
            raise StorageError("MODEL_RETRY_RECEIPT_CORRUPT") from error
        except (ValueError, TypeError, KeyError) as error:
            raise StorageError("MODEL_RETRY_RECEIPT_CORRUPT") from error

    def _history(self, tx: SqliteUnitOfWork, request: dict[str, Any], facts: dict[str, Any]) -> bool:
        """A later checkpoint retains every original decision and its attempt facts."""
        rows = tx.execute("SELECT idempotency_key,response_body FROM command_receipts WHERE scope=?",
                          ("model_retry:" + request["outcome"]["attempt_id"],)).fetchall()
        for row in rows:
            try:
                previous = loads(row["response_body"])["request"]
                origin = cast(GraphPosition, decode_graph_document(
                    canonical_bytes(previous["origin"]), expected_type=GraphPosition))
                if (set(previous) != set(request) or request_digest(previous) != row["idempotency_key"]
                        or canonical_bytes(previous["identity"]) != canonical_bytes(request["identity"])
                        or canonical_bytes(previous["step"]) != canonical_bytes(request["step"])
                        or canonical_bytes(previous["outcome"]) != canonical_bytes(request["outcome"])
                        or asdict(origin.identity) != request["identity"] or origin.kind != "boundary"
                        or origin.waits or not origin.tasks or origin.tasks[-1].node != "retry_gate"):
                    raise ValueError("Original retry history differs")
                self._prior(tx, previous, facts)
            except (ValueError, TypeError, KeyError) as error:
                raise StorageError("MODEL_RETRY_RECEIPT_CORRUPT") from error
        return bool(rows)

    def _positive_source_supersession(self, tx: SqliteUnitOfWork, basis: DecisionBasis,
                                      code: str, now: datetime) -> None:
        """Require durable current plan/evidence facts before superseding a retry.

        AgentSourceService intentionally exposes a compact current-state view and
        treats an unavailable plan or evidence item as absent. Retry resolution
        must not turn that absence into a supersession decision.
        """
        snapshot = self.sources._bound(tx, basis)
        self.sources.ledger_source_check(tx, basis, now)
        original_plan = snapshot["plan"]
        if original_plan is not None:
            original = cast(PlanDocument, decode_agent_document(
                canonical_bytes(original_plan), expected_type=PlanDocument))
            row = tx.execute("SELECT document FROM agent_plans WHERE run_id=? AND plan_id=? AND version=?",
                (basis.run_id, original.pointer.plan_id, original.pointer.version)).fetchone()
            if row is None or canonical_bytes(loads(row[0])) != canonical_bytes(original_plan):
                raise AdmissionDenied("AGENT_PLAN_UNAVAILABLE")
            evidence = self.sources._evidence(tx, basis.run_id, original, now,
                excluding_assembly=basis.sources.assembly_id)
            by_id = {item["evidence_id"]: item for item in evidence}
            if any(item["evidence_id"] not in by_id or canonical_bytes(by_id[item["evidence_id"]]) != canonical_bytes(item)
                   for item in snapshot["evidence"]):
                raise AdmissionDenied("AGENT_EVIDENCE_UNAVAILABLE")
        head = tx.execute("SELECT plan_id,plan_version FROM agent_plan_heads WHERE run_id=?",
                          (basis.run_id,)).fetchone()
        if head is None:
            raise AdmissionDenied("AGENT_PLAN_UNAVAILABLE")
        plan = self.sources._plan(tx, basis.run_id)
        if plan is None:
            if code == "AGENT_PLAN_SUPERSEDED" and original_plan is not None and tuple(head) == (None, None):
                invalidation = tx.execute("SELECT reason FROM agent_plan_invalidations "
                    "WHERE run_id=? AND plan_id=? AND plan_version=?",
                    (basis.run_id, original.pointer.plan_id, original.pointer.version)).fetchone()
                if invalidation is not None and invalidation[0] == "replan_requested":
                    return
            raise AdmissionDenied("AGENT_PLAN_UNAVAILABLE")
        if tuple(head) != (plan.pointer.plan_id, plan.pointer.version) or tx.execute(
                "SELECT 1 FROM agent_plan_invalidations WHERE run_id=? AND plan_id=? AND plan_version=?",
                (basis.run_id, plan.pointer.plan_id, plan.pointer.version)).fetchone():
            raise AdmissionDenied("AGENT_PLAN_UNAVAILABLE")
        self.sources.ledger_source_check(tx, plan.basis, now)
        try:
            current_plan = loads(encode_agent_document(plan))
        except (ValueError, TypeError, KeyError) as error:
            raise StorageError("MODEL_RETRY_SOURCE_CORRUPT") from error
        if code == "AGENT_PLAN_SUPERSEDED":
            if snapshot["plan"] is None or snapshot["plan"] != current_plan:
                return
            raise AdmissionDenied("AGENT_PLAN_STATE_UNCHANGED")
        if snapshot["plan"] != current_plan:
            raise AdmissionDenied("AGENT_PLAN_SUPERSEDED")
        rows = tx.execute("SELECT source,candidate_ref FROM role_candidates "
            "WHERE run_id=? AND kind='step_candidate' ORDER BY model_step_id", (basis.run_id,)).fetchall()
        expected_refs = set()
        for row in rows:
            try:
                source = cast(DecisionSource, decode_agent_document(row["source"].encode(), expected_type=DecisionSource))
            except (ValueError, TypeError, KeyError) as error:
                raise StorageError("MODEL_RETRY_SOURCE_CORRUPT") from error
            candidate_basis = source.basis
            if (candidate_basis.plan != plan.pointer
                    or candidate_basis.execution_epoch != plan.basis.execution_epoch
                    or candidate_basis.applied_input_seq != plan.basis.applied_input_seq
                    or candidate_basis.context_revision != plan.basis.context_revision
                    or candidate_basis.sources.assembly_id == basis.sources.assembly_id):
                continue
            self.sources.ledger_source_check(tx, candidate_basis, now)
            expected_refs.add(row["candidate_ref"])
        try:
            current_evidence = self.sources._evidence(tx, basis.run_id, plan, now,
                excluding_assembly=basis.sources.assembly_id)
        except AdmissionDenied:
            raise
        except (ValueError, TypeError, KeyError) as error:
            raise StorageError("MODEL_RETRY_SOURCE_CORRUPT") from error
        actual = {item["evidence_id"]: item for item in current_evidence}
        if set(actual) != expected_refs or any(
                item["evidence_id"] not in actual or actual[item["evidence_id"]] != item
                for item in snapshot["evidence"]):
            raise AdmissionDenied("AGENT_EVIDENCE_UNAVAILABLE")
        if snapshot["evidence"] == current_evidence:
            raise AdmissionDenied("AGENT_EVIDENCE_STATE_UNCHANGED")

    def _decision(self, tx: SqliteUnitOfWork, identity: GraphIdentity, step: sqlite3.Row,
                  attempt: sqlite3.Row) -> tuple[Disposition, str | None]:
        self.gateway._require_open(identity)
        run = self.gateway._current(tx, identity, step, starting=True, current_context=False)
        latest = tx.execute("SELECT id FROM model_attempts WHERE model_step_id=? ORDER BY attempt_no DESC LIMIT 1",
                            (step["id"],)).fetchone()
        if (step["status"] != "retry_wait" or step["current_attempt_id"] is not None
                or step["accepted_attempt_id"] is not None or latest is None or latest[0] != attempt["id"]
                or tx.execute("SELECT 1 FROM model_attempts WHERE run_id=? AND local_retirement_ref IS NULL",
                              (identity.run_id,)).fetchone()):
            raise AdmissionDenied("MODEL_RETRY_NOT_AUTHORIZED")
        limits = self.gateway._attempt_limits(tx, identity, step)
        account = tx.execute("SELECT * FROM budget_accounts WHERE run_id=?", (identity.run_id,)).fetchone()
        if account is None:
            raise StorageError("MODEL_RETRY_BUDGET_MISSING")
        request = loads(step["request"])
        tokens = step["input_bound"] + request["max_output_tokens"]
        seconds = request["timeout_seconds"]
        budget = limits.budget
        if budget is not None and (account["model_attempts"] >= budget.max_model_attempts
                or attempt["attempt_no"] >= min(100, budget.max_attempts_per_step)
                or tokens + account["consumed_tokens"] + account["reserved_tokens"] > budget.max_total_tokens
                or seconds + account["active_seconds"] + account["reserved_seconds"] > budget.max_active_seconds):
            raise AdmissionDenied("MODEL_BUDGET_EXHAUSTED")
        if (attempt["attempt_no"] >= _MAX or account["model_attempts"] >= _MAX
                or tokens + account["consumed_tokens"] + account["reserved_tokens"] > _MAX
                or seconds + account["active_seconds"] + account["reserved_seconds"] > _MAX):
            raise AdmissionDenied("MODEL_ACCOUNTING_CAPACITY_EXCEEDED")
        basis = self.gateway._basis(step)
        source_basis = basis
        if step["role"] == "compactor":
            record, _ = require_compaction_preparation(tx, self.scheduler, identity, step)
            source_basis = record.original_basis
        elif tx.execute("SELECT 1 FROM compaction_successors WHERE id=? AND run_id=?",
                        (step["request_id"], identity.run_id)).fetchone() is not None:
            adopted = require_adopted_successor(tx, self.scheduler, identity, step)
            successor = require_successor_record(tx, identity, adopted.proof.link.successor.request)
            source_basis = successor.original.original_basis
        if (run["received_input_seq"], run["applied_input_seq"], run["context_revision"]) != (
                basis.applied_input_seq, basis.applied_input_seq, basis.context_revision):
            return "superseded", "MODEL_CONTEXT_SUPERSEDED"
        try:
            self.sources.source_check(tx, basis, self.gateway.clock())
        except AdmissionDenied as error:
            if error.code == "CONTEXT_SOURCE_INVALIDATED":
                # Absence is not positive invalidation evidence.
                heads = [self.sources._head(tx, identity.run_id, item.source_id) for item in source_basis.sources.sources]
                if not heads or any(row is None for row in heads) or not any(
                        row is not None and row["status"] in {"stale", "superseded", "deleted"}
                        and row["validity_version"] > item.validity_version
                        for row, item in zip(heads, source_basis.sources.sources)):
                    raise
            elif error.code in {"AGENT_PLAN_SUPERSEDED", "AGENT_EVIDENCE_SUPERSEDED"}:
                self._positive_source_supersession(tx, source_basis, error.code, self.gateway.clock())
            elif error.code not in _SOURCE_CHANGES:
                raise
            return "superseded", error.code
        return ("ready" if self.gateway.clock() >= datetime.fromisoformat(
            attempt["retry_at"].replace("Z", "+00:00")) else "wait"), None

    def should_advance(self, position: GraphPosition, prepared: PreparedModelStep, outcome: ModelOutcome) -> bool:
        """Read-only polling; the original graph gate commits the actual decision."""
        try:
            with self.database.transaction() as tx:
                self._position(tx, position.identity, active=False, expected=position)
                step, attempt, facts = self._facts(tx, position.identity, prepared, outcome)
                prior = self._prior(tx, self._request(position, prepared, outcome), facts)
                if prior is not None:
                    return True
                previous = self._history(tx, self._request(position, prepared, outcome), facts)
                disposition, _ = self._decision(tx, position.identity, step, attempt)
                return disposition != "wait" or not previous
        except IdempotencyConflict:
            raise
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            self._fault()
            raise

    async def resolve_model_retry(self, identity: GraphIdentity, prepared: PreparedModelStep,
                                  outcome: ModelOutcome) -> ModelRetryResolution:
        with self.scheduler.health.lifecycle.operation():
            try:
                with self.database.transaction() as tx:
                    row = self.gateway._read_step(tx, prepared)
                    fallback = (require_fallback_preparation(tx, self.scheduler, identity, row)
                        if fallback_for_step(tx, identity, row) is not None else None)
                    successor = (require_adopted_successor(tx, self.scheduler, identity, row).proof.link
                        if tx.execute("SELECT 1 FROM compaction_successors WHERE id=? AND run_id=?",
                                      (row["request_id"], identity.run_id)).fetchone() is not None else None)
                if fallback is not None:
                    if self._fallback_checkpoint is None:
                        raise AdmissionDenied("MODEL_RETRY_VERIFIER_REQUIRED")
                    origin = await self._fallback_checkpoint(identity, fallback, outcome)
                elif successor is not None:
                    if self._successor_checkpoint is None:
                        raise AdmissionDenied("MODEL_RETRY_VERIFIER_REQUIRED")
                    origin = await self._successor_checkpoint(identity, successor, outcome)
                elif prepared.role == "compactor":
                    if self._compaction_checkpoint is None:
                        raise AdmissionDenied("MODEL_RETRY_VERIFIER_REQUIRED")
                    with self.database.transaction() as tx:
                        row = self.gateway._read_step(tx, prepared)
                        record, _ = require_compaction_preparation(tx, self.scheduler, identity, row)
                    origin = await self._compaction_checkpoint(identity, record.request, prepared, outcome)
                else:
                    if self._checkpoint is None:
                        raise AdmissionDenied("MODEL_RETRY_VERIFIER_REQUIRED")
                    origin = await self._checkpoint(identity, prepared, outcome)
                with self.database.transaction() as tx:
                    position = self._position(tx, identity, active=True, expected=origin)
                    step, attempt, facts = self._facts(tx, identity, prepared, outcome)
                    if fallback is not None and require_fallback_preparation(
                            tx, self.scheduler, identity, step) != fallback:
                        raise StorageError("COMPACTION_FALLBACK_PREPARATION_CORRUPT")
                    request = self._request(position, prepared, outcome)
                    prior = self._prior(tx, request, facts)
                    if prior is not None:
                        return prior
                    self._history(tx, request, facts)
                    disposition, reason = self._decision(tx, identity, step, attempt)
                    key = request_digest(request)
                    resolution = ModelRetryResolution(identity, prepared, outcome, disposition, "retry_decision_" + key)
                    tx.store_receipt("model_retry:" + attempt["id"], key, request, 200,
                        {"format": _FORMAT, "request": request, "facts": facts,
                         "resolution": asdict(resolution), "reason": reason}, _stamp(self.gateway.clock()))
                    if disposition == "superseded":
                        tx.execute("UPDATE model_steps SET status='superseded',version=version+1 WHERE id=?", (step["id"],))
                    tx.commit()
                    return resolution
            except IdempotencyConflict:
                raise
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                self._fault()
                raise
