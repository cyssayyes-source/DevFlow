"""Register original task context before any compaction or task step is counted."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, replace
from hashlib import sha256
from typing import Any, Literal, cast

from contracts.validation import loads
from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.graph_documents import encode_graph_document
from devflow.context.builder import ContextError, canonical_bytes
from devflow.context.compaction_formal import prepare_formal_result_fact
from devflow.context.compaction_input import prepare_compaction_data
from devflow.context.compaction_sources import prepare_compaction_sources
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.memory.short_term_context import historical_guard
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_selection import CompactionSelectionService
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ModelRoleRequest
from devflow.application.common.artifacts import ArtifactRef
from devflow.agent.state.ports import GraphIdentity
from devflow.agent.state.logical_model import ModelLoopLimit
from devflow.context.compaction_selection_port import LoadedCompactionSelection, PreparedCompactionSelection
from devflow.context.compaction_source_ports import SourceExcerpt
from devflow.context.historical import HistoricalRunResult
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.runtime.sources import RegisteredContext
from devflow.application.common.time import utc_timestamp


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

    def _original(self, tx: SqliteUnitOfWork, identity: GraphIdentity, request: ModelRoleRequest,
                  ) -> tuple[sqlite3.Row, FrozenModelDispatchSpec, ArtifactRef, int]:
        self.selections._scope(tx, identity, request)
        original = self.runtime._request(tx, identity, request)
        spec, instruction = self.runtime._settings(tx, identity, request.role)
        if tx.execute("SELECT 1 FROM model_steps WHERE run_id=? AND request_id=?",
                      (identity.run_id, request.request_id)).fetchone():
            raise AdmissionDenied("COMPACTION_MODEL_ALREADY_PREPARED")
        self.runtime.gateway._require_open(identity)
        run = self.runtime.sources._run(tx, identity.run_id)
        self.runtime.sources._dispatch_facts(tx, run, spec)
        state = self.runtime.sources._state(tx, identity, request.request_id, request.role,
                                           original["plan_step_id"], self.scheduler.clock())
        if (state["based_input_seq"], state["context_revision"]) != (
                original["based_input_seq"], original["context_revision"]):
            raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
        count = tx.execute("SELECT count(*) FROM model_steps WHERE run_id=?", (identity.run_id,)).fetchone()[0]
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
        with self._operation():
            return self._prepare(identity, request)

    @contextmanager
    def _operation(self) -> Iterator[None]:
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
            original, spec, instruction, count = self._original(tx, identity, request)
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
            exists = tx.execute("SELECT 1 FROM generic_context_assemblies WHERE assembly_id=? AND run_id=?",
                                (request.request_id, identity.run_id)).fetchone() is not None
        if not exists:
            self.runtime._build(identity, original, spec, instruction)
        with self.database.transaction() as tx:
            current, current_spec, current_instruction, current_count = self._original(tx, identity, request)
            if (tuple(current) != tuple(original) or current_spec != spec or current_instruction != instruction
                    or current_count != count):
                raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
            row = tx.execute("SELECT * FROM generic_context_assemblies WHERE assembly_id=? AND run_id=?",
                             (request.request_id, identity.run_id)).fetchone()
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
        result = self._bind_material(loaded)
        command, response, digest = self._material_receipt(result)
        with self._operation(), self.database.transaction() as tx:
            self.selections.check_current(tx, loaded)
            known = tx.find_receipt("compaction_material:" + identity.run_id, request.request_id, command)
            if known is None:
                tx.store_receipt("compaction_material:" + identity.run_id, request.request_id, command,
                                 201, response, utc_timestamp(self.scheduler.clock()))
            elif known.response_status != 201 or canonical_bytes(known.response_body) != canonical_bytes(response):
                raise StorageError("COMPACTION_MATERIAL_CORRUPT")
            self.scheduler.require_ready()
            tx.commit()
        return replace(result, sha256=digest)

    def _bind_material(self, loaded: LoadedCompactionSelection) -> PreparedCompactionSelection:
        """Build deterministic bytes; the caller separately verifies source authority."""
        selection = loaded.selection
        identity = selection.identity
        context = {"run_id": identity.run_id, "workspace_id": selection.workspace_id,
                   "execution_epoch": identity.execution_epoch,
                   "based_input_seq": selection.basis.applied_input_seq,
                   "context_revision": selection.basis.context_revision}
        guard = historical_guard(selection)
        material = prepare_compaction_sources(source_guard=guard, context=context, current_sources=guard.sources,
            originals=tuple(replace(original, kind="formal_result") for original in loaded.originals),
            excerpts=tuple(SourceExcerpt(unit.unit_id, unit.source.source_id, 0, unit.size_bytes)
                           for unit in selection.units), server_now=self.scheduler.clock())
        facts = tuple(prepare_formal_result_fact(material=material, context=context,
            result=HistoricalRunResult(unit.origin_run_id,
                cast(Literal["succeeded", "failed", "cancelled"], unit.origin_status),
                unit.message_id, unit.message_id, unit.message_version, unit.source.sha256,
                selection.session_id, selection.workspace_id, unit.source, original.original.decode("utf-8")))
            for unit, original in zip(selection.units, loaded.originals, strict=True))
        data = prepare_compaction_data(material=material, context=context, facts=facts)
        return PreparedCompactionSelection(selection, loaded.sha256, material, facts, data, "")

    @staticmethod
    def _material_receipt(result: PreparedCompactionSelection) -> tuple[dict[str, Any], dict[str, Any], str]:
        selection, material, data, facts = result.original, result.material, result.data, result.facts
        binding = {"format": "devflow.compaction-material-binding.v1", "selection_sha256": result.selection_sha256,
                   "material_sha256": material.material_sha256,
                   "data": {"sha256": data.sha256, "size_bytes": len(data.content),
                            "context_sha256": data.context_sha256, "material_sha256": data.material_sha256,
                            "facts_sha256": data.facts_sha256},
                   "facts": [{"source_id": fact.source_id, "kind": fact.kind, "reference": asdict(fact.reference),
                              "size_bytes": len(fact.content)} for fact in facts]}
        digest = sha256(canonical_bytes(binding)).hexdigest()
        command = {"selection_id": selection.selection_id, "selection_sha256": result.selection_sha256,
                   "format": binding["format"]}
        response = loads(canonical_bytes({"sha256": digest, **binding}))
        return command, response, digest

    def check_material(self, tx: SqliteUnitOfWork, result: PreparedCompactionSelection) -> None:
        from devflow.context.compaction_selection_port import LoadedCompactionSelection
        self.selections.check_current(tx, LoadedCompactionSelection(result.original, result.selection_sha256, ()))
        command, response, digest = self._material_receipt(result)
        prior = tx.find_receipt("compaction_material:" + result.original.identity.run_id,
                                result.original.requested_role.request_id, command)
        if (digest != result.sha256 or prior is None or prior.response_status != 201
                or canonical_bytes(prior.response_body) != canonical_bytes(response)):
            raise StorageError("COMPACTION_MATERIAL_CORRUPT")
