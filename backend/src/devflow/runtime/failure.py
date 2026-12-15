"""Same-owner failure settlement from verified capacity, deadline or active time."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

import asyncio
from dataclasses import asdict
from datetime import datetime
import hashlib
import math
import sqlite3
from typing import Any, cast

from contracts.validation import loads
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.agent.logical_model import preparation
from devflow.infrastructure.sqlite.repositories.messages import MessageRepository
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.application.common.artifacts import ArtifactRef
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.agent.state.ports import DrainEvidence, GraphIdentity, GraphPosition
from devflow.agent.state.logical_model import ModelLoopLimit
from devflow.application.common.errors import StorageError
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.infrastructure.sqlite.repositories.events import append_run_event
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.termination import commit_terminal, execution_basis
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.runtime.validation_records import _encoded
from devflow.runtime.workspace_validation import ValidationCompletionObservation, WorkspaceValidationPolicies
from devflow.tools.validation import canonical_bytes


_LOOP_LIMIT = "MODEL_LOOP_LIMIT_REACHED"
_VALIDATION_FAILED = "REQUIRED_VALIDATION_FAILED"
_CAUSES = frozenset({
    "CONTEXT_LIMIT_EXCEEDED", "RUN_DEADLINE_EXCEEDED", "RUN_ACTIVE_TIME_EXCEEDED", _LOOP_LIMIT,
    _VALIDATION_FAILED,
})


class RunFailureService:
    """Internal same-owner capability; arbitrary error codes are not accepted."""

    def __init__(self, scheduler: RunScheduler, store: LocalArtifactStore, *,
                 coordinator: GraphCoordinator, models: ModelGateway, tools: ReadOnlyToolGateway,
                 projection_policy: ApprovalRedactionPolicy,
                 validation: WorkspaceValidationPolicies | None = None) -> None:
        if (coordinator._scheduler is not scheduler or models.scheduler is not scheduler
                or tools._scheduler is not scheduler or tools._store is not store
                or not isinstance(projection_policy, ApprovalRedactionPolicy)):
            raise ValueError("Failure settlement requires the actual shared execution owners")
        self.scheduler, self.store, self.database = scheduler, store, scheduler.database
        self.coordinator, self.models, self.tools = coordinator, models, tools
        self.validation = validation or WorkspaceValidationPolicies(scheduler, store)
        if self.validation.scheduler is not scheduler or self.validation.store is not store:
            raise ValueError("Failure settlement requires the original validation services")
        self.messages, self.policy = MessageRepository(self.database), projection_policy
        self._settlements: dict[GraphIdentity, asyncio.Task[dict[str, Any]]] = {}

    def settlement_tasks(self) -> tuple[asyncio.Task[dict[str, Any]], ...]:
        """Snapshot owned tasks for shutdown without exposing the mutable registry."""
        return tuple(self._settlements.values())

    def signal_stop(self, identity: GraphIdentity) -> None:
        self.coordinator.signal_stop(identity)
        self.models.signal_stop(identity)
        self.tools.signal_stop(identity)

    def _run(self, tx: sqlite3.Connection | SqliteUnitOfWork, identity: GraphIdentity) -> sqlite3.Row:
        self.scheduler.lease.require_held()
        row = tx.execute("SELECT r.*,c.graph_version,c.state_schema_version,c.deadline_at FROM runs r "
            "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (identity.run_id,)).fetchone()
        if row is None or (row["graph_thread_id"], row["execution_epoch"], row["worker_id"],
                            row["graph_version"], row["state_schema_version"]) != (
                identity.graph_thread_id, identity.execution_epoch, self.scheduler.worker_id,
                identity.graph_version, identity.state_schema_version):
            raise AdmissionDenied("EXECUTION_IDENTITY_CONFLICT")
        return cast(sqlite3.Row, row)

    def request_failure(self, identity: GraphIdentity) -> dict[str, Any]:
        with self.scheduler.health.lifecycle.operation():
            return self._request_failure(identity)

    async def settle_validation_failure(self, identity: GraphIdentity, segment_id: str, candidate_id: str,
                                        observation: ValidationCompletionObservation, *,
                                        timeout: float = 5.0) -> dict[str, Any]:
        """Retire a verified completion whose required tests have a verified failed result."""
        with self.scheduler.health.lifecycle.operation():
            await self._request_validation_failure(identity, segment_id, candidate_id, observation)
            return await self._begin_settlement(identity, timeout=timeout)

    async def _request_validation_failure(self, identity: GraphIdentity, segment_id: str, candidate_id: str,
                                          observation: ValidationCompletionObservation) -> None:
        if (type(observation) is not ValidationCompletionObservation or observation.identity != identity
                or observation.status != "failed" or observation.frozen is None
                or not observation.frozen.scopes or observation.assessment is None
                or observation.assessment.current_status != "failed"):
            raise AdmissionDenied("VALIDATION_FAILURE_EVIDENCE_REQUIRED")
        if (type(segment_id) is not str or type(candidate_id) is not str
                or not segment_id or not candidate_id):
            raise AdmissionDenied("VALIDATION_FAILURE_BINDING_INVALID")
        with self.database.snapshot() as connection:
            run = self._run(connection, identity)
            segment = connection.execute("SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                (identity.run_id,)).fetchone()
            candidate = connection.execute("SELECT report_ref FROM agent_completion_candidates WHERE id=? AND run_id=?",
                (candidate_id, identity.run_id)).fetchone()
        if (run["status"] not in {"running", "recovering", "recovery_required"}
                or run["cancel_requested_at"] is not None
                or segment is None or segment["id"] != segment_id or segment["status"] != "settled"
                or candidate is None):
            raise AdmissionDenied("VALIDATION_FAILURE_BINDING_INVALID")
        position = decode_graph_document(segment["position"].encode(), expected_type=GraphPosition)
        if position.identity != identity or position.kind != "completion_candidate":
            raise AdmissionDenied("VALIDATION_FAILURE_BINDING_INVALID")
        await self.coordinator.verify_completion_candidate(position, candidate_id)
        document = {
            "profile": "devflow.required-tests-failure.v1", "identity": asdict(identity),
            "segment_id": segment_id, "candidate_id": candidate_id, "report_ref": candidate["report_ref"],
            "validation_status": observation.status,
            "validation": {"identity": asdict(observation.identity),
                "frozen": asdict(observation.frozen), "assessment": asdict(observation.assessment),
                "source_stamp_sha256": hashlib.sha256(observation.source_stamp).hexdigest()},
        }
        publication = self.store.publish_raw(identity.run_id, _encoded(document))
        reference = asdict(publication.reference)
        origin = {"error_code": _VALIDATION_FAILED, "segment_id": segment_id, "candidate_id": candidate_id,
                  "validation_ref": reference}
        request = {"identity": asdict(identity), "origin": origin}
        with self.database.transaction() as tx:
            run = self._run(tx, identity)
            receipt = tx.execute("SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                ("failure:" + identity.run_id, identity.run_id)).fetchone()
            if receipt is not None:
                prior = self._intent(tx, identity)
                if prior["origin"]["error_code"] != _VALIDATION_FAILED or prior["origin"]["candidate_id"] != candidate_id:
                    raise AdmissionDenied("FAILURE_INTENT_CONFLICT")
                return
            if (run["status"] not in {"running", "recovering", "recovery_required"}
                    or run["cancel_requested_at"] is not None or run["stop_reason"] is not None):
                raise AdmissionDenied("FAILURE_INTENT_CONFLICT")
            current_segment = tx.execute("SELECT id,status,position FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                (identity.run_id,)).fetchone()
            current_candidate = tx.execute("SELECT report_ref FROM agent_completion_candidates WHERE id=? AND run_id=?",
                (candidate_id, identity.run_id)).fetchone()
            if (current_segment is None or current_segment["id"] != segment_id or current_segment["status"] != "settled"
                    or current_segment["position"] != segment["position"] or current_candidate is None
                    or current_candidate["report_ref"] != candidate["report_ref"]):
                raise AdmissionDenied("VALIDATION_FAILURE_BASIS_CHANGED")
            self.validation.recheck_completion(tx, observation, require_passed=False)
            SqliteArtifactRegistry(self.database).register(tx, publication, kind="run_validation_failure",
                created_at=utc_timestamp(self.scheduler.clock()))
            now = utc_timestamp(self.scheduler.clock())
            tx.execute("UPDATE runs SET stop_reason=?,status='recovering',recovery_reason=?,version=version+1 WHERE id=?",
                (_VALIDATION_FAILED, _VALIDATION_FAILED, identity.run_id))
            append_run_event(tx, identity.run_id, "run.status_changed",
                {"from": run["status"], "to": "recovering"}, now)
            response = {"identity": asdict(identity), "origin": origin, "run_version": run["version"] + 1}
            tx.store_receipt("failure:" + identity.run_id, identity.run_id, request, 202, response, now)
            tx.commit()
        self.signal_stop(identity)

    def _request_failure(self, identity: GraphIdentity) -> dict[str, Any]:
        try:
            with self.database.transaction() as tx:
                run = self._run(tx, identity)
                origin = self.coordinator.failure_origin(tx, identity)
                request = {"identity": asdict(identity), "origin": origin}
                prior = tx.find_receipt("failure:" + identity.run_id, identity.run_id, request)
                if prior is not None:
                    response = cast(dict[str, Any], prior.response_body)
                else:
                    if (run["status"] in {"succeeded", "failed", "cancelled", "cancelling"}
                            or run["cancel_requested_at"] is not None or run["stop_reason"] not in {None, origin["error_code"]}):
                        raise AdmissionDenied("FAILURE_INTENT_CONFLICT")
                    now = utc_timestamp(self.scheduler.clock())
                    tx.execute("UPDATE runs SET stop_reason=?,version=version+1 WHERE id=?", (origin["error_code"], identity.run_id))
                    response = {"identity": asdict(identity), "origin": origin, "run_version": run["version"] + 1}
                    tx.store_receipt("failure:" + identity.run_id, identity.run_id, request, 202, response, now)
                    tx.commit()
        except (StorageError, sqlite3.DatabaseError):
            self.scheduler.health.storage_fault("FAILURE_STORAGE_UNAVAILABLE")
            self.signal_stop(identity)
            raise
        self.signal_stop(identity)
        return response

    @staticmethod
    def _deadline_origin(run: sqlite3.Row, origin: Any) -> dict[str, str]:
        if (run["deadline_at"] is None
                or not isinstance(origin, dict) or set(origin) != {"error_code", "deadline_at", "observed_at"}
                or origin.get("error_code") != "RUN_DEADLINE_EXCEEDED"
                or origin.get("deadline_at") != run["deadline_at"] or not isinstance(origin.get("observed_at"), str)):
            raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED")
        try:
            deadline = datetime.fromisoformat(run["deadline_at"].replace("Z", "+00:00"))
            observed = datetime.fromisoformat(origin["observed_at"].replace("Z", "+00:00"))
            if utc_timestamp(observed) != origin["observed_at"] or observed < deadline:
                raise ValueError("Deadline was not due at the original observation")
        except (TypeError, ValueError) as error:
            raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED") from error
        return cast(dict[str, str], origin)

    def request_deadline_failure(self, identity: GraphIdentity) -> dict[str, Any]:
        """Record the first server observation of the immutable Run deadline."""
        with self.scheduler.health.lifecycle.operation():
            return self._request_deadline_failure(identity)

    def _request_deadline_failure(self, identity: GraphIdentity) -> dict[str, Any]:
        try:
            with self.database.transaction() as tx:
                run = self._run(tx, identity)
                limits = read_run_limits(tx, identity.run_id)
                if limits.deadline is None:
                    raise AdmissionDenied("RUN_DEADLINE_NOT_CONFIGURED")
                receipt = tx.execute("SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                    ("failure:" + identity.run_id, identity.run_id)).fetchone()
                if receipt is not None:
                    document = cast(dict[str, Any], loads(receipt[0]))
                    origin = self._deadline_origin(run, document.get("origin"))
                    request = {"identity": asdict(identity), "origin": origin}
                    prior = tx.find_receipt("failure:" + identity.run_id, identity.run_id, request)
                    if prior is None or document.get("identity") != asdict(identity):
                        raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED")
                    response = cast(dict[str, Any], prior.response_body)
                else:
                    if (run["status"] not in {"running", "waiting_approval", "waiting_input", "recovering", "recovery_required"}
                            or run["cancel_requested_at"] is not None
                            or run["stop_reason"] not in {None, "RUN_DEADLINE_EXCEEDED"}):
                        raise AdmissionDenied("FAILURE_INTENT_CONFLICT")
                    observed = self.scheduler.clock()
                    now = utc_timestamp(observed)
                    if not limits.deadline_exceeded(observed):
                        raise AdmissionDenied("RUN_DEADLINE_NOT_DUE")
                    origin = {"error_code": "RUN_DEADLINE_EXCEEDED", "deadline_at": run["deadline_at"], "observed_at": now}
                    request = {"identity": asdict(identity), "origin": origin}
                    tx.execute("UPDATE runs SET stop_reason='RUN_DEADLINE_EXCEEDED',version=version+1 WHERE id=?",
                        (identity.run_id,))
                    if run["status"] not in {"recovering", "recovery_required"}:
                        tx.execute("UPDATE runs SET status='recovering',recovery_reason='RUN_DEADLINE_EXCEEDED' WHERE id=?",
                            (identity.run_id,))
                        append_run_event(tx, identity.run_id, "run.status_changed", {"from": run["status"], "to": "recovering"}, now)
                    response = {"identity": asdict(identity), "origin": origin, "run_version": run["version"] + 1}
                    tx.store_receipt("failure:" + identity.run_id, identity.run_id, request, 202, response, now)
                    tx.commit()
        except (StorageError, sqlite3.DatabaseError):
            self.scheduler.health.storage_fault("FAILURE_STORAGE_UNAVAILABLE")
            self.signal_stop(identity)
            raise
        self.signal_stop(identity)
        return response

    def _intent(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any]:
        run = self._run(tx, identity)
        row = tx.execute("SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                         ("failure:" + identity.run_id, identity.run_id)).fetchone()
        if (row is None or run["stop_reason"] not in _CAUSES
                or run["cancel_requested_at"] is not None):
            raise AdmissionDenied("FAILURE_INTENT_REQUIRED")
        try:
            document = loads(row[0])
            if (type(document) is not dict or set(document) != {"identity", "origin", "run_version"}
                    or document["identity"] != asdict(identity)
                    or type(document["run_version"]) is not int or document["run_version"] < 1):
                raise ValueError("Invalid original failure receipt")
            prior = tx.find_receipt("failure:" + identity.run_id, identity.run_id,
                                    {"identity": asdict(identity), "origin": document["origin"]})
            if prior is None or prior.response_status != 202:
                raise ValueError("Invalid original failure receipt status")
        except (ValueError, TypeError, KeyError, StorageError) as error:
            raise StorageError("FAILURE_RECEIPT_CORRUPT") from error
        if run["stop_reason"] == "RUN_DEADLINE_EXCEEDED":
            self._deadline_origin(run, document.get("origin"))
        elif run["stop_reason"] == "RUN_ACTIVE_TIME_EXCEEDED":
            self._active_origin(tx, identity, document.get("origin"))
        elif run["stop_reason"] == _LOOP_LIMIT:
            self._loop_origin(tx, identity, document.get("origin"))
        elif run["stop_reason"] == _VALIDATION_FAILED:
            self._validation_origin(tx, identity, document.get("origin"))
        elif document.get("origin") != self.coordinator.failure_origin(tx, identity):
            raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED")
        return cast(dict[str, Any], document)

    def _validation_origin(self, tx: SqliteUnitOfWork, identity: GraphIdentity, origin: Any) -> None:
        if (type(origin) is not dict or set(origin) != {
                "error_code", "segment_id", "candidate_id", "validation_ref"}
                or origin["error_code"] != _VALIDATION_FAILED):
            raise AdmissionDenied("VALIDATION_FAILURE_CAUSE_UNVERIFIED")
        reference = origin["validation_ref"]
        if type(reference) is not dict:
            raise AdmissionDenied("VALIDATION_FAILURE_CAUSE_UNVERIFIED")
        try:
            artifact_ref = ArtifactRef(**reference)
            record = SqliteArtifactRegistry(self.database).get_artifact(artifact_ref.artifact_id)
            registered_kind = tx.execute("SELECT kind FROM artifacts WHERE id=? AND run_id=?",
                (artifact_ref.artifact_id, identity.run_id)).fetchone()
            if (record is None or record.run_id != identity.run_id or record.reference != artifact_ref
                    or artifact_ref.classification != "restricted_raw" or registered_kind is None
                    or registered_kind["kind"] != "run_validation_failure"):
                raise ValueError
            document = loads(self.store.read_internal(artifact_ref, run_id=identity.run_id))
            if (type(document) is not dict or document.get("profile") != "devflow.required-tests-failure.v1"
                    or document.get("identity") != asdict(identity)
                    or document.get("segment_id") != origin["segment_id"]
                    or document.get("candidate_id") != origin["candidate_id"]
                    or document.get("validation_status") != "failed"
                    or document.get("validation", {}).get("assessment", {}).get("current_status") != "failed"):
                raise ValueError
            candidate = tx.execute("SELECT report_ref FROM agent_completion_candidates WHERE id=? AND run_id=?",
                (origin["candidate_id"], identity.run_id)).fetchone()
            segment = tx.execute("SELECT id,status,position FROM graph_segments WHERE id=? AND run_id=?",
                (origin["segment_id"], identity.run_id)).fetchone()
            if (candidate is None or candidate["report_ref"] != document.get("report_ref")
                    or segment is None or segment["status"] != "settled"
                    or decode_graph_document(segment["position"].encode(), expected_type=GraphPosition).kind != "completion_candidate"):
                raise ValueError
        except (ArtifactError, StorageError, ValueError, TypeError, KeyError, AttributeError):
            raise AdmissionDenied("VALIDATION_FAILURE_CAUSE_UNVERIFIED") from None

    def _loop_origin(self, tx: SqliteUnitOfWork, identity: GraphIdentity, origin: Any) -> dict[str, Any]:
        try:
            if (type(origin) is not dict or set(origin) != {"error_code", "segment_id", "position", "limit"}
                    or origin["error_code"] != _LOOP_LIMIT):
                raise ValueError("Invalid original loop limit")
            position = decode_graph_document(canonical_bytes(origin["position"]), expected_type=GraphPosition)
            limit = preparation(origin["limit"])
            gates = {"loop_limit_gate"}
            version = (identity.graph_version, identity.state_schema_version)
            if version in {(ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION),
                           (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)}:
                gates.update({"compaction_limit", "successor_limit"})
            if version == (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION):
                gates.add("fallback_limit")
            if (position.identity != identity or position.kind != "boundary" or position.waits
                    or len(position.next_nodes) != 1 or position.next_nodes[0] not in gates or len(position.tasks) != 1
                    or position.tasks[0].node != position.next_nodes[0] or position.tasks[0].checkpoint_namespace != ""
                    or not isinstance(limit, ModelLoopLimit) or limit.identity != identity
                    or canonical_bytes(asdict(limit)) != canonical_bytes(origin["limit"])):
                raise ValueError("Invalid original loop limit binding")
            segment = tx.execute("SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                                 (identity.run_id,)).fetchone()
            if (segment is None or segment["id"] != origin["segment_id"] or segment["status"] != "settled"
                    or segment["execution_epoch"] != identity.execution_epoch or segment["worker_id"] != self.scheduler.worker_id
                    or segment["position"] != encode_graph_document(position).decode()):
                raise AdmissionDenied("MODEL_LOOP_LIMIT_POSITION_CHANGED")
            drain = decode_graph_document(segment["drain"].encode(), expected_type=DrainEvidence)
            if (drain.identity != identity or drain.checkpoint_id != position.checkpoint_id
                    or not drain.driver_stopped or not drain.writers_stopped or drain.pending_writes or drain.write_failures):
                raise ValueError("Invalid original loop limit drain")
            original = self.models.logical_steps.prior(tx, identity, limit.request)
            if original != limit:
                raise StorageError("LOGICAL_MODEL_RECEIPT_CORRUPT")
            return cast(dict[str, Any], origin)
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            raise StorageError("MODEL_LOOP_LIMIT_ORIGIN_CORRUPT") from error

    async def request_loop_failure(self, expected: GraphPosition) -> dict[str, Any]:
        """Original checkpoint proof plus original logical receipt, never count alone."""
        identity = expected.identity
        with self.scheduler.health.lifecycle.operation():
            try:
                with self.database.transaction() as tx:
                    run = self._run(tx, identity)
                    response = self._loop_replay(tx, expected, run)
                    if response is None:
                        self.scheduler.require_ready()
                        self.scheduler._admit(tx, identity)
                if response is None:
                    proof = await self.coordinator.inspect_model_loop_limit(expected)
                    with self.database.transaction() as tx:
                        run = self._run(tx, identity)
                        response = self._loop_replay(tx, expected, run)
                        if response is None:
                            self.scheduler.require_ready()
                            self.scheduler._admit(tx, identity)
                            if (run["status"] != "running" or run["cancel_requested_at"] is not None
                                    or run["stop_reason"] is not None):
                                raise AdmissionDenied("FAILURE_INTENT_CONFLICT")
                            segment = tx.execute("SELECT id FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                                                 (identity.run_id,)).fetchone()
                            origin = {"error_code": _LOOP_LIMIT, "segment_id": None if segment is None else segment[0],
                                      "position": loads(encode_graph_document(expected)), "limit": asdict(proof.limit)}
                            self._loop_origin(tx, identity, origin)
                            now = utc_timestamp(self.scheduler.clock())
                            tx.execute("UPDATE runs SET stop_reason=?,status='recovering',recovery_reason=?,version=version+1 WHERE id=?",
                                       (_LOOP_LIMIT, _LOOP_LIMIT, identity.run_id))
                            append_run_event(tx, identity.run_id, "run.status_changed", {"from": run["status"], "to": "recovering"}, now)
                            response = {"identity": asdict(identity), "origin": origin, "run_version": run["version"] + 1}
                            tx.store_receipt("failure:" + identity.run_id, identity.run_id,
                                             {"identity": asdict(identity), "origin": origin}, 202, response, now)
                            tx.commit()
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                self.scheduler.health.storage_fault("FAILURE_STORAGE_UNAVAILABLE")
                self.signal_stop(identity)
                raise
            self.signal_stop(identity)
            return response

    def _loop_replay(self, tx: SqliteUnitOfWork, expected: GraphPosition,
                     run: sqlite3.Row) -> dict[str, Any] | None:
        if run["stop_reason"] != _LOOP_LIMIT:
            return None
        response = self._intent(tx, expected.identity)
        if canonical_bytes(response["origin"]["position"]) != encode_graph_document(expected):
            raise AdmissionDenied("MODEL_LOOP_LIMIT_POSITION_CHANGED")
        return response

    def _active_origin(self, tx: SqliteUnitOfWork, identity: GraphIdentity, origin: Any) -> dict[str, Any]:
        fields = {"error_code", "mode", "ledger_version", "interval_id", "owner_token", "high_water_ns",
                  "total_ns", "limit_ns", "observed_at"}
        if (type(origin) is not dict or set(origin) != fields or origin["error_code"] != "RUN_ACTIVE_TIME_EXCEEDED"
                or origin["mode"] != "monotonic.v1"
                or any(type(origin[key]) is not int or origin[key] < 0 for key in (
                    "ledger_version", "high_water_ns", "total_ns", "limit_ns"))
                or origin["limit_ns"] == 0 or origin["total_ns"] < origin["limit_ns"]):
            raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED")
        state = tx.execute("SELECT * FROM active_time_runs WHERE run_id=?", (identity.run_id,)).fetchone()
        interval = tx.execute("SELECT * FROM active_time_intervals WHERE run_id=? ORDER BY ordinal DESC LIMIT 1",
                              (identity.run_id,)).fetchone()
        if (state is None or interval is None or state["mode"] != origin["mode"]
                or state["limit_ns"] != origin["limit_ns"] or state["version"] < origin["ledger_version"]
                or interval["id"] != origin["interval_id"] or interval["owner_token"] != origin["owner_token"]
                or (interval["graph_thread_id"], interval["execution_epoch"], interval["worker_id"],
                    interval["graph_version"], interval["state_schema_version"]) != (
                    identity.graph_thread_id, identity.execution_epoch, self.scheduler.worker_id,
                    identity.graph_version, identity.state_schema_version)
                or not interval["origin_ns"] <= origin["high_water_ns"] <= interval["high_water_ns"]
                or state["total_ns"] - interval["high_water_ns"] + origin["high_water_ns"] != origin["total_ns"]):
            raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED")
        try:
            observed = datetime.fromisoformat(origin["observed_at"].replace("Z", "+00:00"))
            if utc_timestamp(observed) != origin["observed_at"]:
                raise ValueError("Noncanonical observation time")
        except (AttributeError, TypeError, ValueError) as error:
            raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED") from error
        return cast(dict[str, Any], origin)

    def request_active_failure(self, identity: GraphIdentity) -> dict[str, Any]:
        with self.scheduler.health.lifecycle.operation():
            return self._request_active_failure(identity)

    def _request_active_failure(self, identity: GraphIdentity) -> dict[str, Any]:
        """Persist an exhausted original monotonic measurement, never caller time."""
        try:
            with self.database.transaction() as tx:
                run = self._run(tx, identity)
                if read_run_limits(tx, identity.run_id).budget is None:
                    raise AdmissionDenied("RUN_ACTIVE_TIME_NOT_CONFIGURED")
                receipt = tx.execute("SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                    ("failure:" + identity.run_id, identity.run_id)).fetchone()
                if receipt is not None:
                    document = cast(dict[str, Any], loads(receipt[0]))
                    origin = self._active_origin(tx, identity, document.get("origin"))
                    prior = tx.find_receipt("failure:" + identity.run_id, identity.run_id,
                        {"identity": asdict(identity), "origin": origin})
                    if prior is None or document.get("identity") != asdict(identity):
                        raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED")
                    response = cast(dict[str, Any], prior.response_body)
                else:
                    if (run["status"] not in {"running", "waiting_approval", "waiting_input", "recovering", "recovery_required"}
                            or run["cancel_requested_at"] is not None
                            or run["stop_reason"] not in {None, "RUN_ACTIVE_TIME_EXCEEDED"}):
                        raise AdmissionDenied("FAILURE_INTENT_CONFLICT")
                    activity = self.scheduler.activity_for(tx, identity)
                    if (activity is None or activity.coordinator is not self.coordinator
                            or activity.models is not self.models or activity.tools is not self.tools):
                        raise AdmissionDenied("ACTIVE_TIME_OWNER_REQUIRED")
                    measured = activity.checkpoint_in(tx, identity)
                    interval = measured["interval"]
                    if (interval is None or measured["limit_ns"] is None
                            or measured["total_ns"] < measured["limit_ns"]):
                        raise AdmissionDenied("RUN_ACTIVE_TIME_NOT_DUE")
                    now = utc_timestamp(self.scheduler.clock())
                    origin = {"error_code": "RUN_ACTIVE_TIME_EXCEEDED", "mode": measured["mode"],
                        "ledger_version": measured["version"], "interval_id": interval["id"],
                        "owner_token": interval["owner_token"], "high_water_ns": interval["high_water_ns"],
                        "total_ns": measured["total_ns"], "limit_ns": measured["limit_ns"], "observed_at": now}
                    self._active_origin(tx, identity, origin)
                    tx.execute("UPDATE runs SET stop_reason='RUN_ACTIVE_TIME_EXCEEDED',version=version+1 WHERE id=?",
                        (identity.run_id,))
                    if run["status"] not in {"recovering", "recovery_required"}:
                        tx.execute("UPDATE runs SET status='recovering',recovery_reason='RUN_ACTIVE_TIME_EXCEEDED' WHERE id=?",
                            (identity.run_id,))
                        append_run_event(tx, identity.run_id, "run.status_changed", {"from": run["status"], "to": "recovering"}, now)
                    request = {"identity": asdict(identity), "origin": origin}
                    response = {**request, "run_version": run["version"] + 1}
                    tx.store_receipt("failure:" + identity.run_id, identity.run_id, request, 202, response, now)
                    tx.commit()
        except (StorageError, sqlite3.DatabaseError):
            self.scheduler.health.storage_fault("FAILURE_STORAGE_UNAVAILABLE")
            self.signal_stop(identity)
            raise
        self.signal_stop(identity)
        return response

    def _prior(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any] | None:
        receipt = tx.find_receipt("failed:" + identity.run_id, identity.run_id, {"identity": asdict(identity)})
        if receipt is None:
            return None
        response = cast(dict[str, Any], receipt.response_body)
        run = self._run(tx, identity)
        if run["status"] != "failed" or run["result_message_id"] != response["result_message_id"]:
            raise AdmissionDenied("FAILURE_RECEIPT_MISMATCH")
        return response

    def _barrier(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any]:
        self._intent(tx, identity)
        run = self._run(tx, identity)
        if run["status"] not in {"recovering", "recovery_required"}:
            raise AdmissionDenied("FAILURE_INTENT_REQUIRED")
        return execution_basis(tx, identity, run, coordinator=self.coordinator,
            models=self.models, tools=self.tools, reason="RUN_FAILED", terminal_graph=True)

    async def settle_failure(self, identity: GraphIdentity, *, timeout: float = 5.0) -> dict[str, Any]:
        with self.scheduler.health.lifecycle.operation():
            return await self._begin_settlement(identity, timeout=timeout)

    async def _begin_settlement(self, identity: GraphIdentity, *, timeout: float) -> dict[str, Any]:
        if isinstance(timeout, bool) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Failure drain timeout must be in (0, 60]")
        try:
            with self.database.transaction() as tx:
                prior = self._prior(tx, identity)
                if prior is not None:
                    return prior
                self._intent(tx, identity)
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            self.scheduler.health.storage_fault("FAILURE_STORAGE_UNAVAILABLE")
            self.signal_stop(identity)
            raise
        task = self._settlements.get(identity)
        if task is None or task.done():
            task = self.scheduler.health.lifecycle.spawn(lambda: self._settle(identity, timeout))
            self._settlements[identity] = task

            def done(completed: asyncio.Task[dict[str, Any]]) -> None:
                if self._settlements.get(identity) is completed:
                    self._settlements.pop(identity, None)
                if not completed.cancelled():
                    completed.exception()
            task.add_done_callback(done)
        return await asyncio.shield(task)

    async def _settle(self, identity: GraphIdentity, timeout: float) -> dict[str, Any]:
        self.signal_stop(identity)
        deadline = asyncio.get_running_loop().time() + timeout
        def remaining() -> float:
            return max(0.0, deadline - asyncio.get_running_loop().time())
        try:
            drained = await asyncio.gather(self.models.drain_run(identity, remaining()),
                self.tools.drain_run(identity, remaining()), self.coordinator.drain_for_termination(identity, remaining()),
                return_exceptions=True)
            for result in drained:
                if isinstance(result, BaseException):
                    raise result
            if not drained[0] or not drained[2]:
                raise AdmissionDenied("FAILURE_DRAIN_UNVERIFIED")
            self.coordinator.confirm_for_termination(identity)
            with self.database.snapshot() as connection:
                planned = connection.execute("SELECT c.id FROM tool_calls c LEFT JOIN process_plans p ON p.call_id=c.id "
                    "WHERE c.run_id=? AND c.reservation_id IS NULL AND (c.status='planned' OR "
                    "(p.call_id IS NOT NULL AND c.status IN ('cancelled','denied'))) ORDER BY c.rowid",
                    (identity.run_id,)).fetchall()
            for call in planned:
                if remaining() <= 0:
                    raise AdmissionDenied("FAILURE_DRAIN_UNVERIFIED")
                async with asyncio.timeout(remaining()):
                    await self.tools.cancel_planned(identity, call["id"])
            if not await self.tools.drain_run(identity, remaining()):
                raise AdmissionDenied("FAILURE_DRAIN_UNVERIFIED")
            with self.database.transaction() as tx:
                basis = self._barrier(tx, identity)
                intent = self._intent(tx, identity)
                activity = self.scheduler.activity_for(tx, identity)
                if activity is not None:
                    activity.close_terminal(tx, identity, basis)
                    basis = self._barrier(tx, identity)
                    tx.commit()
            cause = intent["origin"]["error_code"]
            explanation = ("Required project tests failed. The patch was retained and no successful repair is claimed."
                           if cause == _VALIDATION_FAILED
                           else "The fixed Run deadline has elapsed." if cause == "RUN_DEADLINE_EXCEEDED"
                           else "The fixed Run active-time budget is exhausted." if cause == "RUN_ACTIVE_TIME_EXCEEDED"
                           else "The configured number of logical model steps has been reached." if cause == _LOOP_LIMIT
                           else "Mandatory context exceeds the fixed capacity.")
            failed_validation = cause == _VALIDATION_FAILED
            return await commit_terminal(self.scheduler, self.store, coordinator=self.coordinator,
                messages=self.messages, policy=self.policy, identity=identity, basis=basis,
                evidence_document={"kind": "owned_failure.v1", "error_code": cause, "origin": intent["origin"],
                    "basis": basis, "projection_policy": self.policy.version},
                summary=f"Run failed: {cause}. {explanation} Execution has stopped; recorded work and usage are retained.",
                outcome="failed", barrier=lambda tx: self._barrier(tx, identity),
                prior=lambda tx: self._prior(tx, identity), terminal_graph=True,
                validation_status="failed" if failed_validation else "not_run")
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            self.scheduler.health.storage_fault("FAILURE_STORAGE_UNAVAILABLE")
            raise
        except (AdmissionDenied, TimeoutError) as error:
            code = error.code if isinstance(error, AdmissionDenied) else "FAILURE_DRAIN_UNVERIFIED"
            try:
                with self.database.transaction() as tx:
                    run = self._run(tx, identity)
                    if (run["status"] == "recovering" and run["cancel_requested_at"] is None
                            and run["stop_reason"] in _CAUSES
                            and code != "FAILURE_BASIS_CHANGED"):
                        tx.execute("UPDATE runs SET status='recovery_required',recovery_reason=?,version=version+1 WHERE id=?",
                            (code, identity.run_id))
                        append_run_event(tx, identity.run_id, "run.status_changed", {"from": "recovering", "to": "recovery_required"},
                            utc_timestamp(self.scheduler.clock()))
                        tx.commit()
            except (StorageError, sqlite3.DatabaseError):
                self.scheduler.health.storage_fault("FAILURE_STORAGE_UNAVAILABLE")
                raise
            raise AdmissionDenied(code) from error
