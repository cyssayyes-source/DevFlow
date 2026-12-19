"""Verify a registered fallback without selecting, publishing or counting again."""

from dataclasses import replace
from hashlib import sha256
from contracts.validation import loads
from devflow.infrastructure.sqlite.repositories import model_steps
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_candidate import CompactionCandidateError, prepare_compaction_candidate
from devflow.context.compaction_input import parse_compaction_input
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_candidate_rejection import RejectedCompactionCandidate
from devflow.runtime.compaction_fallback import CompactionFallbackService
from devflow.runtime.compaction_fallback_records import (
    CORRUPT, RegisteredCompactionFallback, load_fallback_record, original_binding,
)
from devflow.runtime.compaction_ready import _Prepared
from devflow.runtime.compaction_records import CompactionRecord, require_compaction_record
from devflow.application.context.compaction import selection_command
from devflow.application.context.compaction_material import material_receipt
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec, _PreparationPorts, _provider, measure_dispatch
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError, ArtifactRef
from devflow.context.compaction_selection_port import LoadedCompactionSelection, PreparedCompactionSelection
from devflow.context.compaction_source_ports import CompactionLeafSource
from devflow.context.ports import InputMeasurement, PreparedContext
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import IdempotencyConflict, StorageError


class FallbackContextVerifier:
    """Read original evidence under a separately retained active route proof."""

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.fallback = CompactionFallbackService(coordinator, runtime)
        self.replacement, self.ready = self.fallback.replacement, self.fallback.ready
        self.inspector = self.ready.inspector
        self.runtime, self.sources, self.database = runtime, runtime.sources, runtime.database

    def _read(self, identity: GraphIdentity, reference: ArtifactRef) -> bytes:
        content = self.sources.artifacts.read_internal(reference, run_id=identity.run_id)
        if len(content) != reference.size_bytes or sha256(content).hexdigest() != reference.sha256:
            raise ArtifactIntegrityError("Fallback evidence differs from its original registration")
        return content

    def _current(self, tx: SqliteUnitOfWork, original: RegisteredCompactionFallback, *, allow_prepared: bool = False
                 ) -> tuple[CompactionRecord, FrozenModelDispatchSpec]:
        proof, identity = original.result, original.result.position.identity
        self.ready.require_open(identity)
        self.runtime.scheduler.admit(tx, identity)
        if load_fallback_record(tx, identity, proof.request.summary_request) != original:
            raise StorageError(CORRUPT)
        record = require_compaction_record(tx, identity, proof.request.summary_request)
        self.inspector.require_accepted_exchange(tx, proof)
        self.inspector.material.selections._check_registered_sources(tx, record.selection, self.runtime.scheduler.clock())
        self.sources.source_check(tx, record.original_basis, self.runtime.scheduler.clock())
        self.sources.source_check(tx, record.basis, self.runtime.scheduler.clock())
        self.runtime.require_role_request(tx, identity, proof.request.original_request)
        spec, _ = self.runtime._settings(tx, identity, proof.request.original_request.role)
        if original_binding(tx, record)["dispatch_sha256"] != spec.sha256:
            raise StorageError(CORRUPT)
        if not allow_prepared and model_steps.has_request(tx, identity.run_id, proof.request.original_request.request_id):
            raise AdmissionDenied("COMPACTION_MODEL_ALREADY_PREPARED")
        return record, spec

    def _material(self, record: CompactionRecord) -> PreparedCompactionSelection:
        selection, service = record.selection, self.inspector.material
        identity, request = selection.identity, selection.requested_role
        units = tuple(unit.unit_id for unit in selection.units)
        with self.database.transaction() as tx:
            run = self.sources.require_source_run(tx, identity.run_id)
            current, _, acquired = service.selections._source_snapshot(tx, run,
                identity, request, units, selection_command(identity, request, units), self.runtime.scheduler.clock())
            if current != selection:
                raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
        originals = []
        for unit, source in zip(selection.units, acquired, strict=True):
            content = source.content if unit.original_ref is None else self.sources.artifacts.read_internal(
                unit.original_ref, run_id=unit.origin_run_id)
            if len(content) != unit.size_bytes or sha256(content).hexdigest() != unit.source.sha256:
                raise ArtifactIntegrityError("Fallback formal source differs from its original registration")
            expected = self.sources.prepare_unit(replace(source, content=content), unit_id=unit.unit_id,
                ordinal=unit.ordinal, server_now=self.runtime.scheduler.clock())
            if sha256(canonical_bytes(expected.messages)).hexdigest() != unit.unit_sha256:
                raise StorageError(CORRUPT)
            originals.append(CompactionLeafSource(unit.source.source_id, "message", content))
        material = service.bind_material(LoadedCompactionSelection(selection, record.selection_sha256, tuple(originals)))
        receipt = material_receipt(material)
        with self.database.transaction() as tx:
            service.selections._check_registered_sources(tx, selection, self.runtime.scheduler.clock())
            try:
                receipt.verify(tx, error_code=CORRUPT)
            except IdempotencyConflict as error:
                raise StorageError(CORRUPT) from error
        return replace(material, sha256=receipt.digest)

    @staticmethod
    def _capacity(spec: FrozenModelDispatchSpec, original: PreparedContext, measurement: InputMeasurement) -> None:
        if measurement != original.measurement:
            raise StorageError("COMPACTION_MEASUREMENT_CHANGED")
        capacity = spec.document()["capacity"]
        if loads(original.manifest_bytes)["capacity"] != capacity:
            raise StorageError(CORRUPT)
        budget = min(capacity["input_limit_tokens"],
                     capacity["context_tokens"] - capacity["max_output_tokens"] - capacity["margin_tokens"])
        if (budget <= 0 or measurement.input_tokens > budget or measurement.request_bytes > capacity["max_request_bytes"]
                or len(loads(original.input_bytes)["messages"]) > capacity["max_messages"]):
            raise AdmissionDenied("COMPACTION_ORIGINAL_CAPACITY_EXCEEDED")

    def _verify(self, decision: RegisteredCompactionFallback, *, allow_prepared: bool = False) -> None:
        proof, identity = decision.result, decision.result.position.identity
        with self.database.transaction() as tx:
            record, spec = self._current(tx, decision, allow_prepared=allow_prepared)
            request, result = self.inspector.require_accepted_exchange(tx, proof)
        original = self.replacement._original_selection(record.selection)
        material = self._material(record)
        content = self._read(identity, record.context.input_ref)
        parse_compaction_input(protocol="model-attempt.v1", request=request, input_bytes=content,
                               material=material.material, facts=material.facts)
        response = self._read(identity, ArtifactRef(**result["response_ref"]))
        try:
            self.runtime.gateway.verify_result(request, result)
        except (AdmissionDenied, ValueError, TypeError, KeyError, AttributeError) as error:
            raise StorageError("COMPACTION_ATTEMPT_CORRUPT") from error
        try:
            candidate = prepare_compaction_candidate(protocol="model-attempt.v1", request=request, result=result,
                input_bytes=content, response_bytes=response, material=material.material, facts=material.facts)
        except CompactionCandidateError:
            if decision.disposition != "candidate_invalid":
                raise StorageError(CORRUPT)
            rejected = RejectedCompactionCandidate(request, result, content, response, material, "COMPACTION_CANDIDATE_INVALID")
            with self.database.transaction() as tx:
                evidence = self.fallback._candidate_rejection_evidence(proof, rejected, record,
                    ArtifactRef(**result["response_ref"]), original_binding(tx, record))
                run = self.sources.require_source_run(tx, identity.run_id)
                self.sources.verify_source_units(tx, run, loads(original.manifest_bytes),
                                    loads(original.input_bytes), self.runtime.scheduler.clock())
            if decision.evidence_ref is None or decision.binding != canonical_bytes(
                    self.fallback._candidate_rejection_binding(decision.evidence_ref, evidence, record.selection)):
                raise StorageError(CORRUPT)
            if self._read(identity, decision.evidence_ref) != canonical_bytes(evidence):
                raise ArtifactIntegrityError("Fallback rejection evidence changed")
            bundle = loads(original.input_bytes)
            tools, replay = self.sources.load_model_material(identity.run_id, bundle, server_now=self.runtime.scheduler.clock())
            provider = _provider(spec, tools, artifacts=_PreparationPorts(), credentials=_PreparationPorts())
            measured = measure_dispatch(spec, bundle, tools, provider=provider, replay_artifacts=replay)
            self._capacity(spec, original, measured)
        else:
            if decision.disposition == "candidate_invalid":
                raise StorageError(CORRUPT)
            prepared = _Prepared(candidate, material, request, result)
            with self.database.transaction() as tx:
                evidence = self.ready._evidence(tx, proof, prepared)
                contents = (candidate.content, candidate.history.content, canonical_bytes(evidence))
                ready = self.ready._existing(tx, proof, evidence, contents)
                if ready is None or canonical_bytes(evidence) != canonical_bytes(loads(decision.binding)["evidence"]):
                    raise StorageError(CORRUPT)
                replacement, interval = self.replacement._replace(tx, prepared, original)
            self.ready._read(ready, contents)
            evaluated = self.replacement._measure_candidate(proof, prepared, ready, spec, original, replacement, interval)
            with self.database.transaction() as tx:
                registered = self.replacement._existing(tx, proof, ready, evaluated)
            if (registered is None or registered.evaluation_ref != decision.evaluation_ref
                    or registered.disposition != decision.disposition):
                raise StorageError(CORRUPT)
            self.replacement._read(registered, evaluated)
            self._capacity(spec, original, evaluated.original)
        with self.database.transaction() as tx:
            if self._current(tx, decision, allow_prepared=allow_prepared) != (record, spec):
                raise StorageError(CORRUPT)
            current = self.inspector.require_accepted_exchange(tx, proof)
            if canonical_bytes(current) != canonical_bytes((request, result)):
                raise StorageError(CORRUPT)

    def verify_registered(self, original: RegisteredCompactionFallback, *, allow_prepared: bool = False) -> None:
        with self.inspector.material.operation():
            self._verify(original, allow_prepared=allow_prepared)
