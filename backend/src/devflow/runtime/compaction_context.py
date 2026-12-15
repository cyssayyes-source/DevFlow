"""Register complete, measured compaction input without creating a model request."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from typing import Any

from contracts.validation import loads, validate
from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.graph_documents import encode_graph_document
from devflow.agent.decisions import DecisionBasis
from devflow.context.builder import canonical_bytes
from devflow.context.builder_v2 import GenericContextBuilder
from devflow.context.compaction_instruction import compaction_instruction
from devflow.context.documents_v2 import validate_prepared_context
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.agent_runtime import AgentRuntimeService, _Meter
from devflow.runtime.compaction_preparation import CompactionPreparationService
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec, measure_dispatch
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ModelRoleRequest
from devflow.application.common.artifacts import ArtifactIntegrityError, ArtifactRef
from devflow.context.compaction_selection_port import PreparedCompactionSelection
from devflow.context.ports import CapacityPolicy, ContextUnit, PreparedContext, ToolExposureSnapshot
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import StorageError
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.application.common.time import utc_timestamp
from devflow.runtime.sources import RegisteredContext


@dataclass(frozen=True, slots=True)
class RegisteredCompactionContext:
    """Preparation receipt only; it cannot authorize a model step or a send."""

    context: RegisteredContext
    basis: DecisionBasis
    dispatch: FrozenModelDispatchSpec
    binding_sha256: str


def _message(role: str, content: bytes) -> dict[str, Any]:
    return {"message": {"role": role, "content": content.decode("utf-8"),
        "tool_calls": [], "tool_call_id": None, "tool_outcome": None},
        "provenance": {"source_model_step_id": None, "source_attempt_id": None,
            "source_input_entry_id": None, "based_input_seq": None, "context_revision": None,
            "usage_class": "process", "superseded_reason": None}, "continuation_ref": None}


class CompactionContextService:
    def __init__(self, runtime: AgentRuntimeService) -> None:
        self.runtime, self.sources = runtime, runtime.sources
        self.preparation = CompactionPreparationService(runtime)
        self.database, self.scheduler = runtime.database, runtime.scheduler

    def prepare(self, identity: GraphIdentity, request: ModelRoleRequest, *,
                unit_ids: tuple[str, ...]) -> RegisteredCompactionContext:
        """Reacquire original material and atomically bind its own measured input.

        Callers provide only the original task and source IDs. Settings derive
        from that task, tools remain empty, and no role snapshot is fabricated.
        This synchronous operation must be offloaded by an asynchronous owner.
        """
        encode_graph_document(identity)
        encode_agent_document(request)
        if (request.role not in {"planner", "actor", "evaluator", "reporter"}
                or type(unit_ids) is not tuple or not 1 <= len(unit_ids) <= 128
                or any(type(item) is not str for item in unit_ids) or len(set(unit_ids)) != len(unit_ids)):
            raise ValueError("An original task and bounded whole-unit selection are required")
        for identifier in unit_ids:
            validate("common.schema.json", identifier, "Id", version=2)
        with self.scheduler.health.lifecycle.operation():
            material = self.preparation.prepare_material(identity, request, unit_ids=unit_ids)
            return self._prepare(material)

    def _prepare(self, material: PreparedCompactionSelection) -> RegisteredCompactionContext:
        identity, request = material.original.identity, material.original.requested_role
        with self.preparation._operation():
            with self.database.transaction() as tx:
                original, count = self._current(tx, material)
            instruction_ref, exposure_ref = self._seed(material, original, count)
            acquired = self.sources.acquire(identity.run_id, instruction_ref.artifact_id,
                kind="artifact", server_now=self.scheduler.clock())
            instruction = compaction_instruction()
            if acquired.content != instruction.content or instruction_ref.sha256 != instruction.sha256:
                raise StorageError("COMPACTION_CONTEXT_CORRUPT")
            dispatch = FrozenModelDispatchSpec.create_compaction(original, exposure_ref=asdict(exposure_ref))
            value = dispatch.document()
            tools = self.sources.load_tool_material(identity.run_id, exposure_ref)
            context = {"run_id": identity.run_id, "workspace_id": material.original.workspace_id,
                "execution_epoch": identity.execution_epoch,
                "based_input_seq": material.original.basis.applied_input_seq,
                "context_revision": material.original.basis.context_revision}
            assembly_id = "compaction_" + sha256(canonical_bytes([
                asdict(identity), asdict(request), material.sha256])).hexdigest()
            units = (ContextUnit("instruction", 0, (_message("system", instruction.content),),
                                 (acquired.source.source_id,), True, 0),
                     ContextUnit("data", 1, (_message("user", material.data.content),),
                                 tuple(unit.source.source_id for unit in material.original.units), True, 0))
            prepared = GenericContextBuilder(_Meter(dispatch, tools, {}), tool_exposure_ref=asdict(exposure_ref)).build(
                assembly_id=assembly_id, context=context, model_profile=value["model_binding"]["profile"],
                role="compactor", units=units,
                sources=(acquired.source, *(unit.source for unit in material.original.units)),
                exposure=ToolExposureSnapshot(tools[exposure_ref.artifact_id], exposure_ref.sha256),
                capacity=CapacityPolicy(**value["capacity"]), server_now=self.scheduler.clock())
            self._representation(prepared, material)
            with self.database.transaction() as tx:
                self._same_current(tx, material, original, count)
                existing = self._existing(tx, material, prepared, dispatch, instruction_ref)
            if existing is not None:
                self._read_original(existing, prepared)
                with self.database.transaction() as tx:
                    self._same_current(tx, material, original, count)
                    if self._existing(tx, material, prepared, dispatch, instruction_ref) != existing:
                        raise StorageError("COMPACTION_CONTEXT_CORRUPT")
                return existing
            publication = self.sources.prepare_context(identity.run_id, prepared, dispatch=dispatch)
            with self.database.transaction() as tx:
                self._same_current(tx, material, original, count)
                checked, _, _, _ = self.sources._validate_publication(tx, identity, publication, self.scheduler.clock())
                self._representation(checked.prepared, material)
                existing = self._existing(tx, material, prepared, dispatch, instruction_ref)
                if existing is None:
                    registered = self.sources._store_context(tx, identity, checked, self.scheduler.clock())
                    binding = self._binding(material, registered, dispatch, instruction_ref)
                    encoded = canonical_bytes(binding)
                    tx.execute("INSERT INTO compaction_contexts VALUES(?,?,?,?,?,?,?,?)", (
                        assembly_id, identity.run_id, request.request_id, material.original.basis.sources.assembly_id,
                        instruction_ref.artifact_id, encoded.decode(), sha256(encoded).hexdigest(), utc_timestamp(self.scheduler.clock())))
                    existing = RegisteredCompactionContext(registered, replace(material.original.basis, sources=registered.guard),
                                                          dispatch, sha256(encoded).hexdigest())
                self.scheduler.require_ready()
                tx.commit()
            # A competing caller may have committed different artifact IDs for
            # identical bytes. Return only the original committed publication.
            self._read_original(existing, prepared)
            with self.database.transaction() as tx:
                self._same_current(tx, material, original, count)
                if self._existing(tx, material, prepared, dispatch, instruction_ref) != existing:
                    raise StorageError("COMPACTION_CONTEXT_CORRUPT")
            return existing

    def _current(self, tx: SqliteUnitOfWork, material: PreparedCompactionSelection) -> tuple[FrozenModelDispatchSpec, int]:
        self.preparation.check_material(tx, material)
        _, spec, _, count = self.preparation._original(tx, material.original.identity, material.original.requested_role)
        row = tx.execute("SELECT dispatch_spec FROM generic_context_assemblies WHERE assembly_id=? AND run_id=?",
            (material.original.basis.sources.assembly_id, material.original.identity.run_id)).fetchone()
        if row is None or row[0].encode() != spec.content:
            raise StorageError("COMPACTION_CONTEXT_CORRUPT")
        maximum = read_run_limits(tx, material.original.identity.run_id).max_loops
        if maximum is not None and count >= maximum:
            raise AdmissionDenied("COMPACTION_LOOP_LIMIT")
        return spec, count

    def _same_current(self, tx: SqliteUnitOfWork, material: PreparedCompactionSelection,
                      original: FrozenModelDispatchSpec, count: int) -> None:
        if self._current(tx, material) != (original, count):
            raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")

    def _seed(self, material: PreparedCompactionSelection, original: FrozenModelDispatchSpec,
              count: int) -> tuple[ArtifactRef, ArtifactRef]:
        identity, request = material.original.identity, material.original.requested_role
        instruction = compaction_instruction()
        command = {"material_sha256": material.sha256, "original_dispatch_sha256": original.sha256,
                   "instruction": FrozenModelDispatchSpec._compaction_instruction()}
        scope = "compaction_context_seed:" + identity.run_id
        with self.database.transaction() as tx:
            self._same_current(tx, material, original, count)
            prior = tx.find_receipt(scope, request.request_id, command)
        if prior is None:
            raw = self.sources.writer.publish_raw(identity.run_id, instruction.content)
            self.sources._published(raw, identity.run_id, instruction.content)
            exposure = self.sources.prepare_exposure(identity.run_id,
                model_profile=original.document()["model_binding"]["profile"], role="compactor", tools=())
            with self.database.transaction() as tx:
                self._same_current(tx, material, original, count)
                prior = tx.find_receipt(scope, request.request_id, command)
                if prior is None:
                    self.sources.registry.register(tx, raw, kind="context_instruction", created_at=utc_timestamp(self.scheduler.clock()))
                    registered = self.sources.register_exposure(tx, identity, exposure, server_now=self.scheduler.clock())
                    body = {"instruction_ref": asdict(raw.reference), "exposure_ref": asdict(registered.reference)}
                    tx.store_receipt(scope, request.request_id, command, 201, body, utc_timestamp(self.scheduler.clock()))
                tx.commit()
        with self.database.transaction() as tx:
            self._same_current(tx, material, original, count)
            prior = tx.find_receipt(scope, request.request_id, command)
            if prior is None or prior.response_status != 201 or set(prior.response_body) != {"instruction_ref", "exposure_ref"}:
                raise StorageError("COMPACTION_CONTEXT_CORRUPT")
            refs = tuple(ArtifactRef(**prior.response_body[name]) for name in ("instruction_ref", "exposure_ref"))
            for ref in refs:
                if self.sources._reference(tx, ref.artifact_id, identity.run_id, "restricted_raw") != ref:
                    raise StorageError("COMPACTION_CONTEXT_CORRUPT")
            if refs[0].sha256 != instruction.sha256 or refs[0].size_bytes != len(instruction.content):
                raise StorageError("COMPACTION_CONTEXT_CORRUPT")
            exposed = self.sources._exposure(tx, self.sources._run(tx, identity.run_id), asdict(refs[1]))
            if exposed["role"] != "compactor" or exposed["entries"]:
                raise StorageError("COMPACTION_CONTEXT_CORRUPT")
            return refs[0], refs[1]

    @staticmethod
    def _representation(prepared: PreparedContext, material: PreparedCompactionSelection) -> None:
        validate_prepared_context(prepared)
        bundle, manifest = loads(prepared.input_bytes), loads(prepared.manifest_bytes)
        expected = [_message("system", compaction_instruction().content), _message("user", material.data.content)]
        if (bundle["role"] != "compactor" or bundle["messages"] != expected
                or len(manifest["units"]) != 2
                or any(not unit["mandatory"] or not unit["selected"] for unit in manifest["units"])
                or loads(prepared.exposure.document_bytes)["entries"]):
            raise StorageError("COMPACTION_CONTEXT_CORRUPT")

    @staticmethod
    def _binding(material: PreparedCompactionSelection, registered: RegisteredContext,
                 dispatch: FrozenModelDispatchSpec, instruction: ArtifactRef) -> dict[str, Any]:
        return {"format": "devflow.compaction-context.v1", "original": asdict(material.original),
            "selection_sha256": material.selection_sha256, "material_sha256": material.sha256,
            "data_sha256": material.data.sha256, "facts_sha256": material.data.facts_sha256,
            "instruction": dispatch.document()["instruction_binding"], "instruction_ref": asdict(instruction),
            "context": asdict(registered), "dispatch_sha256": dispatch.sha256}

    def _existing(self, tx: SqliteUnitOfWork, material: PreparedCompactionSelection, prepared: PreparedContext,
                  dispatch: FrozenModelDispatchSpec, instruction: ArtifactRef) -> RegisteredCompactionContext | None:
        identity, request = material.original.identity, material.original.requested_role
        row = tx.execute("SELECT * FROM compaction_contexts WHERE run_id=? AND task_request_id=?",
                         (identity.run_id, request.request_id)).fetchone()
        assembly = tx.execute("SELECT * FROM generic_context_assemblies WHERE assembly_id=?",
                              (prepared.source_guard.assembly_id,)).fetchone()
        if row is None and assembly is None:
            return None
        if row is None or assembly is None:
            raise StorageError("COMPACTION_CONTEXT_CORRUPT")
        registered = self.sources._registered(tx, assembly)
        binding = canonical_bytes(self._binding(material, registered, dispatch, instruction))
        if (row["assembly_id"] != prepared.source_guard.assembly_id
                or row["task_context_id"] != material.original.basis.sources.assembly_id
                or row["instruction_ref"] != instruction.artifact_id
                or row["binding"].encode() != binding or row["binding_hash"] != sha256(binding).hexdigest()
                or registered.guard != prepared.source_guard or registered.run_id != identity.run_id
                or assembly["identity"] != canonical_bytes(asdict(identity)).decode()
                or assembly["context"] != canonical_bytes(loads(prepared.input_bytes)["context"]).decode()
                or assembly["manifest"].encode() != prepared.manifest_bytes
                or assembly["dispatch_spec"].encode() != dispatch.content or assembly["dispatch_hash"] != dispatch.sha256):
            raise StorageError("COMPACTION_CONTEXT_CORRUPT")
        self.sources._dispatch_facts(tx, self.sources._run(tx, identity.run_id), dispatch)
        return RegisteredCompactionContext(registered, replace(material.original.basis, sources=registered.guard),
                                          dispatch, sha256(binding).hexdigest())

    def _read_original(self, result: RegisteredCompactionContext, prepared: PreparedContext) -> None:
        registered = result.context
        for reference, expected in zip((registered.input_ref, registered.manifest_ref, registered.assembly_ref,
                                       registered.exposure_ref),
                                      (prepared.input_bytes, prepared.manifest_bytes, prepared.assembly_bytes,
                                       prepared.exposure.document_bytes), strict=True):
            raw = self.sources.artifacts.read_internal(reference, run_id=registered.run_id)
            if raw != expected or sha256(raw).hexdigest() != reference.sha256 or len(raw) != reference.size_bytes:
                raise ArtifactIntegrityError("Compaction context differs from its original registration")
        material = self.sources.load_tool_material(registered.run_id, registered.exposure_ref)
        if measure_dispatch(result.dispatch, loads(prepared.input_bytes), material) != prepared.measurement:
            raise StorageError("COMPACTION_CONTEXT_CORRUPT")
