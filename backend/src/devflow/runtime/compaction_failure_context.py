"""Recheck failed-summary fallback bytes and current sources without dispatch."""

from dataclasses import asdict, dataclass
from hashlib import sha256

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_input import parse_compaction_input
from devflow.context.documents_v2 import validate_prepared_context
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_fallback_context import FallbackContextVerifier
from devflow.runtime.compaction_fallback_records import (
    RegisteredCompactionFallback, load_fallback_record, load_original_fallback, original_binding,
)
from devflow.runtime.compaction_records import CompactionRecord, require_compaction_record
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec, _PreparationPorts, _provider, measure_dispatch
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ModelRoleRequest
from devflow.application.common.artifacts import ArtifactRef
from devflow.context.ports import PreparedContext
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import StorageError


_CORRUPT = "COMPACTION_FAILURE_CONTEXT_CORRUPT"


@dataclass(frozen=True, slots=True)
class InspectedFailureFallbackContext:
    """Current original bytes, not a graph position, preparation or send grant."""

    decision: RegisteredCompactionFallback
    compaction: CompactionRecord
    dispatch: FrozenModelDispatchSpec
    context: PreparedContext
    evidence_bytes: bytes


class FailureFallbackContextVerifier:
    """Read within a separately retained route/preparation/dispatch worker.

    Historical retirement belongs to the failed summary. This reader does not
    require every later ordinary attempt to have retired: the caller must prove
    its own active leaf and apply the ordinary reservation/send fences.
    """

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.original = FallbackContextVerifier(coordinator, runtime)
        self.runtime, self.sources, self.database = runtime, runtime.sources, runtime.database

    def _current(self, tx: SqliteUnitOfWork, decision: RegisteredCompactionFallback,
                 ) -> tuple[CompactionRecord, FrozenModelDispatchSpec]:
        proof, identity = decision.result, decision.result.position.identity
        if decision.disposition != "summary_failed" or decision.evidence_ref is None:
            raise AdmissionDenied("COMPACTION_FAILURE_FALLBACK_REQUIRED")
        self.runtime.gateway.require_open(identity)
        self.runtime.scheduler.admit(tx, identity)
        registered = load_fallback_record(tx, identity, proof.request.summary_request)
        if registered is None or canonical_bytes(asdict(registered) | {"binding": registered.binding.decode()}) != (
                canonical_bytes(asdict(decision) | {"binding": decision.binding.decode()})):
            raise StorageError(_CORRUPT)
        record = require_compaction_record(tx, identity, proof.request.summary_request)
        self.original.inspector.material.selections._check_registered_sources(
            tx, record.selection, self.runtime.scheduler.clock())
        self.sources.source_check(tx, record.original_basis, self.runtime.scheduler.clock())
        self.sources.source_check(tx, record.basis, self.runtime.scheduler.clock())
        self.runtime.require_role_request(tx, identity, proof.request.original_request)
        spec, _ = self.runtime._settings(tx, identity, proof.request.original_request.role)
        if original_binding(tx, record)["dispatch_sha256"] != spec.sha256:
            raise StorageError(_CORRUPT)
        return record, spec

    def check_current(self, tx: SqliteUnitOfWork, inspected: InspectedFailureFallbackContext) -> None:
        """Recheck in a caller's own transaction; no graph authority is inferred."""
        decision, context, selection = inspected.decision, inspected.context, inspected.compaction.selection
        if decision.evidence_ref is None:
            raise StorageError(_CORRUPT)
        for content, reference in (
            (context.input_bytes, selection.input_ref), (context.manifest_bytes, selection.manifest_ref),
            (context.assembly_bytes, selection.assembly_ref),
            (context.exposure.document_bytes, selection.exposure_ref),
            (inspected.evidence_bytes, decision.evidence_ref),
        ):
            if len(content) != reference.size_bytes or sha256(content).hexdigest() != reference.sha256:
                raise StorageError(_CORRUPT)
        validate_prepared_context(context)
        if (canonical_bytes(loads(decision.binding)["evidence"]) != inspected.evidence_bytes
                or self._current(tx, decision) != (inspected.compaction, inspected.dispatch)):
            raise StorageError(_CORRUPT)
        FallbackContextVerifier._capacity(inspected.dispatch, context, context.measurement)
        run = self.sources.require_source_run(tx, selection.identity.run_id)
        self.sources.verify_source_units(tx, run,
            loads(context.manifest_bytes), loads(context.input_bytes), self.runtime.scheduler.clock())

    def _inspect(self, identity: GraphIdentity, request: ModelRoleRequest) -> InspectedFailureFallbackContext:
        with self.database.transaction() as tx:
            self.runtime.gateway.require_open(identity)
            self.runtime.scheduler.admit(tx, identity)
            decision = load_original_fallback(tx, identity, request)
            if decision is None:
                raise AdmissionDenied("COMPACTION_FAILURE_FALLBACK_REQUIRED")
            record, spec = self._current(tx, decision)
        assert decision.evidence_ref is not None
        evidence_bytes = self.original._read(identity, decision.evidence_ref)
        evidence = loads(evidence_bytes)
        if canonical_bytes(loads(decision.binding)["evidence"]) != evidence_bytes:
            raise StorageError(_CORRUPT)
        material = self.original._material(record)
        if (material.original != record.selection or material.sha256 != evidence["material_sha256"]
                or material.data.facts_sha256 != evidence["facts_sha256"]):
            raise StorageError(_CORRUPT)
        summary_input = self.original._read(identity, record.context.input_ref)
        try:
            parse_compaction_input(protocol="model-attempt.v1", request=evidence["facts"]["request"],
                input_bytes=summary_input, material=material.material, facts=material.facts)
        except ValueError as error:
            raise StorageError("COMPACTION_INPUT_CORRUPT") from error
        if evidence["response_ref"] is not None:
            self.original._read(identity, ArtifactRef(**evidence["response_ref"]))
        context = self.original.replacement._original_selection(record.selection)
        inspected = InspectedFailureFallbackContext(decision, record, spec, context, evidence_bytes)
        with self.database.transaction() as tx:
            self.check_current(tx, inspected)
        bundle = loads(context.input_bytes)
        tools, replay = self.sources.load_model_material(identity.run_id, bundle,
                                                         server_now=self.runtime.scheduler.clock())
        provider = _provider(spec, tools, artifacts=_PreparationPorts(), credentials=_PreparationPorts())
        measurement = measure_dispatch(spec, bundle, tools, provider=provider, replay_artifacts=replay)
        FallbackContextVerifier._capacity(spec, context, measurement)
        with self.database.transaction() as tx:
            self.check_current(tx, inspected)
        return inspected

    def inspect(self, identity: GraphIdentity, request: ModelRoleRequest) -> InspectedFailureFallbackContext:
        with self.original.inspector.material.operation():
            return self._inspect(identity, request)
