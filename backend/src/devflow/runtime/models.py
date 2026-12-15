"""Durable single-attempt model dispatch, adoption and conservative accounting."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import random
import sqlite3
import threading
import time
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from contracts import model_attempt_v1
from contracts.modules_v2 import validate_model_input, validate_model_output, validate_module_request, validate_module_response
from contracts.validation import loads, validate
from devflow.agent.agent_documents import decode_agent_document, encode_agent_document
from devflow.agent.decisions import DecisionBasis, DecisionSource
from devflow.agent.role_output import role_output_schema
from devflow.context.compaction_instruction import compaction_instruction
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork, request_digest
from devflow.infrastructure.models.documents_v2 import validate_model_document
from devflow.infrastructure.models.attempt_documents import validate_attempt_output
from devflow.infrastructure.models.retry_advice import RETRY_CODEC, decode_retry_advice
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ModelOutcome, ModelRoleRequest, PreparedModelStep
from devflow.application.common.artifacts import ArtifactRef, InternalArtifactReader
from devflow.context.ports import Role
from devflow.agent.state.ports import GraphIdentity, GraphPosition
from devflow.agent.state.compaction_request import CompactionRequest
from devflow.agent.state.compaction_link import PreparedCompactionLink
from devflow.agent.state.compaction_fallback import PreparedCompactionFallback
from devflow.application.models.ports import ModelProvider, ProviderCancelled
from devflow.application.models.protocol import ModelProtocol as ModelProtocol
from devflow.application.models.retry import RetryAfter
from devflow.agent.state.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.logical_steps import LogicalModelSteps
from devflow.runtime.compaction_records import require_compaction_record
from devflow.runtime.compaction_fallback_records import load_original_fallback
from devflow.runtime.compaction_fallback_authority import (
    fallback_for_step, require_fallback_preparation, require_fallback_origin,
)
from devflow.runtime.compaction_attempts import require_compaction_preparation, require_compaction_dispatch_position
from devflow.runtime.compaction_successor_authority import require_adopted_successor
from devflow.application.runs.limits import RunLimits
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.runtime.model_telemetry import publish_model_evidence
from devflow.integrations.telemetry.ports import TelemetrySink
from devflow.infrastructure.sqlite.repositories.events import append_run_event
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler

if TYPE_CHECKING:
    from devflow.runtime.compaction_successor_steps import SuccessorStepPreparation
    from devflow.runtime.compaction_fallback_steps import FallbackStepPreparation


_RETRYABLE = frozenset({"MODEL_RATE_LIMITED", "MODEL_SERVICE_ERROR", "MODEL_CONNECTION_ERROR",
                        "MODEL_TIMEOUT", "MODEL_RESPONSE_INCOMPLETE", "MODEL_STREAM_INTERRUPTED",
                        "MODEL_STREAM_INCOMPLETE"})
_MAX = 9007199254740991
_ROLE_SCHEMAS = {
    role: role_output_schema(cast(Role, role))
    for role, definition in {"planner": "PlannerOutput", "actor": "ActorOutput",
                             "evaluator": "EvaluatorOutput", "reporter": "ReporterOutput"}.items()
}


def compaction_output_schema() -> str:
    return "urn:devflow:compaction-output:candidate:v1:sha256:" + hashlib.sha256(
        compaction_instruction().schema_bytes).hexdigest()


def _encode(value: Any) -> str:
    result = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    if len(result.encode("utf-8")) > 8 * 1024 * 1024:
        raise ValueError("Model document is too large")
    return result


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _new(prefix: str) -> str:
    return prefix + uuid4().hex


def _validate(kind: str, value: dict[str, Any], *, request: dict[str, Any] | None = None) -> None:
    if kind == "ModelStepRequest":
        validate_module_request("model.generate", value)
    elif kind == "ModelAttemptRequest":
        validate_module_request("model.request", value)
    elif kind == "ModelAttemptResult":
        validate_module_response("model.request", value, request=request)
    elif kind == "ModelInputBundle":
        validate_model_input(value)
    else:
        validate_model_output(value, request=request)


class ModelGateway:
    """Trusted runtime capability; providers never receive a UoW or budget writer.

    The factory must create a dedicated provider per attempt. Source checking is a
    database-only capability; checkpoint checking must inspect durable graph state.
    Neither capability is supplied by a renderer or by generated model content.
    """

    def __init__(
        self, database: SqliteDatabase, scheduler: RunScheduler, artifacts: InternalArtifactReader,
        provider_factory: Callable[[dict[str, Any]], ModelProvider], *,
        source_check: Callable[[SqliteUnitOfWork, DecisionBasis, datetime], None],
        checkpoint_check: Callable[[GraphIdentity, PreparedModelStep], Awaitable[None]],
        tool_check: Callable[[SqliteUnitOfWork, dict[str, Any], dict[str, Any]], None] | None = None,
        protocol: ModelProtocol = ModelProtocol.FROZEN_V2,
        provider_check: Callable[[dict[str, Any], ModelProvider], None] | None = None,
        compaction_checkpoint_check: Callable[[GraphIdentity, CompactionRequest, PreparedModelStep],
                                             Awaitable[GraphPosition]] | None = None,
        successor_checkpoint_check: Callable[[GraphIdentity, PreparedCompactionLink],
                                            Awaitable[GraphPosition]] | None = None,
        fallback_checkpoint_check: Callable[[GraphIdentity, PreparedCompactionFallback],
                                           Awaitable[GraphPosition]] | None = None,
        clock: Callable[[], datetime] = _now, jitter: Callable[[], float] = random.random,
        retirement_timeout: float = 5.0,
        telemetry: TelemetrySink | None = None,
    ) -> None:
        if database is not scheduler.database or not 0 < retirement_timeout <= 60:
            raise ValueError("Gateway requires the scheduler database and bounded retirement timeout")
        if type(protocol) is not ModelProtocol or (protocol is not ModelProtocol.FROZEN_V2
                and (tool_check is None or provider_check is None)):
            raise ValueError("Generic protocol requires trusted tool and provider binding checks")
        self.database, self.scheduler, self.artifacts = database, scheduler, artifacts
        self._factory, self._sources, self._checkpoint = provider_factory, source_check, checkpoint_check
        self._tools = tool_check
        self._compaction_checkpoint = compaction_checkpoint_check
        self._successor_checkpoint = successor_checkpoint_check
        self._fallback_checkpoint = fallback_checkpoint_check
        self.protocol, self._provider_check = protocol, provider_check
        self.clock, self._jitter, self._timeout = clock, jitter, retirement_timeout
        self._telemetry = telemetry
        self._tasks: set[asyncio.Task[Any]] = set()
        self._ownership_lock = threading.RLock()
        self._task_owners: dict[asyncio.Task[Any], GraphIdentity] = {}
        self._cancel_events: dict[asyncio.Task[Any], tuple[asyncio.AbstractEventLoop, asyncio.Event]] = {}
        self._stopped: set[GraphIdentity] = set()
        self._drained: set[GraphIdentity] = set()
        self._owned_attempts: dict[GraphIdentity, set[str]] = {}
        self._closed = False
        self.logical_steps = LogicalModelSteps(scheduler)
        scheduler.health.lifecycle.register_execution_owner(self)
        scheduler.health.register_fault_handler(self.stop_all)

    def capture_idle(self) -> None:
        with self._ownership_lock:
            if any(not task.done() for task in self._tasks):
                raise AdmissionDenied("CAPTURE_MODEL_BUSY")

    def stop_all(self) -> None:
        with self._ownership_lock:
            self._closed = True
            self._stopped.update(self._owned_attempts)
            self._stopped.update(self._task_owners.values())
            signals = tuple(self._cancel_events.values())
        for loop, event in signals:
            if not loop.is_closed():
                loop.call_soon_threadsafe(event.set)

    def _validate(self, kind: str, value: dict[str, Any], *, request: dict[str, Any] | None = None) -> None:
        if self.protocol is ModelProtocol.ATTEMPT_V1:
            if kind == "ModelAttemptRequest":
                model_attempt_v1.validate_attempt_request(value)
                profile = value["step"]["model_profile"]
            elif kind == "ModelAttemptResult":
                model_attempt_v1.validate_agent_attempt_result(value, request=request)
                profile = value["model_profile"]
            elif kind == "ModelOutput":
                if request is None:
                    raise AdmissionDenied("MODEL_ORIGINAL_REQUEST_REQUIRED")
                validate_attempt_output(value, request=request)
                profile = value["model_profile"]
            else:
                validate_model_document(kind, value, request=request)
                profile = value["model_profile"]
            if profile["adapter_version"] != "langchain_attempt_v1":
                raise AdmissionDenied("MODEL_PROTOCOL_MISMATCH")
            return
        if (value.get("contract_version") == "model.v2") != (self.protocol is ModelProtocol.GENERIC_V2):
            raise AdmissionDenied("MODEL_PROTOCOL_MISMATCH")
        if self.protocol is ModelProtocol.GENERIC_V2:
            validate_model_document(kind, value, request=request)
        else:
            _validate(kind, value, request=request)

    def _step_protocol(self, step: sqlite3.Row) -> None:
        self._validate("ModelStepRequest", loads(step["request"]))

    def _track(self, task: asyncio.Task[Any], identity: GraphIdentity,
               cancel: asyncio.Event | None = None) -> None:
        with self._ownership_lock:
            self._tasks.add(task)
            self._task_owners[task] = identity
            self._drained.discard(identity)
            if cancel is not None:
                self._cancel_events[task] = (task.get_loop(), cancel)
                if self._closed or identity in self._stopped:
                    self._stopped.add(identity)
                    cancel.set()

        def done(item: asyncio.Task[Any]) -> None:
            with self._ownership_lock:
                self._tasks.discard(item)
                self._task_owners.pop(item, None)
                self._cancel_events.pop(item, None)
            if not item.cancelled():
                item.exception()

        task.add_done_callback(done)

    def _require_open(self, identity: GraphIdentity) -> None:
        with self._ownership_lock:
            if self._closed or identity in self._stopped:
                raise AdmissionDenied("MODEL_LOCAL_STOPPING")

    def signal_stop(self, identity: GraphIdentity) -> None:
        """Close this identity's local gate even when durable intent cannot be saved."""
        with self._ownership_lock:
            self._stopped.add(identity)
            signals = [signal for task, signal in self._cancel_events.items()
                       if self._task_owners.get(task) == identity]
        for loop, event in signals:
            loop.call_soon_threadsafe(event.set)

    async def drain_run(self, identity: GraphIdentity, timeout: float = 5.0) -> bool:
        return await self._wait_run(identity, timeout, quiescent=False)

    async def wait_quiescent(self, identity: GraphIdentity, timeout: float = 5.0) -> bool:
        return await self._wait_run(identity, timeout, quiescent=True)

    async def _wait_run(self, identity: GraphIdentity, timeout: float, *, quiescent: bool) -> bool:
        if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("Invalid model drain timeout")
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            with self._ownership_lock:
                if (identity in self._stopped) == quiescent:
                    return False
                pending = {task for task, owner in self._task_owners.items() if owner == identity and not task.done()}
            if not pending:
                break
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return False
            # asyncio.wait never cancels the owned work when its caller is cancelled.
            await asyncio.wait(pending, timeout=remaining)
        if not quiescent:
            with self._ownership_lock:
                self._drained.add(identity)
        try:
            with self.database.snapshot() as connection:
                self._retirement_facts(connection, identity, quiescent=quiescent)
        except AdmissionDenied:
            with self._ownership_lock:
                self._drained.discard(identity)
            return False
        return True

    def retirement_check(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any]:
        """Recheck this actual owner's closed gate and immutable retirement facts."""
        return self._retirement_facts(tx, identity)

    def quiescence_check(self, tx: SqliteUnitOfWork | sqlite3.Connection, identity: GraphIdentity) -> dict[str, Any]:
        return self._retirement_facts(tx, identity, quiescent=True)

    def _retirement_facts(self, tx: SqliteUnitOfWork | sqlite3.Connection,
                          identity: GraphIdentity, *, quiescent: bool = False) -> dict[str, Any]:
        self.scheduler.lease.require_held()
        with self._ownership_lock:
            if ((quiescent and (self._closed or identity in self._stopped))
                    or (not quiescent and (identity not in self._stopped or identity not in self._drained))
                    or any(owner == identity and not task.done() for task, owner in self._task_owners.items())):
                raise AdmissionDenied("MODEL_RETIREMENT_UNVERIFIED")
            owned = frozenset(self._owned_attempts.get(identity, ()))
        run = tx.execute("SELECT r.graph_thread_id,r.execution_epoch,r.worker_id,c.graph_version,c.state_schema_version "
                         "FROM runs r JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (identity.run_id,)).fetchone()
        if run is None or tuple(run) != (identity.graph_thread_id, identity.execution_epoch, self.scheduler.worker_id,
                                        identity.graph_version, identity.state_schema_version):
            raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")
        rows = tx.execute("SELECT a.id,a.execution_epoch,a.worker_id,a.status,a.local_retirement_ref,a.charged_tokens,"
                          "a.local_finished_at,r.attempt_id,r.execution_epoch AS retired_epoch,r.worker_id AS retired_worker,"
                          "r.request_task_done,r.provider_closed FROM model_attempts a LEFT JOIN model_retirements r "
                          "ON r.id=a.local_retirement_ref WHERE a.run_id=? ORDER BY a.id", (identity.run_id,)).fetchall()
        for row in rows:
            if (row["id"] not in owned or row["execution_epoch"] != identity.execution_epoch
                    or row["worker_id"] != self.scheduler.worker_id or row["status"] in {"reserved", "requesting"}
                    or row["attempt_id"] != row["id"] or row["retired_epoch"] != row["execution_epoch"]
                    or row["retired_worker"] != row["worker_id"] or row["request_task_done"] != 1 or row["provider_closed"] != 1):
                raise AdmissionDenied("MODEL_RETIREMENT_UNVERIFIED")
        return {"identity": asdict(identity), "worker_id": self.scheduler.worker_id, "attempts": [dict(row) for row in rows]}

    async def drain(self, timeout: float = 5.0) -> bool:
        """A false result forbids local retirement/shutdown claims."""
        deadline = asyncio.get_running_loop().time() + timeout
        while pending := {task for task in self._tasks if not task.done()}:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return False
            await asyncio.wait(pending, timeout=remaining)
        with self.database.snapshot() as connection:
            unresolved = connection.execute("SELECT 1 FROM model_attempts WHERE worker_id=? "
                                             "AND local_retirement_ref IS NULL LIMIT 1",
                                             (self.scheduler.worker_id,)).fetchone()
        return unresolved is None

    @staticmethod
    def _artifact(tx: SqliteUnitOfWork, run_id: str, reference: dict[str, Any]) -> None:
        validate("tools.schema.json", reference, "ArtifactRef")
        row = tx.execute("SELECT * FROM artifacts WHERE id=? AND run_id=?",
                         (reference["artifact_id"], run_id)).fetchone()
        if row is None or reference["classification"] != "restricted_raw" or (
            row["content_hash"], row["size"], row["classification"],
        ) != (reference["sha256"], reference["size_bytes"], reference["classification"]):
            raise AdmissionDenied("MODEL_ARTIFACT_BINDING_MISMATCH")

    @staticmethod
    def _basis(row: sqlite3.Row) -> DecisionBasis:
        return cast(DecisionBasis, decode_agent_document(row["basis"].encode(), expected_type=DecisionBasis))

    @staticmethod
    def _prepared(row: sqlite3.Row) -> PreparedModelStep:
        return PreparedModelStep(row["request_id"], row["id"], cast(Role, row["role"]),
                                 row["input_artifact_id"], row["input_hash"])

    def _current(self, tx: SqliteUnitOfWork, identity: GraphIdentity, step: sqlite3.Row, *,
                 starting: bool, current_context: bool = True,
                 preparation_check: Callable[[SqliteUnitOfWork, GraphIdentity], None] | None = None,
                 successor_preparation: SuccessorStepPreparation | None = None) -> sqlite3.Row:
        self._step_protocol(step)
        self.scheduler.lease.require_held()
        row = tx.execute("SELECT r.*,c.config_snapshot,c.budget_limits,c.deadline_at FROM runs r "
                         "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (identity.run_id,)).fetchone()
        if row is None:
            raise AdmissionDenied("RUN_CONFIGURATION_UNAVAILABLE")
        config = loads(row["config_snapshot"])
        basis = self._basis(step)
        if (step["run_id"] != identity.run_id or basis.run_id != identity.run_id
                or row["execution_epoch"] != identity.execution_epoch
                or basis.execution_epoch != identity.execution_epoch
                or row["worker_id"] != self.scheduler.worker_id
                or row["graph_thread_id"] != identity.graph_thread_id
                or config["graph_version"] != identity.graph_version
                or config["state_schema_version"] != identity.state_schema_version):
            raise AdmissionDenied("MODEL_IDENTITY_CONFLICT")
        if starting:
            self.scheduler.require_ready()
            (preparation_check or self.scheduler._admit)(tx, identity)
        else:
            health = self.scheduler.health.snapshot()
            if health.status != "healthy":
                raise AdmissionDenied("BACKEND_NOT_READY")
            self.scheduler._authorize_run(tx, identity.run_id)
        if tx.execute("SELECT 1 FROM workspace_claims WHERE run_id=? AND workspace_id=?",
                      (identity.run_id, row["workspace_id"])).fetchone() is None:
            raise AdmissionDenied("WORKSPACE_CLAIM_CONFLICT")
        if (row["status"] != "running" or row["cancel_requested_at"] is not None
                or row["stop_reason"] is not None):
            raise AdmissionDenied("RUN_STOPPING")
        if current_context and (row["received_input_seq"] != row["applied_input_seq"]
                or row["applied_input_seq"] != basis.applied_input_seq
                or row["context_revision"] != basis.context_revision):
            raise AdmissionDenied("MODEL_CONTEXT_SUPERSEDED")
        if row["blocking_approval_id"] is not None or row["blocking_question_id"] is not None:
            raise AdmissionDenied("RUN_WAIT_NOT_CONSUMED")
        read_run_limits(tx, identity.run_id).require_time(self.clock())
        binding = config["provider_binding"]
        provider = tx.execute("SELECT p.* FROM provider_configurations p JOIN provider_configuration_heads h "
                              "USING(config_id,config_version) WHERE p.config_id=? AND p.config_version=? "
                              "AND h.revoked_at IS NULL", (binding["config_id"], binding["config_version"])).fetchone()
        if provider is None or any(provider[key] != value for key, value in binding.items()):
            raise AdmissionDenied("PROVIDER_BINDING_REVOKED")
        if current_context:
            if successor_preparation is None:
                self._sources(tx, basis, self.clock())
            else:
                successor_preparation.check(tx, identity, loads(step["request"]), basis,
                                            step["input_bound"], step["counter_version"])
        self._check_tools(tx, loads(step["request"]), config)
        activity = self.scheduler._activity_for(tx, identity)
        if activity is not None:
            activity.ledger.require_available(tx, identity)
        return cast(sqlite3.Row, row)

    def _check_tools(self, tx: SqliteUnitOfWork, request: dict[str, Any], config: dict[str, Any]) -> None:
        if self.protocol is not ModelProtocol.FROZEN_V2 or request["tools"]:
            if self._tools is None:
                raise AdmissionDenied("MODEL_TOOL_CATALOG_BINDING_REQUIRED")
            self._tools(tx, request, config)

    def register_step(
        self, identity: GraphIdentity, request_id: str, request: dict[str, Any], *,
        role: Role, expected_output_schema: str, basis: DecisionBasis,
        input_token_bound: int, counter_version: str,
    ) -> PreparedModelStep:
        """Persist a trusted ContextBuilder result before a checkpoint uses it."""
        return cast(PreparedModelStep, self._register_step(identity, request_id, request,
            role=role, expected_output_schema=expected_output_schema, basis=basis,
            input_token_bound=input_token_bound, counter_version=counter_version))

    def register_logical_step(
        self, identity: GraphIdentity, role_request: ModelRoleRequest, request: dict[str, Any], *,
        expected_output_schema: str, basis: DecisionBasis, input_token_bound: int, counter_version: str,
        preparation_check: Callable[[SqliteUnitOfWork, GraphIdentity], None] | None = None,
    ) -> PreparedLogicalModel | ModelLoopLimit:
        """Commit the original model step and logical preparation receipt together."""
        with self.scheduler.health.lifecycle.operation():
            try:
                self._require_open(identity)
                return cast(PreparedLogicalModel | ModelLoopLimit, self._register_step(
                    identity, role_request.request_id, request, role=role_request.role,
                    expected_output_schema=expected_output_schema, basis=basis,
                    input_token_bound=input_token_bound, counter_version=counter_version,
                    logical_request=role_request, preparation_check=preparation_check))
            except IdempotencyConflict:
                raise
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                self.scheduler.health.storage_fault("LOGICAL_MODEL_STORAGE_FAILED")
                raise

    def _register_step(
        self, identity: GraphIdentity, request_id: str, request: dict[str, Any], *,
        role: Role, expected_output_schema: str, basis: DecisionBasis,
        input_token_bound: int, counter_version: str, logical_request: ModelRoleRequest | None = None,
        preparation_check: Callable[[SqliteUnitOfWork, GraphIdentity], None] | None = None,
        successor_preparation: SuccessorStepPreparation | None = None,
        fallback_preparation: FallbackStepPreparation | None = None,
    ) -> PreparedModelStep | PreparedLogicalModel | ModelLoopLimit:
        self._validate("ModelStepRequest", request)
        validate("common.schema.json", request_id, "Id", version=2)
        validate("https://schemas.devflow.invalid/context/v1/context.schema.json", counter_version, "Id")
        compactor = role == "compactor" and logical_request is not None and self.protocol is ModelProtocol.ATTEMPT_V1
        if successor_preparation is not None and logical_request is None:
            raise AdmissionDenied("COMPACTION_SUCCESSOR_PREPARATION_REQUIRED")
        if fallback_preparation is not None and (logical_request is None or successor_preparation is not None):
            raise AdmissionDenied("COMPACTION_FALLBACK_PREPARATION_REQUIRED")
        expected_schema = compaction_output_schema() if compactor else _ROLE_SCHEMAS.get(role)
        if (role not in {"planner", "actor", "evaluator", "reporter"} and not compactor
                or type(input_token_bound) is not int or not 0 <= input_token_bound <= _MAX
                or expected_output_schema != expected_schema
                or request["expected_step_version"] != 1):
            raise ValueError("Invalid trusted model preparation")
        if self.protocol is not ModelProtocol.FROZEN_V2 and request["role"] != role:
            raise AdmissionDenied("MODEL_ROLE_BINDING_MISMATCH")
        if logical_request is not None and (self.protocol is ModelProtocol.FROZEN_V2
                or request["model_step_id"] != logical_request.request_id
                or basis.sources.assembly_id != logical_request.request_id):
            raise AdmissionDenied("LOGICAL_MODEL_PREPARATION_MISMATCH")
        if self.protocol is ModelProtocol.FROZEN_V2 and role != "actor" and request["tools"]:
            raise AdmissionDenied("MODEL_ROLE_TOOL_EXPOSURE")
        encoded, encoded_basis = _encode(request), encode_agent_document(basis).decode()
        request = loads(encoded)
        expected_context = {"run_id": basis.run_id, "execution_epoch": basis.execution_epoch,
                            "based_input_seq": basis.applied_input_seq, "context_revision": basis.context_revision}
        if (any(request["context"][key] != value for key, value in expected_context.items())
                or request["input_hash"] != request["input_ref"]["sha256"]
                or basis.sources.context_sha256 != _digest(_encode(request["context"]))):
            raise AdmissionDenied("MODEL_CONTEXT_BINDING_MISMATCH")
        content = self.artifacts.read_internal(ArtifactRef(**request["input_ref"]), run_id=identity.run_id)
        bundle = loads(content)
        self._validate("ModelInputBundle", bundle, request=request)
        if bundle["context"] != request["context"] or bundle["model_profile"] != request["model_profile"]:
            raise AdmissionDenied("MODEL_INPUT_BINDING_MISMATCH")
        fingerprint = request_digest({"request": request, "basis": loads(encoded_basis), "role": role,
                                      "schema": expected_output_schema, "bound": input_token_bound,
                                      "counter": counter_version})
        with self.database.transaction() as tx:
            limits = read_run_limits(tx, identity.run_id)
            if self.protocol is ModelProtocol.ATTEMPT_V1 and limits.max_loops is None:
                raise AdmissionDenied("MODEL_LIMITS_PROTOCOL_MISMATCH")
            if logical_request is None and limits.max_loops is not None:
                raise AdmissionDenied("LOGICAL_MODEL_PREPARATION_REQUIRED")
            if logical_request is not None:
                registered_fallback = None if compactor else load_original_fallback(tx, identity, logical_request)
                if registered_fallback is not None and fallback_preparation is None:
                    raise AdmissionDenied("COMPACTION_FALLBACK_PREPARATION_REQUIRED")
                if fallback_preparation is not None:
                    if (registered_fallback != fallback_preparation.record or compactor
                            or self.protocol is not ModelProtocol.ATTEMPT_V1
                            or fallback_preparation.record.result.request.original_request != logical_request):
                        raise AdmissionDenied("COMPACTION_FALLBACK_PREPARATION_MISMATCH")
                    fallback_preparation.check(tx, identity, request, basis, input_token_bound, counter_version)
                registered_successor = tx.execute("SELECT 1 FROM compaction_successors WHERE run_id=? AND id=?",
                    (identity.run_id, logical_request.request_id)).fetchone() is not None
                if registered_successor and successor_preparation is None:
                    raise AdmissionDenied("COMPACTION_SUCCESSOR_PREPARATION_REQUIRED")
                if successor_preparation is not None:
                    if (not registered_successor or compactor or self.protocol is not ModelProtocol.ATTEMPT_V1
                            or successor_preparation.inspected.record.successor.request != logical_request):
                        raise AdmissionDenied("COMPACTION_SUCCESSOR_PREPARATION_MISMATCH")
                    successor_preparation.check(tx, identity, request, basis, input_token_bound, counter_version)
                if compactor:
                    record = require_compaction_record(tx, identity, logical_request)
                    if record.basis != basis:
                        raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
                    self._sources(tx, basis, self.clock())
                prior = self.logical_steps.prior(tx, identity, logical_request)
                if prior is not None:
                    if isinstance(prior, PreparedLogicalModel):
                        row = self._read_step(tx, prior.step)
                        if row["request_hash"] != fingerprint:
                            raise IdempotencyConflict("Logical request already has different immutable input")
                    return prior
                self.scheduler.require_ready()
                (preparation_check or self.scheduler._admit)(tx, identity)
                if not compactor and successor_preparation is None:
                    original = tx.execute("SELECT based_input_seq,context_revision FROM agent_role_requests WHERE id=?",
                                          (request_id,)).fetchone()
                    if original is None or tuple(original) != (basis.applied_input_seq, basis.context_revision):
                        raise AdmissionDenied("AGENT_CONTEXT_SUPERSEDED")
                if compactor:
                    self._sources(tx, basis, self.clock())
                limited = self.logical_steps.limit(tx, identity, logical_request)
                if limited is not None:
                    if not compactor and successor_preparation is None:
                        # The receipt is staged in this transaction. Confirm current
                        # sources before committing it, including without a model step.
                        self._sources(tx, basis, self.clock())
                    tx.commit()
                    return limited
            existing = tx.execute("SELECT * FROM model_steps WHERE run_id=? AND request_id=?",
                                  (identity.run_id, request_id)).fetchone()
            if existing is not None:
                self._step_protocol(existing)
                if existing["request_hash"] != fingerprint:
                    raise IdempotencyConflict("Model request already has different immutable input")
                return self._prepared(existing)
            self._artifact(tx, identity.run_id, request["input_ref"])
            tx.execute("INSERT INTO model_steps(id,run_id,request_id,role,expected_output_schema,request,request_hash,"
                       "basis,input_artifact_id,input_hash,input_bound,counter_version,status,created_at) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'prepared',?)", (
                           request["model_step_id"], identity.run_id, request_id, role, expected_output_schema,
                           encoded, fingerprint, encoded_basis, request["input_ref"]["artifact_id"],
                           request["input_hash"], input_token_bound, counter_version, utc_timestamp(self.clock())))
            row = tx.execute("SELECT * FROM model_steps WHERE id=?", (request["model_step_id"],)).fetchone()
            assert row is not None
            run = self._current(tx, identity, row, starting=True, preparation_check=preparation_check,
                                successor_preparation=successor_preparation)
            config = loads(run["config_snapshot"])
            profile = request["model_profile"]
            if (request["context"]["workspace_id"] != run["workspace_id"] or
                    any(profile[key] != config["model"][key] for key in ("provider_id", "model_id", "api_profile")) or
                    profile["config_version"] != config["provider_binding"]["config_version"]):
                raise AdmissionDenied("MODEL_PROFILE_BINDING_MISMATCH")
            if limits.budget is not None and request["max_output_tokens"] > limits.budget.max_output_tokens_per_attempt:
                raise AdmissionDenied("MODEL_OUTPUT_LIMIT")
            tx.execute("INSERT INTO budget_accounts(run_id) VALUES(?) ON CONFLICT DO NOTHING", (identity.run_id,))
            prepared = self._prepared(row)
            result: PreparedModelStep | PreparedLogicalModel = prepared
            if logical_request is not None:
                result = self.logical_steps.prepared(tx, identity, logical_request, prepared)
            tx.commit()
            return result

    def register_successor_step(self, identity: GraphIdentity,
                                 preparation: SuccessorStepPreparation) -> PreparedLogicalModel | ModelLoopLimit:
        """Use the sole model-step transaction for an inspected pending successor."""
        record = preparation.inspected.record
        successor = record.successor
        if self is not preparation.verifier.runtime.gateway or self.protocol is not ModelProtocol.ATTEMPT_V1:
            raise AdmissionDenied("COMPACTION_SUCCESSOR_PREPARATION_MISMATCH")
        with self.scheduler.health.lifecycle.operation():
            try:
                self._require_open(identity)
                return cast(PreparedLogicalModel | ModelLoopLimit, self._register_step(
                    identity, successor.request.request_id, preparation.request(), role=successor.request.role,
                    expected_output_schema=_ROLE_SCHEMAS[successor.request.role], basis=record.basis,
                    input_token_bound=successor.measurement.input_tokens,
                    counter_version=successor.measurement.counter_version,
                    logical_request=successor.request, successor_preparation=preparation))
            except IdempotencyConflict:
                raise
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                if self.scheduler.health.snapshot().status != "storage_fault":
                    self.scheduler.health.storage_fault("COMPACTION_SUCCESSOR_PREPARATION_STORAGE_FAILED")
                raise

    def register_fallback_step(self, identity: GraphIdentity,
                                preparation: FallbackStepPreparation) -> PreparedLogicalModel | ModelLoopLimit:
        """Count the registered original input in the sole model-step transaction."""
        original = preparation.record.result.request.original_request
        if self is not preparation.verifier.runtime.gateway or self.protocol is not ModelProtocol.ATTEMPT_V1:
            raise AdmissionDenied("COMPACTION_FALLBACK_PREPARATION_MISMATCH")
        with self.scheduler.health.lifecycle.operation():
            try:
                self._require_open(identity)
                return cast(PreparedLogicalModel | ModelLoopLimit, self._register_step(
                    identity, original.request_id, preparation.request(), role=original.role,
                    expected_output_schema=_ROLE_SCHEMAS[original.role], basis=preparation.compaction.original_basis,
                    input_token_bound=preparation.context.measurement.input_tokens,
                    counter_version=preparation.context.measurement.counter_version,
                    logical_request=original, preparation_check=preparation.current, fallback_preparation=preparation))
            except IdempotencyConflict:
                raise
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                if self.scheduler.health.snapshot().status != "storage_fault":
                    self.scheduler.health.storage_fault("COMPACTION_FALLBACK_PREPARATION_STORAGE_FAILED")
                raise

    def _read_step(self, tx: SqliteUnitOfWork, step: PreparedModelStep) -> sqlite3.Row:
        row = tx.execute("SELECT * FROM model_steps WHERE id=?", (step.model_step_id,)).fetchone()
        if row is None or self._prepared(row) != step:
            raise AdmissionDenied("MODEL_STEP_BINDING_MISMATCH")
        self._step_protocol(row)
        return cast(sqlite3.Row, row)

    def _attempt_limits(self, tx: SqliteUnitOfWork, identity: GraphIdentity, step: sqlite3.Row, *,
                        require_preparation: bool = False) -> RunLimits:
        limits = read_run_limits(tx, identity.run_id)
        if (limits.mode == "loop_only.v1") != (self.protocol is ModelProtocol.ATTEMPT_V1):
            raise AdmissionDenied("MODEL_LIMITS_PROTOCOL_MISMATCH")
        if limits.mode == "loop_only.v1":
            if fallback_for_step(tx, identity, step) is not None:
                if self._fallback_checkpoint is None:
                    raise AdmissionDenied("COMPACTION_FALLBACK_DISPATCH_NOT_ENABLED")
                require_fallback_preparation(tx, self.scheduler, identity, step, current_owner=require_preparation)
                return limits
        if tx.execute("SELECT 1 FROM compaction_successors WHERE run_id=? AND id=?",
                      (identity.run_id, step["request_id"])).fetchone() is not None:
            if self._successor_checkpoint is None or self.protocol is not ModelProtocol.ATTEMPT_V1:
                raise AdmissionDenied("COMPACTION_SUCCESSOR_NOT_ADOPTED")
            require_adopted_successor(tx, self.scheduler, identity, step, current_owner=require_preparation)
            return limits
        if require_preparation and limits.mode == "loop_only.v1":
            if step["role"] == "compactor":
                require_compaction_preparation(tx, self.scheduler, identity, step)
                return limits
            role = tx.execute("SELECT role,purpose_ref FROM agent_role_requests WHERE run_id=? AND id=?",
                              (identity.run_id, step["request_id"])).fetchone()
            if role is None:
                raise StorageError("LOGICAL_MODEL_RECEIPT_CORRUPT")
            original = ModelRoleRequest(step["request_id"], role["role"], role["purpose_ref"])
            preparation = self.logical_steps.prior(tx, identity, original)
            if not isinstance(preparation, PreparedLogicalModel) or preparation.step != self._prepared(step):
                raise StorageError("LOGICAL_MODEL_RECEIPT_CORRUPT")
        return limits

    def _existing(self, tx: SqliteUnitOfWork, identity: GraphIdentity, row: sqlite3.Row) -> ModelOutcome | None:
        self._step_protocol(row)
        if row["accepted_attempt_id"] is not None:
            if row["status"] == "superseded":
                return ModelOutcome(row["id"], "stale", row["accepted_attempt_id"], error_code="MODEL_CONTEXT_SUPERSEDED")
            try:
                self._current(tx, identity, row, starting=False)
            except AdmissionDenied:
                return ModelOutcome(row["id"], "stale", row["accepted_attempt_id"], error_code="MODEL_CONTEXT_SUPERSEDED")
            return ModelOutcome(row["id"], "accepted", row["accepted_attempt_id"], row["response_ref"])
        if row["status"] in {"failed", "cancelled", "superseded"}:
            return ModelOutcome(row["id"], "stale" if row["status"] == "superseded" else "fault",
                                error_code="MODEL_STEP_" + row["status"].upper())
        if row["current_attempt_id"] is not None:
            return ModelOutcome(row["id"], "unavailable", row["current_attempt_id"], error_code="MODEL_ATTEMPT_UNSETTLED")
        return None

    async def request_once(self, identity: GraphIdentity, step: PreparedModelStep) -> ModelOutcome:
        try:
            return await self._request_once(identity, step)
        except IdempotencyConflict:
            raise
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            if self._fallback_checkpoint is not None and self.scheduler.health.snapshot().status != "storage_fault":
                self.scheduler.health.storage_fault("COMPACTION_FALLBACK_DISPATCH_STORAGE_FAILED")
            raise

    async def _request_once(self, identity: GraphIdentity, step: PreparedModelStep) -> ModelOutcome:
        compaction = None
        successor = None
        fallback = None
        with self.database.transaction() as tx:
            row = self._read_step(tx, step)
            if row["role"] == "compactor":
                if self._compaction_checkpoint is None or self.protocol is not ModelProtocol.ATTEMPT_V1:
                    raise AdmissionDenied("COMPACTION_DISPATCH_NOT_ENABLED")
                record, _ = require_compaction_preparation(tx, self.scheduler, identity, row)
                compaction = record.request
            self._attempt_limits(tx, identity, row)
            if fallback_for_step(tx, identity, row) is not None:
                fallback = require_fallback_preparation(tx, self.scheduler, identity, row)
            if tx.execute("SELECT 1 FROM compaction_successors WHERE id=? AND run_id=?",
                          (row["request_id"], identity.run_id)).fetchone() is not None:
                successor = require_adopted_successor(tx, self.scheduler, identity, row).proof.link
            known = self._existing(tx, identity, row)
            if known is not None:
                return known
        self._require_open(identity)
        if fallback is not None:
            assert self._fallback_checkpoint is not None
            position = await self._fallback_checkpoint(identity, fallback)
            with self.database.transaction() as tx:
                if require_fallback_origin(tx, self.scheduler, identity, self._read_step(tx, step), expected=position) != fallback:
                    raise StorageError("COMPACTION_FALLBACK_PREPARATION_CORRUPT")
        elif successor is not None:
            assert self._successor_checkpoint is not None
            position = await self._successor_checkpoint(identity, successor)
            with self.database.transaction() as tx:
                self._successor_origin(tx, identity, self._read_step(tx, step), expected=position)
        elif compaction is None:
            await self._checkpoint(identity, step)
        else:
            assert self._compaction_checkpoint is not None
            position = await self._compaction_checkpoint(identity, compaction, step)
            with self.database.transaction() as tx:
                require_compaction_dispatch_position(tx, self.scheduler, identity, node="request_once", expected=position)
        self._require_open(identity)
        reservation = self._reserve(identity, step)
        if isinstance(reservation, ModelOutcome):
            return reservation
        cancel = asyncio.Event()
        with self._ownership_lock:
            self._owned_attempts.setdefault(identity, set()).add(reservation["attempt_id"])
        runner = asyncio.create_task(self._owned_execute(identity, reservation, cancel))
        self._track(runner, identity, cancel)
        try:
            return await asyncio.shield(runner)
        except asyncio.CancelledError:
            cancel.set()
            # The owned runner retains all cleanup and records it independently.
            raise

    def _successor_origin(self, tx: SqliteUnitOfWork, identity: GraphIdentity, step: sqlite3.Row, *,
                          expected: GraphPosition | None = None) -> None:
        """Keep the verified original leaf bound through reservation and sending."""
        from devflow.agent.dispatch import require_dispatch_position

        if self._successor_checkpoint is None:
            raise AdmissionDenied("COMPACTION_SUCCESSOR_NOT_ADOPTED")
        require_adopted_successor(tx, self.scheduler, identity, step)
        try:
            position = require_dispatch_position(identity)
        except ValueError as error:
            raise AdmissionDenied("COMPACTION_SUCCESSOR_DISPATCH_REQUIRED") from error
        if (len(position.tasks) != 2 or position.tasks[0].node != "successor"
                or position.tasks[-1].node != "request_once"
                or position.tasks[-1].checkpoint_namespace != "successor:" + position.tasks[0].task_id
                or expected is not None and position != expected):
            raise AdmissionDenied("COMPACTION_SUCCESSOR_DISPATCH_REQUIRED")
        require_compaction_dispatch_position(tx, self.scheduler, identity, node="request_once", expected=position)

    async def _owned_execute(self, identity: GraphIdentity, request: dict[str, Any], cancel: asyncio.Event) -> ModelOutcome:
        try:
            return await self._execute(identity, request, cancel)
        except BaseException:
            self._unknown(request)
            raise

    def _reserve(self, identity: GraphIdentity, prepared: PreparedModelStep) -> dict[str, Any] | ModelOutcome:
        self._require_open(identity)
        with self.database.transaction() as tx:
            step = self._read_step(tx, prepared)
            limits = self._attempt_limits(tx, identity, step, require_preparation=True)
            if fallback_for_step(tx, identity, step) is not None:
                require_fallback_origin(tx, self.scheduler, identity, step)
            if tx.execute("SELECT 1 FROM compaction_successors WHERE id=? AND run_id=?",
                          (step["request_id"], identity.run_id)).fetchone() is not None:
                self._successor_origin(tx, identity, step)
            if step["role"] == "compactor":
                if self._compaction_checkpoint is None:
                    raise AdmissionDenied("COMPACTION_DISPATCH_NOT_ENABLED")
                require_compaction_dispatch_position(tx, self.scheduler, identity, node="request_once")
            known = self._existing(tx, identity, step)
            if known is not None:
                return known
            run = self._current(tx, identity, step, starting=True)
            previous = tx.execute("SELECT * FROM model_attempts WHERE model_step_id=? ORDER BY attempt_no DESC LIMIT 1",
                                  (step["id"],)).fetchone()
            attempt_no = 1 if previous is None else previous["attempt_no"] + 1
            if previous is not None:
                if (step["status"] != "retry_wait" or previous["local_retirement_ref"] is None
                        or previous["retry_at"] is None or previous["error_code"] not in _RETRYABLE):
                    raise AdmissionDenied("MODEL_RETRY_NOT_AUTHORIZED")
                if self.clock() < datetime.fromisoformat(previous["retry_at"].replace("Z", "+00:00")):
                    return ModelOutcome(step["id"], "retry_wait", previous["id"], retry_ref=previous["retry_ref"],
                                        error_code=previous["error_code"])
            if tx.execute("SELECT 1 FROM model_attempts WHERE run_id=? AND local_retirement_ref IS NULL",
                          (identity.run_id,)).fetchone() is not None:
                raise AdmissionDenied("MODEL_ATTEMPT_UNSETTLED")
            activity = self.scheduler._activity_for(tx, identity)
            if activity is not None:
                activity.before_reservation(tx, identity)
            account = tx.execute("SELECT * FROM budget_accounts WHERE run_id=?", (identity.run_id,)).fetchone()
            assert account is not None
            request = loads(step["request"])
            tokens = step["input_bound"] + request["max_output_tokens"]
            seconds = request["timeout_seconds"]
            budget = limits.budget
            if budget is not None and (account["model_attempts"] >= budget.max_model_attempts
                    or attempt_no > min(100, budget.max_attempts_per_step)
                    or tokens + account["consumed_tokens"] + account["reserved_tokens"] > budget.max_total_tokens
                    or seconds + account["active_seconds"] + account["reserved_seconds"] > budget.max_active_seconds):
                raise AdmissionDenied("MODEL_BUDGET_EXHAUSTED")
            if (attempt_no > _MAX or account["model_attempts"] >= _MAX
                    or tokens + account["consumed_tokens"] + account["reserved_tokens"] > _MAX
                    or seconds + account["active_seconds"] + account["reserved_seconds"] > _MAX):
                raise AdmissionDenied("MODEL_ACCOUNTING_CAPACITY_EXCEEDED")
            attempt_id = _new("attempt_")
            config = loads(run["config_snapshot"])
            actual = {"step": request, "attempt_id": attempt_id, "attempt_no": attempt_no,
                      "execution_epoch": identity.execution_epoch, "request_id": _new("request_"),
                      "budget_reservation_id": _new("reservation_"), "credential_ref": config["provider_binding"]["credential_ref"]}
            actual["step"]["expected_step_version"] = step["version"]
            if self.protocol is not ModelProtocol.FROZEN_V2:
                actual["contract_version"] = self.protocol.value
            self._validate("ModelAttemptRequest", actual)
            tx.execute("INSERT INTO model_attempts(id,run_id,model_step_id,attempt_no,execution_epoch,worker_id,"
                       "request_id,request,status,reserved_tokens,reserved_seconds,reserved_at) "
                       "VALUES(?,?,?,?,?,?,?,?,'reserved',?,?,?)", (
                           attempt_id, identity.run_id, step["id"], attempt_no, identity.execution_epoch,
                           self.scheduler.worker_id, actual["request_id"], _encode(actual), tokens, seconds, utc_timestamp(self.clock())))
            updated = tx.execute("UPDATE model_steps SET status='requesting',current_attempt_id=?,version=version+1 "
                                 "WHERE id=? AND version=? AND current_attempt_id IS NULL AND accepted_attempt_id IS NULL",
                                 (attempt_id, step["id"], step["version"]))
            if updated.rowcount != 1:
                raise AdmissionDenied("MODEL_STEP_VERSION_CONFLICT")
            tx.execute("UPDATE budget_accounts SET version=version+1,model_attempts=model_attempts+1,"
                       "reserved_tokens=reserved_tokens+?,reserved_seconds=reserved_seconds+? WHERE run_id=?",
                       (tokens, seconds, identity.run_id))
            self._budget_event(tx, identity.run_id)
            self._require_open(identity)
            tx.commit()
            return actual

    def _send(self, identity: GraphIdentity, request: dict[str, Any]) -> None:
        self._require_open(identity)
        self._validate("ModelAttemptRequest", request)
        # A reservation survives pause/new input; cancellation and authorization
        # revocation still fence physical sending at this local coordination point.
        with self.database.transaction() as tx:
            self.scheduler.require_ready()
            self.scheduler._authorize_run(tx, identity.run_id)
            row = tx.execute("SELECT r.*,c.config_snapshot,c.deadline_at FROM runs r JOIN run_configurations c ON c.run_id=r.id "
                             "WHERE r.id=?", (identity.run_id,)).fetchone()
            if (row is None or row["status"] != "running" or row["cancel_requested_at"] is not None
                    or row["stop_reason"] is not None or row["execution_epoch"] != identity.execution_epoch
                    or row["worker_id"] != self.scheduler.worker_id):
                raise AdmissionDenied("MODEL_SEND_FENCED")
            if (read_run_limits(tx, identity.run_id).deadline_exceeded(self.clock())
                    or tx.execute("SELECT 1 FROM workspace_claims WHERE run_id=? AND workspace_id=?",
                                  (identity.run_id, row["workspace_id"])).fetchone() is None):
                raise AdmissionDenied("MODEL_SEND_FENCED")
            binding = loads(row["config_snapshot"])["provider_binding"]
            if tx.execute("SELECT 1 FROM provider_configuration_heads WHERE config_id=? AND config_version=? "
                          "AND revoked_at IS NULL", (binding["config_id"], binding["config_version"])).fetchone() is None:
                raise AdmissionDenied("PROVIDER_BINDING_REVOKED")
            step = tx.execute("SELECT * FROM model_steps WHERE id=?", (request["step"]["model_step_id"],)).fetchone()
            assert step is not None
            self._step_protocol(step)
            self._attempt_limits(tx, identity, step, require_preparation=True)
            if fallback_for_step(tx, identity, step) is not None:
                require_fallback_origin(tx, self.scheduler, identity, step)
            if tx.execute("SELECT 1 FROM compaction_successors WHERE id=? AND run_id=?",
                          (step["request_id"], identity.run_id)).fetchone() is not None:
                self._successor_origin(tx, identity, step)
            if step["role"] == "compactor":
                if self._compaction_checkpoint is None:
                    raise AdmissionDenied("COMPACTION_DISPATCH_NOT_ENABLED")
                require_compaction_dispatch_position(tx, self.scheduler, identity, node="request_once")
            self._sources(tx, self._basis(step), self.clock())
            self._check_tools(tx, request["step"], loads(row["config_snapshot"]))
            activity = self.scheduler._activity_for(tx, identity)
            if activity is not None:
                activity.ledger.require_available(tx, identity)
            changed = tx.execute("UPDATE model_attempts SET status='requesting',started_at=? WHERE id=? AND status='reserved'",
                                 (utc_timestamp(self.clock()), request["attempt_id"]))
            if changed.rowcount != 1:
                raise AdmissionDenied("MODEL_ATTEMPT_ALREADY_DISPATCHED")
            self._require_open(identity)
            tx.commit()

    def _fallback(self, request: dict[str, Any], code: str, *, cancelled: bool = False,
                  unsent: bool = False) -> dict[str, Any]:
        self._validate("ModelAttemptRequest", request)
        result = {"status": "cancelled" if cancelled else "unknown", "context": request["step"]["context"],
                "model_profile": request["step"]["model_profile"], "model_step_id": request["step"]["model_step_id"],
                "attempt_id": request["attempt_id"], "attempt_no": request["attempt_no"],
                "execution_epoch": request["execution_epoch"], "response_complete": False,
                "local_finished_at": utc_timestamp(self.clock()), "finish_reason": "cancelled" if cancelled else "unknown",
                "response_ref": None, "continuation_ref": None, "usage": {
                    "input_tokens": 0 if unsent else None, "output_tokens": 0 if unsent else None,
                    "cached_input_tokens": 0 if unsent else None, "measurement_quality": "measured" if unsent else "unknown"},
                "error_code": code}
        if self.protocol is not ModelProtocol.FROZEN_V2:
            result.update({key: request["step"][key] for key in (
                "role", "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")})
            result["contract_version"] = self.protocol.value
        return result

    async def _execute(self, identity: GraphIdentity, request: dict[str, Any], cancel: asyncio.Event) -> ModelOutcome:
        provider: ModelProvider | None = None
        started = time.monotonic()
        if cancel.is_set():
            return self._settle(identity, request, self._fallback(request, "MODEL_CANCELLED", cancelled=True, unsent=True),
                                elapsed=0.0, allow_adoption=False)
        try:
            provider = self._factory(loads(_encode(request)))
            if self._provider_check is not None:
                self._provider_check(loads(_encode(request)), provider)
            self._send(identity, request)
        except Exception as error:
            source_fault = (request["step"].get("role") == "compactor" or self._successor_checkpoint is not None
                            or self._fallback_checkpoint is not None) and isinstance(
                error, (StorageError, sqlite3.DatabaseError, ArtifactError))
            if source_fault and self.scheduler.health.snapshot().status != "storage_fault":
                self.scheduler.health.storage_fault("COMPACTION_DISPATCH_STORAGE_FAILED")
            if provider is not None:
                closing = asyncio.create_task(provider.aclose())
                _, pending = await asyncio.wait((closing,), timeout=self._timeout)
                if pending or closing.cancelled() or closing.exception() is not None:
                    if pending:
                        late = asyncio.create_task(self._late_unsent(identity, request, closing))
                        self._track(late, identity)
                    self._unknown(request)
                    if source_fault:
                        raise
                    return ModelOutcome(request["step"]["model_step_id"], "unavailable", request["attempt_id"], error_code="MODEL_RETIREMENT_UNVERIFIED")
            if source_fault:
                raise
            return self._settle(identity, request, self._fallback(request, "MODEL_SEND_FENCED", unsent=True),
                                elapsed=0.0, allow_adoption=False)
        async def send() -> dict[str, Any]:
            with self._ownership_lock:
                stopped = self._closed or identity in self._stopped
            if stopped or cancel.is_set():
                raise ProviderCancelled(self._fallback(request, "MODEL_CANCELLED", cancelled=True, unsent=True))
            assert provider is not None
            return await provider.request(loads(_encode(request)))

        task = asyncio.create_task(send())
        stop = asyncio.create_task(cancel.wait())
        completed, _ = await asyncio.wait((task, stop), timeout=request["step"]["timeout_seconds"],
                                          return_when=asyncio.FIRST_COMPLETED)
        was_cancelled, timed_out = cancel.is_set(), not completed
        if task not in completed:
            task.cancel()
        stop.cancel()
        await asyncio.gather(stop, return_exceptions=True)
        close = asyncio.create_task(provider.aclose())
        cleanup_tasks: tuple[asyncio.Task[Any], ...] = (task, close)
        _, pending = await asyncio.wait(cleanup_tasks, timeout=self._timeout)
        if pending or close.cancelled() or close.exception() is not None:
            if pending:
                late = asyncio.create_task(self._late_cleanup(identity, request, task, close, started,
                    was_cancelled=was_cancelled, timed_out=timed_out))
                self._track(late, identity)
            else:
                self._task_result(task, request, was_cancelled, timed_out)
            self._unknown(request)
            return ModelOutcome(request["step"]["model_step_id"], "unavailable", request["attempt_id"], error_code="MODEL_RETIREMENT_UNVERIFIED")
        result = self._task_result(task, request, was_cancelled, timed_out)
        retry_after = None
        try:
            result = loads(_encode(result))
            retry_after = await asyncio.to_thread(self._verify_result, request, result)
        except Exception:
            result = self._fallback(request, "MODEL_RESULT_INVALID")
        return self._settle(identity, request, result, elapsed=time.monotonic() - started,
                            allow_adoption=not cancel.is_set() and not timed_out,
                            allow_retry=not cancel.is_set(), retry_after=retry_after)

    async def _late_unsent(self, identity: GraphIdentity, request: dict[str, Any], close: asyncio.Task[None]) -> None:
        await asyncio.gather(close, return_exceptions=True)
        if not close.cancelled() and close.exception() is None:
            # Cleanup can outlive a failed initial unknown-state write.
            self._unknown(request)
            self._settle(identity, request, self._fallback(request, "MODEL_SEND_FENCED", unsent=True),
                         elapsed=0.0, allow_adoption=False)

    def _task_result(self, task: asyncio.Task[dict[str, Any]], request: dict[str, Any],
                     cancelled: bool, timed_out: bool) -> dict[str, Any]:
        try:
            result = task.result()
        except ProviderCancelled as error:
            result = error.result
        except BaseException:
            return self._fallback(request, "MODEL_CANCELLED" if cancelled else "MODEL_TIMEOUT" if timed_out else
                                  "MODEL_REQUEST_FAILED", cancelled=cancelled)
        if timed_out and not cancelled and result.get("error_code") == "MODEL_CANCELLED":
            result = {**result, "status": "unknown", "error_code": "MODEL_TIMEOUT", "finish_reason": "unknown"}
        return result

    async def _late_cleanup(self, identity: GraphIdentity, request: dict[str, Any],
                            task: asyncio.Task[dict[str, Any]], close: asyncio.Task[None], started: float, *,
                            was_cancelled: bool, timed_out: bool) -> None:
        await asyncio.gather(task, close, return_exceptions=True)
        if close.cancelled() or close.exception() is not None:
            return
        # Persist unknown even if the initial state write failed.
        self._unknown(request)
        result = self._task_result(task, request, was_cancelled, timed_out)
        try:
            result = loads(_encode(result))
            await asyncio.to_thread(self._verify_result, request, result)
        except Exception:
            result = self._fallback(request, "MODEL_RESULT_INVALID")
        self._settle(identity, request, result, elapsed=time.monotonic() - started, allow_adoption=False)

    def _verify_result(self, request: dict[str, Any], result: dict[str, Any]) -> RetryAfter | None:
        self._validate("ModelAttemptResult", result, request=request)
        run_id = request["step"]["context"]["run_id"]
        retry_after = None
        if result["response_ref"] is not None:
            content = self.artifacts.read_internal(ArtifactRef(**result["response_ref"]), run_id=run_id)
            if result["status"] == "failed" and result["error_code"] in {"MODEL_RATE_LIMITED", "MODEL_SERVICE_ERROR"}:
                # Old failed/partial response evidence is not a retry document.
                try:
                    document = loads(content)
                except ValueError:
                    document = None
                if isinstance(document, dict) and document.get("codec") == RETRY_CODEC:
                    retry_after = decode_retry_advice(content, request=request, result=result)
            if result["response_complete"]:
                output = loads(content)
                self._validate("ModelOutput", output, request=request)
                if output["message"]["continuation_ref"] != result["continuation_ref"]:
                    raise AdmissionDenied("MODEL_CONTINUATION_MISMATCH")
        if result["continuation_ref"] is not None:
            self.artifacts.read_internal(ArtifactRef(**result["continuation_ref"]["artifact"]), run_id=run_id)
        return retry_after

    def _unknown(self, request: dict[str, Any]) -> None:
        try:
            with self.database.transaction() as tx:
                tx.execute("UPDATE model_attempts SET status='unknown',error_code='MODEL_RETIREMENT_UNVERIFIED' "
                           "WHERE id=? AND status IN ('reserved','requesting')", (request["attempt_id"],))
                tx.commit()
        except IdempotencyConflict:
            raise
        except (StorageError, sqlite3.DatabaseError):
            if self.scheduler.health.snapshot().status != "storage_fault":
                self.scheduler.health.storage_fault("MODEL_ATTEMPT_STATE_STORAGE_FAILED")
            raise

    @staticmethod
    def _charge(usage: dict[str, Any], reservation: int) -> int:
        validate("modules.schema.json", usage, "ModelUsage", version=2)
        if usage["cached_input_tokens"] is not None and usage["input_tokens"] is not None and usage["cached_input_tokens"] > usage["input_tokens"]:
            raise ValueError("Cached tokens exceed total input tokens")
        observed = (usage["input_tokens"] or 0) + (usage["output_tokens"] or 0)
        amount = observed if usage["measurement_quality"] == "measured" else max(reservation, observed)
        if amount > _MAX:
            raise ValueError("Token accounting exceeds supported range")
        return cast(int, amount)

    def _settle(self, identity: GraphIdentity, request: dict[str, Any], result: dict[str, Any], *,
                elapsed: float, allow_adoption: bool, allow_retry: bool = False,
                retry_after: RetryAfter | None = None) -> ModelOutcome:
        try:
            return self._settle_original(identity, request, result, elapsed=elapsed,
                allow_adoption=allow_adoption, allow_retry=allow_retry, retry_after=retry_after)
        except IdempotencyConflict:
            raise
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            if self.scheduler.health.snapshot().status != "storage_fault":
                self.scheduler.health.storage_fault("MODEL_SETTLEMENT_STORAGE_FAILED")
            raise

    def _settle_original(self, identity: GraphIdentity, request: dict[str, Any], result: dict[str, Any], *,
                         elapsed: float, allow_adoption: bool, allow_retry: bool,
                         retry_after: RetryAfter | None) -> ModelOutcome:
        self._validate("ModelAttemptResult", result, request=request)
        with self.database.transaction() as tx:
            attempt = tx.execute("SELECT * FROM model_attempts WHERE id=?", (request["attempt_id"],)).fetchone()
            step = tx.execute("SELECT * FROM model_steps WHERE id=?", (request["step"]["model_step_id"],)).fetchone()
            assert attempt is not None and step is not None
            self._step_protocol(step)
            # Original fees/retirement still settle after the Run changes epoch.
            self._attempt_limits(tx, identity, step)
            if attempt["local_retirement_ref"] is not None:
                known = self._existing(tx, identity, step)
                return known or ModelOutcome(step["id"], "unavailable", attempt["id"], error_code="MODEL_ALREADY_RETIRED")
            if loads(attempt["request"]) != request or attempt["worker_id"] != self.scheduler.worker_id:
                raise AdmissionDenied("MODEL_ATTEMPT_BINDING_MISMATCH")
            if result["response_ref"] is not None:
                self._artifact(tx, identity.run_id, result["response_ref"])
            if result["continuation_ref"] is not None:
                self._artifact(tx, identity.run_id, result["continuation_ref"]["artifact"])
            retirement = _new("retirement_")
            settled_at = self.clock()
            now = utc_timestamp(settled_at)
            tx.execute("INSERT INTO model_retirements VALUES(?,?,?,?,1,1,?)",
                       (retirement, attempt["id"], attempt["execution_epoch"], attempt["worker_id"], now))
            amount = self._charge(result["usage"], attempt["reserved_tokens"])
            # Late cleanup may settle fees, but never reopen its unknown status.
            status = result["status"] if attempt["status"] in {"reserved", "requesting"} else attempt["status"]
            current = False
            try:
                self._current(tx, identity, step, starting=False)
                current = True
            except AdmissionDenied:
                pass
            with self._ownership_lock:
                current = current and not self._closed and identity not in self._stopped
            adopted = (allow_adoption and current and status == "completed" and result["response_complete"]
                       and step["current_attempt_id"] == attempt["id"] and step["accepted_attempt_id"] is None)
            retryable = (current and not adopted and status != "completed" and result["error_code"] in _RETRYABLE
                         and attempt["status"] != "unknown" and allow_retry)
            retry_ref, retry_at, delay = None, None, 0.0
            if retryable:
                jitter = self._jitter()
                if not 0 <= jitter <= 1:
                    raise ValueError("Retry jitter must be between zero and one")
                delay = min(60.0, float(2 ** min(attempt["attempt_no"] - 1, 6))) * (0.5 + 0.5 * jitter)
                retry_time = settled_at + timedelta(seconds=delay)
                if retry_after is not None:
                    retry_time = max(retry_time, retry_after.received_at + timedelta(seconds=retry_after.delay_seconds))
                    delay = (retry_time - settled_at).total_seconds()
                retry_ref, retry_at = _new("retry_"), utc_timestamp(retry_time)
            tx.execute("UPDATE model_attempts SET status=?,charged_tokens=?,measurement_quality=?,usage=?,response_ref=?,"
                       "result=?,error_code=?,local_finished_at=?,local_retirement_ref=?,retry_at=?,retry_ref=? WHERE id=?", (
                           status, amount, result["usage"]["measurement_quality"], _encode(result["usage"]),
                           result["response_ref"]["artifact_id"] if result["response_ref"] else None,
                           _encode(result), result["error_code"], now, retirement, retry_at, retry_ref, attempt["id"]))
            tx.execute("INSERT INTO model_usage_evidence VALUES(?,?,1,?,?,?,?)", (
                attempt["id"], "initial", _encode(result["usage"]), _digest(_encode(result["usage"])), amount, now))
            activity = self.scheduler._activity_for(tx, identity)
            if activity is not None:
                activity.ledger.checkpoint(tx, identity)
            time_charge = max(0.0, elapsed) + delay if activity is None else 0.0
            tx.execute("UPDATE budget_accounts SET version=version+1,consumed_tokens=consumed_tokens+?,"
                       "reserved_tokens=reserved_tokens-?,active_seconds=active_seconds+?,"
                       "reserved_seconds=reserved_seconds-? WHERE run_id=?", (
                           amount, attempt["reserved_tokens"], time_charge,
                           attempt["reserved_seconds"], identity.run_id))
            next_status = "completed" if adopted else "superseded" if not current else "retry_wait" if retryable else "failed"
            if step["current_attempt_id"] == attempt["id"]:
                tx.execute("UPDATE model_steps SET status=?,version=version+1,current_attempt_id=NULL,"
                           "accepted_attempt_id=?,response_ref=? WHERE id=?", (
                               next_status, attempt["id"] if adopted else step["accepted_attempt_id"],
                               result["response_ref"]["artifact_id"] if adopted else step["response_ref"], step["id"]))
            context = request["step"]["context"]
            payload = {"model_step_id": step["id"], "attempt_id": attempt["id"], "status": status,
                       "measurement_quality": result["usage"]["measurement_quality"],
                       "context_revision": context["context_revision"], "based_input_seq": context["based_input_seq"]}
            if result["response_ref"] is not None:
                payload["response_ref"] = result["response_ref"]["artifact_id"]
            append_run_event(tx, identity.run_id, "model.attempt_completed", payload, now)
            self._budget_event(tx, identity.run_id)
            tx.commit()
        publish_model_evidence(self.database, self._telemetry, attempt["id"], 1)
        if adopted:
            return ModelOutcome(step["id"], "accepted", attempt["id"], result["response_ref"]["artifact_id"])
        if retryable:
            return ModelOutcome(step["id"], "retry_wait", attempt["id"], retry_ref=retry_ref, error_code=result["error_code"])
        return ModelOutcome(step["id"], "stale" if not current else "fault", attempt["id"],
                            error_code="MODEL_CONTEXT_SUPERSEDED" if not current else result["error_code"] or "MODEL_NOT_ADOPTED")

    def record_usage(self, attempt_id: str, evidence_id: str, *, revision: int,
                     usage: dict[str, Any]) -> None:
        """Trusted billing adapter: monotonically revised evidence, delta only."""
        validate("common.schema.json", evidence_id, "Id", version=2)
        if type(revision) is not int or revision < 2:
            raise ValueError("Usage correction revision must follow initial evidence")
        document = _encode(usage)
        with self.database.transaction() as tx:
            attempt = tx.execute("SELECT * FROM model_attempts WHERE id=?", (attempt_id,)).fetchone()
            if attempt is None or attempt["local_retirement_ref"] is None:
                raise AdmissionDenied("MODEL_ATTEMPT_NOT_RETIRED")
            self._validate("ModelAttemptRequest", loads(attempt["request"]))
            existing = tx.execute("SELECT * FROM model_usage_evidence WHERE attempt_id=? AND evidence_id=?",
                                  (attempt_id, evidence_id)).fetchone()
            if existing is not None:
                if existing["usage_hash"] != _digest(document) or existing["revision"] != revision:
                    raise IdempotencyConflict("Usage evidence identity conflict")
                return
            previous = tx.execute("SELECT max(revision) FROM model_usage_evidence WHERE attempt_id=?", (attempt_id,)).fetchone()[0]
            if revision != previous + 1:
                raise AdmissionDenied("MODEL_USAGE_REVISION_CONFLICT")
            if attempt["measurement_quality"] == "measured" and usage["measurement_quality"] != "measured":
                raise AdmissionDenied("MODEL_USAGE_QUALITY_REGRESSION")
            amount = self._charge(usage, attempt["reserved_tokens"])
            tx.execute("INSERT INTO model_usage_evidence VALUES(?,?,?,?,?,?,?)", (
                attempt_id, evidence_id, revision, document, _digest(document), amount, utc_timestamp(self.clock())))
            tx.execute("UPDATE budget_accounts SET version=version+1,consumed_tokens=consumed_tokens+? WHERE run_id=?",
                       (amount - attempt["charged_tokens"], attempt["run_id"]))
            tx.execute("UPDATE model_attempts SET charged_tokens=?,measurement_quality=?,usage=? WHERE id=?",
                       (amount, usage["measurement_quality"], document, attempt_id))
            self._budget_event(tx, attempt["run_id"])
            tx.commit()
        publish_model_evidence(self.database, self._telemetry, attempt_id, revision)

    def _budget(self, tx: SqliteUnitOfWork, run_id: str) -> dict[str, Any]:
        from devflow.infrastructure.sqlite.repositories.accounting import read_budget
        return read_budget(tx, run_id)

    def _budget_event(self, tx: SqliteUnitOfWork, run_id: str) -> None:
        from devflow.infrastructure.sqlite.repositories.events import append_accounting_update
        append_accounting_update(tx, run_id, utc_timestamp(self.clock()))

    def budget(self, run_id: str) -> dict[str, Any]:
        with self.database.transaction() as tx:
            return self._budget(tx, run_id)

    def retry_ready(self, identity: GraphIdentity, prepared: PreparedModelStep, outcome: ModelOutcome) -> bool:
        """No sleeping: the scheduler retries only after a fresh complete check."""
        with self.database.transaction() as tx:
            step = self._read_step(tx, prepared)
            self._attempt_limits(tx, identity, step, require_preparation=True)
            self._current(tx, identity, step, starting=True)
            attempt = tx.execute("SELECT * FROM model_attempts WHERE id=? AND model_step_id=?",
                                 (outcome.attempt_id, prepared.model_step_id)).fetchone()
            return bool(outcome.kind == "retry_wait" and step["status"] == "retry_wait"
                        and step["current_attempt_id"] is None and step["accepted_attempt_id"] is None
                        and attempt is not None and attempt["local_retirement_ref"] is not None
                        and attempt["retry_ref"] == outcome.retry_ref and attempt["error_code"] == outcome.error_code
                        and attempt["retry_at"] is not None and self.clock() >=
                        datetime.fromisoformat(attempt["retry_at"].replace("Z", "+00:00")))

    def decision_source(self, identity: GraphIdentity, outcome: ModelOutcome) -> tuple[Role, str, DecisionSource]:
        """A-held source for B's role parser, only for a current adopted response."""
        with self.database.transaction() as tx:
            row = tx.execute("SELECT * FROM model_steps WHERE id=?", (outcome.model_step_id,)).fetchone()
            if row is None or row["status"] != "completed" or outcome.kind != "accepted" or (row["accepted_attempt_id"], row["response_ref"]) != (
                outcome.attempt_id, outcome.response_ref,
            ):
                raise AdmissionDenied("MODEL_RESPONSE_NOT_ADOPTED")
            if row["role"] == "compactor":
                raise AdmissionDenied("COMPACTION_ROLE_DECISION_FORBIDDEN")
            self._step_protocol(row)
            if fallback_for_step(tx, identity, row) is not None:
                if self._fallback_checkpoint is None:
                    raise AdmissionDenied("COMPACTION_FALLBACK_DISPATCH_NOT_ENABLED")
                require_fallback_preparation(tx, self.scheduler, identity, row)
            self._current(tx, identity, row, starting=False)
            return cast(Role, row["role"]), row["expected_output_schema"], DecisionSource(
                self._basis(row), row["id"], row["accepted_attempt_id"], row["response_ref"])
