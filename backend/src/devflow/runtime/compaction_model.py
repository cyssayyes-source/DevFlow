"""Original active compactor preparation; physical model sending remains closed."""

from dataclasses import asdict
import sqlite3
from typing import Callable, TypeVar

from devflow.context.documents_v2 import decode_context_document
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_records import load_compaction_record, require_compaction_record
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import compaction_output_schema
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.runtime.ports.artifacts import ArtifactError
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from devflow.runtime.ports.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.runtime.ports.storage import IdempotencyConflict, StorageError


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
        value, registered = record.dispatch.document(), record.context
        step = {"contract_version": "model.v2", "context": manifest["context"],
            "model_profile": value["model_binding"]["profile"], "role": "compactor",
            "tool_catalog": value["tool_catalog"], "tool_exposure_ref": value["tool_exposure_ref"],
            "tool_exposure_digest": value["tool_exposure_ref"]["sha256"],
            "model_step_id": request.summary_request.request_id, "expected_step_version": 1,
            "input_ref": asdict(registered.input_ref), "input_hash": registered.input_ref.sha256,
            "max_output_tokens": value["max_output_tokens"], "timeout_seconds": value["timeout_seconds"]}
        measurement = manifest["measurement"]
        return runtime.gateway.register_logical_step(identity, request.summary_request, step,
            expected_output_schema=compaction_output_schema(), basis=record.basis,
            input_token_bound=measurement["input_tokens"], counter_version=measurement["counter_version"])
