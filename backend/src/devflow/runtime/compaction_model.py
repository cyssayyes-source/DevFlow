"""Original compactor preparation and stopped exchange inspection."""
from devflow.application.common.errors import ArtifactError

from dataclasses import dataclass
from contextlib import nullcontext
import sqlite3
from typing import Any, Callable, TypeVar

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_exchange import CompactionExchangeError, parse_compaction_exchange
from devflow.context.compaction_input import parse_compaction_input
from devflow.context.documents_v2 import decode_context_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_records import load_compaction_record, require_compaction_record
from devflow.runtime.compaction_attempts import compaction_step_request, require_compaction_preparation
from devflow.runtime.compaction_preparation import CompactionPreparationService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.model_retry import ModelRetryService
from devflow.runtime.models import compaction_output_schema
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.compaction_boundary import StoppedCompactionResult
from devflow.runtime.ports.compaction_exchange import ParsedCompactionExchange
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.compaction_selection import PreparedCompactionSelection
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from devflow.runtime.ports.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.application.common.errors import IdempotencyConflict, StorageError


T = TypeVar("T")


class ActiveCompactionPreparation:
    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        if coordinator._scheduler is not runtime.scheduler:
            raise ValueError("Compactor preparation requires the original coordinator and scheduler")
        self.coordinator, self.runtime = coordinator, runtime

    def _operation(self, action: Callable[[], T]) -> T:
        try:
            return action()
        except IdempotencyConflict:
            raise
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            health = self.runtime.scheduler.health
            if health.snapshot().status != "storage_fault":
                health.storage_fault("COMPACTION_MODEL_STORAGE_FAILED")
            raise

    async def load_compaction_request(self, identity: GraphIdentity,
                                       original_request: ModelRoleRequest) -> CompactionRequest | None:
        def load(position: GraphPosition) -> CompactionRequest | None:
            runtime = self.runtime
            with runtime.database.transaction() as tx:
                runtime._request(tx, identity, original_request)
                runtime.gateway._require_open(identity)
                runtime.scheduler._admit(tx, identity)
                record = load_compaction_record(tx, identity, original_request)
                if record is None:
                    return None
                if record.boundary.position != position:
                    raise AdmissionDenied("COMPACTION_ORIGIN_CHANGED")
                runtime.sources.source_check(tx, record.basis, runtime.scheduler.clock())
                return record.request

        return await self.coordinator.at_compaction_route(
            identity, original_request, lambda position: self._operation(lambda: load(position)))

    async def prepare_compaction_step(self, identity: GraphIdentity,
                                       request: CompactionRequest) -> PreparedLogicalModel | ModelLoopLimit:
        return await self.coordinator.at_compaction_preparation(
            identity, request, lambda: self._operation(lambda: self._prepare(identity, request)))

    def _prepare(self, identity: GraphIdentity, request: CompactionRequest) -> PreparedLogicalModel | ModelLoopLimit:
        runtime = self.runtime
        with runtime.database.transaction() as tx:
            record = require_compaction_record(tx, identity, request.summary_request)
            if record.request != request:
                raise AdmissionDenied("COMPACTION_REQUEST_CHANGED")
            runtime.gateway._require_open(identity)
            runtime.sources.source_check(tx, record.basis, runtime.scheduler.clock())
            prior = runtime.gateway.logical_steps.prior(tx, identity, request.summary_request)
            if prior is not None:
                return prior
            runtime.scheduler._admit(tx, identity)
            limited = runtime.gateway.logical_steps.limit(tx, identity, request.summary_request)
            if limited is not None:
                tx.commit()
                return limited
            row = tx.execute("SELECT manifest FROM generic_context_assemblies WHERE run_id=? AND assembly_id=?",
                             (identity.run_id, request.summary_request.request_id)).fetchone()
            if row is None:
                raise StorageError("COMPACTION_MODEL_REQUEST_CORRUPT")
            manifest = decode_context_document("ContextManifest", row[0].encode())
        step = compaction_step_request(record, manifest)
        measurement = manifest["measurement"]
        return runtime.gateway.register_logical_step(identity, request.summary_request, step,
            expected_output_schema=compaction_output_schema(), basis=record.basis,
            input_token_bound=measurement["input_tokens"], counter_version=measurement["counter_version"])


@dataclass(frozen=True, slots=True)
class InspectedCompactionExchange:
    proof: StoppedCompactionResult
    exchange: ParsedCompactionExchange


