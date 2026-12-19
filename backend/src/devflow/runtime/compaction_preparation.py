"""Register original task context before any compaction or task step is counted."""

from __future__ import annotations
from devflow.infrastructure.sqlite.repositories import compaction, model_steps
from devflow.application.common.errors import ArtifactError

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace

from devflow.agent.documents.agent import encode_agent_document
from devflow.agent.documents.graph import encode_graph_document
from devflow.context.builder import ContextError
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_selection import CompactionSelectionService
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ModelRoleRequest
from devflow.application.common.artifacts import ArtifactRef
from devflow.agent.state.ports import GraphIdentity
from devflow.agent.state.logical_model import ModelLoopLimit
from devflow.context.compaction_selection_port import LoadedCompactionSelection, PreparedCompactionSelection
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.runtime.sources import RegisteredContext
from devflow.application.context.compaction_material import MATERIAL_CORRUPT, bind_material, material_receipt


class CompactionPreparationService:
    """Use the original context producer at a settled business boundary.

    This stage does not reserve a loop or send a request. A future versioned
    graph must stop after its role request and before ordinary model preparation.
    Existing graphs/profiles do not invoke this service.
    """

    def __init__(self, runtime: AgentRuntimeService) -> None:
        self.runtime = runtime
        self.scheduler, self.database = runtime.scheduler, runtime.database
        self.selections = CompactionSelectionService(runtime.scheduler, runtime.sources)

    def require_original(self, tx: SqliteUnitOfWork, identity: GraphIdentity, request: ModelRoleRequest,
                  ) -> tuple[sqlite3.Row, FrozenModelDispatchSpec, ArtifactRef, int]:
        self.selections._scope(tx, identity, request)
        original = self.runtime.require_role_request(tx, identity, request)
        spec, instruction = self.runtime._settings(tx, identity, request.role)
        if model_steps.has_request(tx, identity.run_id, request.request_id):
            raise AdmissionDenied("COMPACTION_MODEL_ALREADY_PREPARED")
        self.runtime.gateway.require_open(identity)
        run = self.runtime.sources.require_source_run(tx, identity.run_id)
        self.runtime.sources._dispatch_facts(tx, run, spec)
        state = self.runtime.sources._state(tx, identity, request.request_id, request.role,
                                           original["plan_step_id"], self.scheduler.clock())
        if (state["based_input_seq"], state["context_revision"]) != (
                original["based_input_seq"], original["context_revision"]):
            raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
        count = model_steps.count_for_run(tx, identity.run_id)
        return original, spec, instruction, count

    def prepare_original_context(self, identity: GraphIdentity, request: ModelRoleRequest,
                                 ) -> RegisteredContext | ModelLoopLimit:
        """Prepare immutable task input once, without prematurely counting its step.

        An already prepared model input is never replaced. At the actual logical
        limit, reuse the original typed limit receipt before creating any context.
        """
        encode_graph_document(identity)
        encode_agent_document(request)
        if request.role not in {"planner", "actor", "evaluator", "reporter"}:
            raise ValueError("An original task role is required")
        with self.operation():
            return self._prepare(identity, request)

    @contextmanager
    def operation(self) -> Iterator[None]:
        with self.scheduler.health.lifecycle.operation():
            try:
                yield
            except AdmissionDenied as error:
                if error.code in {"CONTEXT_REGISTRATION_CORRUPT", "CONTEXT_MESSAGE_CORRUPT", "CONTEXT_SOURCE_CORRUPT"}:
                    self._fault()
                    raise StorageError("COMPACTION_CONTEXT_CORRUPT") from error
                raise
            except IdempotencyConflict:
                raise
            except ContextError:
                raise
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
                self._fault()
                raise StorageError("COMPACTION_CONTEXT_CORRUPT") from error
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                self._fault()
                raise

    def _fault(self) -> None:
        if self.scheduler.health.snapshot().status != "storage_fault":
            self.scheduler.health.storage_fault("COMPACTION_PREPARATION_STORAGE_FAILED")

    def _prepare(self, identity: GraphIdentity, request: ModelRoleRequest) -> RegisteredContext | ModelLoopLimit:
        with self.database.transaction() as tx:
            original, spec, instruction, count = self.require_original(tx, identity, request)
            if read_run_limits(tx, identity.run_id).max_loops is not None:
                prior = self.runtime.gateway.logical_steps.prior(tx, identity, request)
                if prior is not None:
                    if not isinstance(prior, ModelLoopLimit):
                        raise StorageError("COMPACTION_CONTEXT_CORRUPT")
                    return prior
                limited = self.runtime.gateway.logical_steps.limit(tx, identity, request)
                if limited is not None:
                    tx.commit()
                    return limited
            exists = compaction.context_assembly(tx, identity.run_id, request.request_id) is not None
        if not exists:
            self.runtime._build(identity, original, spec, instruction)
        with self.database.transaction() as tx:
            current, current_spec, current_instruction, current_count = self.require_original(tx, identity, request)
            if (tuple(current) != tuple(original) or current_spec != spec or current_instruction != instruction
                    or current_count != count):
                raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
            row = compaction.context_assembly(tx, identity.run_id, request.request_id)
            if row is None or row["dispatch_spec"].encode() != spec.content:
                raise StorageError("COMPACTION_CONTEXT_CORRUPT")
            basis = self.runtime.sources.basis_for(tx, request.request_id, identity)
            self.runtime.sources.source_check(tx, basis, self.scheduler.clock())
            result = self.runtime.sources._registered(tx, row)
            self.scheduler.require_ready()
            return result

    def prepare_material(self, identity: GraphIdentity, request: ModelRoleRequest, *,
                         unit_ids: tuple[str, ...]) -> PreparedCompactionSelection:
        """Bind B's whole-source material to the original A receipt and terminal facts.

        No excerpt, origin status or caller-supplied text is accepted. Oversized
        material is refused by the existing complete-data codec, never clipped.
        The result remains subject to future ready/adopted checks.
        """
        with self.scheduler.health.lifecycle.operation():
            return self._material(identity, request, unit_ids)

    def _material(self, identity: GraphIdentity, request: ModelRoleRequest,
                  unit_ids: tuple[str, ...]) -> PreparedCompactionSelection:
        loaded = self.selections.select(identity, request, unit_ids=unit_ids)
        result = self.bind_material(loaded)
        receipt = material_receipt(result)
        with self.operation(), self.database.transaction() as tx:
            self.selections.check_current(tx, loaded)
            receipt.register(tx, self.scheduler.clock())
            self.scheduler.require_ready()
            tx.commit()
        return replace(result, sha256=receipt.digest)

    def bind_material(self, loaded: LoadedCompactionSelection) -> PreparedCompactionSelection:
        return bind_material(loaded, server_now=self.scheduler.clock())

    def check_material(self, tx: SqliteUnitOfWork, result: PreparedCompactionSelection) -> None:
        self.selections.check_current(tx, LoadedCompactionSelection(result.original, result.selection_sha256, ()))
        receipt = material_receipt(result)
        receipt.verify(tx)
        if receipt.digest != result.sha256:
            raise StorageError(MATERIAL_CORRUPT)