class StoppedCompactionExchange:
    """Validate the original accepted exchange; no ready, replacement or memory write."""

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.active = ActiveCompactionPreparation(coordinator, runtime)
        self.runtime, self.coordinator = runtime, coordinator
        self.material = CompactionPreparationService(runtime)

    def _facts(self, proof: StoppedCompactionResult, *, transaction: SqliteUnitOfWork | None = None,
               ) -> tuple[dict[str, Any], dict[str, Any]]:
        identity, outcome = proof.position.identity, proof.outcome
        if (not isinstance(proof.preparation, PreparedLogicalModel) or outcome is None
                or outcome.kind != "accepted" or proof.position.next_nodes != ("compaction_ready",)):
            raise AdmissionDenied("COMPACTION_ACCEPTED_RESULT_REQUIRED")
        gateway = self.runtime.gateway
        with (self.runtime.database.transaction() if transaction is None else nullcontext(transaction)) as tx:
            step = gateway._read_step(tx, proof.preparation.step)
            record, preparation = require_compaction_preparation(tx, self.runtime.scheduler, identity, step)
            if record.request != proof.request or preparation != proof.preparation:
                raise AdmissionDenied("COMPACTION_REQUEST_CHANGED")
            if proof.retry_resolution is not None:
                resolution = proof.retry_resolution
                retries = ModelRetryService(gateway, self.runtime.sources)
                _, previous, facts = retries._facts(tx, identity, preparation.step, resolution.original_outcome)
                current = retries._request(proof.position, preparation.step, resolution.original_outcome)
                retries._history(tx, current, facts)
                key = resolution.decision_ref.removeprefix("retry_decision_")
                row = tx.execute("SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                                  ("model_retry:" + previous["id"], key)).fetchone()
                try:
                    if row is None or retries._prior(tx, loads(row[0])["request"], facts) != resolution:
                        raise StorageError("COMPACTION_RETRY_RECEIPT_CORRUPT")
                except (ValueError, TypeError, KeyError, AttributeError) as error:
                    raise StorageError("COMPACTION_RETRY_RECEIPT_CORRUPT") from error
            gateway._current(tx, identity, step, starting=True)
            attempt = tx.execute("SELECT * FROM model_attempts WHERE id=? AND run_id=? AND model_step_id=?",
                (outcome.attempt_id, identity.run_id, step["id"])).fetchone()
            if (attempt is None or step["status"] != "completed" or step["current_attempt_id"] is not None
                    or step["accepted_attempt_id"] != outcome.attempt_id or step["response_ref"] != outcome.response_ref
                    or attempt["status"] != "completed" or attempt["response_ref"] != outcome.response_ref
                    or attempt["local_finished_at"] is None):
                raise AdmissionDenied("COMPACTION_ACCEPTED_RESULT_REQUIRED")
            retirement = tx.execute("SELECT * FROM model_retirements WHERE id=?",
                                    (attempt["local_retirement_ref"],)).fetchone()
            if (retirement is None or (retirement["attempt_id"], retirement["execution_epoch"], retirement["worker_id"],
                    retirement["request_task_done"], retirement["provider_closed"]) != (
                    attempt["id"], identity.execution_epoch, self.runtime.scheduler.worker_id, 1, 1)
                    or (attempt["execution_epoch"], attempt["worker_id"]) != (
                        identity.execution_epoch, self.runtime.scheduler.worker_id)):
                raise AdmissionDenied("MODEL_RETIREMENT_UNVERIFIED")
            try:
                request, result = loads(attempt["request"]), loads(attempt["result"])
                gateway._validate("ModelAttemptRequest", request)
                gateway._validate("ModelAttemptResult", result, request=request)
                original = loads(step["request"])
                original["expected_step_version"] = request["step"]["expected_step_version"]
                if (canonical_bytes(original) != canonical_bytes(request["step"])
                        or (request["attempt_id"], request["attempt_no"], request["request_id"], request["execution_epoch"]) != (
                            attempt["id"], attempt["attempt_no"], attempt["request_id"], identity.execution_epoch)
                        or result["response_ref"]["artifact_id"] != outcome.response_ref
                        or not result["response_complete"] or result["status"] != "completed"):
                    raise StorageError("COMPACTION_ATTEMPT_CORRUPT")
                gateway._artifact(tx, identity.run_id, result["response_ref"])
                if result["continuation_ref"] is not None:
                    gateway._artifact(tx, identity.run_id, result["continuation_ref"]["artifact"])
            except (AdmissionDenied, ValueError, TypeError, KeyError, AttributeError) as error:
                raise StorageError("COMPACTION_ATTEMPT_CORRUPT") from error
            return request, result

    def _inspect_with(self, proof: StoppedCompactionResult,
                      prepare: Callable[[dict[str, Any], dict[str, Any], bytes, bytes, PreparedCompactionSelection], T]) -> T:
        request, result = self._facts(proof)
        runtime = self.runtime
        with runtime.database.transaction() as tx:
            record = require_compaction_record(tx, proof.position.identity, proof.request.summary_request)
        material = self.material.prepare_material(proof.position.identity, proof.request.original_request,
            unit_ids=tuple(unit.unit_id for unit in record.selection.units))
        content = runtime.sources.artifacts.read_internal(record.context.input_ref, run_id=record.basis.run_id)
        try:
            parse_compaction_input(protocol="model-attempt.v1", request=request, input_bytes=content,
                                   material=material.material, facts=material.facts)
        except ValueError as error:
            raise StorageError("COMPACTION_INPUT_CORRUPT") from error
        response = runtime.sources.artifacts.read_internal(ArtifactRef(**result["response_ref"]), run_id=record.basis.run_id)
        try:
            runtime.gateway._verify_result(request, result)
        except (AdmissionDenied, ValueError, TypeError, KeyError, AttributeError) as error:
            raise StorageError("COMPACTION_ATTEMPT_CORRUPT") from error
        prepared = prepare(request, result, content, response, material)
        if canonical_bytes(self._facts(proof)) != canonical_bytes((request, result)):
            raise AdmissionDenied("COMPACTION_RESULT_CHANGED")
        with runtime.database.transaction() as tx:
            self.material.check_material(tx, material)
        return prepared

    def _inspect(self, proof: StoppedCompactionResult) -> InspectedCompactionExchange:
        def prepare(request: dict[str, Any], result: dict[str, Any], content: bytes,
                    response: bytes, material: PreparedCompactionSelection) -> ParsedCompactionExchange:
            try:
                return parse_compaction_exchange(protocol="model-attempt.v1", request=request, result=result,
                    input_bytes=content, response_bytes=response, material=material.material, facts=material.facts)
            except CompactionExchangeError as error:
                raise AdmissionDenied("COMPACTION_RESPONSE_INVALID") from error

        return InspectedCompactionExchange(proof, self._inspect_with(proof, prepare))

    async def inspect(self, expected: GraphPosition) -> InspectedCompactionExchange:
        return await self.coordinator.at_compaction_result(expected,
            lambda proof: self.active._operation(lambda: self._inspect(proof)))
