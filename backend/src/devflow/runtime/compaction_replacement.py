"""Measure an original ready summary without registering a sendable successor."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Any, Literal

from contracts.validation import ContractError, loads
from devflow.context.builder import canonical_bytes
from devflow.context.documents_v2 import validate_prepared_context
from devflow.infrastructure.models.documents_v2 import validate_model_input
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_context import _message
from devflow.runtime.compaction_ready import CompactionReadyService, ReadyCompaction, _Prepared
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec, _PreparationPorts, _provider, measure_dispatch
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.artifacts import ArtifactIntegrityError, ArtifactRef
from devflow.runtime.ports.compaction_boundary import StoppedCompactionResult
from devflow.runtime.ports.context import InputMeasurement, PreparedContext, ToolExposureSnapshot
from devflow.runtime.ports.graph import GraphPosition
from devflow.runtime.ports.compaction_selection import CompactionSourceSelection
from devflow.runtime.ports.storage import IdempotencyConflict, StorageError
from devflow.runtime.scheduler import _stamp


_FORMAT = "devflow.compaction-replacement.v1"
_POLICY = "whole-formal-history-strict-reduction.v1"
_CORRUPT = "COMPACTION_REPLACEMENT_CORRUPT"
_KINDS = ("compaction_replacement_input", "compaction_replacement_evaluation")
Disposition = Literal["useful", "no_benefit", "capacity_exceeded"]


@dataclass(frozen=True, slots=True)
class MeasuredCompaction:
    """An audit candidate, not a context registration, logical step or adoption."""

    ready: ReadyCompaction
    input_ref: ArtifactRef
    evaluation_ref: ArtifactRef
    original_measurement: InputMeasurement
    replacement_measurement: InputMeasurement
    disposition: Disposition
    evaluation_sha256: str
    receipt_ref: str


@dataclass(frozen=True, slots=True)
class _Measured:
    input_bytes: bytes
    evaluation: bytes
    original: InputMeasurement
    replacement: InputMeasurement
    disposition: Disposition


class CompactionReplacementService:
    """Keep the original stopped owner until revalidation and publication finish.

    Only A103's original ready candidate is accepted. The original context and
    every nonselected whole unit remain unchanged. The result is deliberately
    absent from generic_context_assemblies and cannot authorize model dispatch.
    """

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.ready = CompactionReadyService(coordinator, runtime)
        self.coordinator, self.runtime = coordinator, runtime
        self.database, self.sources = runtime.database, runtime.sources

    def _current(self, tx: SqliteUnitOfWork, proof: StoppedCompactionResult, prepared: _Prepared,
                 ready: ReadyCompaction, evidence: dict[str, Any]) -> FrozenModelDispatchSpec:
        if self.ready._current(tx, proof, prepared) != evidence:
            raise AdmissionDenied("COMPACTION_RESULT_CHANGED")
        contents = (prepared.candidate.content, prepared.candidate.history.content, canonical_bytes(evidence))
        if self.ready._existing(tx, proof, evidence, contents) != ready:
            raise StorageError(_CORRUPT)
        selection = prepared.material.original
        _, spec, _, _ = self.ready.inspector.material._original(tx, selection.identity, selection.requested_role)
        row = tx.execute("SELECT * FROM generic_context_assemblies WHERE run_id=? AND assembly_id=?",
            (selection.identity.run_id, selection.requested_role.request_id)).fetchone()
        if (row is None or row["dispatch_spec"].encode() != spec.content
                or self.sources._registered(tx, row).input_ref != selection.input_ref):
            raise StorageError(_CORRUPT)
        return spec

    def _original(self, prepared: _Prepared) -> PreparedContext:
        return self._original_selection(prepared.material.original)

    def _original_selection(self, selection: CompactionSourceSelection) -> PreparedContext:
        contents = []
        for reference in (selection.input_ref, selection.manifest_ref, selection.assembly_ref, selection.exposure_ref):
            raw = self.sources.artifacts.read_internal(reference, run_id=selection.identity.run_id)
            if len(raw) != reference.size_bytes or sha256(raw).hexdigest() != reference.sha256:
                raise ArtifactIntegrityError("Original replacement context differs from its registration")
            contents.append(raw)
        bundle, manifest, assembly, exposure = contents
        result = PreparedContext(bundle, selection.input_ref.sha256, manifest, selection.manifest_ref.sha256,
            selection.basis.sources, InputMeasurement(**loads(manifest)["measurement"]),
            ToolExposureSnapshot(exposure, selection.exposure_ref.sha256), assembly, selection.assembly_ref.sha256)
        validate_prepared_context(result)
        return result

    def _replace(self, tx: SqliteUnitOfWork, prepared: _Prepared, original: PreparedContext
                 ) -> tuple[dict[str, Any], tuple[int, int]]:
        selection = prepared.material.original
        run = self.sources._run(tx, selection.identity.run_id)
        bundle, manifest = loads(original.input_bytes), loads(original.manifest_bytes)
        now = self.runtime.scheduler.clock()
        self.sources._units(tx, run, manifest, bundle, now)
        units = tuple(self.sources.replay.partition_units(tx, run, manifest, bundle, now))
        selected = {unit.unit_id: unit for unit in selection.units}
        observed: list[str] = []
        messages: list[dict[str, Any]] = []
        offset, start, end = 0, -1, -1
        for unit, group in units:
            if unit["unit_id"] not in selected:
                messages.extend(group)
                offset += len(group)
                continue
            source = selected[unit["unit_id"]]
            if (unit["mandatory"] or unit["source_ids"] != [source.source.source_id]
                    or unit["unit_sha256"] != source.unit_sha256 or unit["ordinal"] != source.ordinal
                    or len(group) != 1 or group[0]["message"]["role"] != "user"
                    or group[0]["message"]["tool_calls"] or group[0]["continuation_ref"] is not None):
                raise StorageError(_CORRUPT)
            if not observed:
                start = offset
                messages.append(_message("user", prepared.candidate.history.content))
            observed.append(unit["unit_id"])
            offset += len(group)
            end = offset
        if observed != [unit.unit_id for unit in selection.units]:
            raise StorageError(_CORRUPT)
        candidate = {**bundle, "messages": messages}
        try:
            validate_model_input(candidate)
        except ContractError as error:
            raise AdmissionDenied("COMPACTION_REPLACEMENT_INVALID") from error
        return candidate, (start, end)

    def _measure(self, proof: StoppedCompactionResult, prepared: _Prepared, ready: ReadyCompaction,
                 evidence: dict[str, Any], spec: FrozenModelDispatchSpec) -> _Measured:
        original = self._original(prepared)
        if loads(original.manifest_bytes)["capacity"] != spec.document()["capacity"]:
            raise StorageError(_CORRUPT)
        with self.database.transaction() as tx:
            if self._current(tx, proof, prepared, ready, evidence) != spec:
                raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
            candidate, interval = self._replace(tx, prepared, original)
        return self._measure_candidate(proof, prepared, ready, spec, original, candidate, interval)

    def _measure_candidate(self, proof: StoppedCompactionResult, prepared: _Prepared, ready: ReadyCompaction,
                           spec: FrozenModelDispatchSpec, original: PreparedContext,
                           candidate: dict[str, Any], interval: tuple[int, int]) -> _Measured:
        """Measure immutable original bytes; this grants no current-source authority."""
        bundle = loads(original.input_bytes)
        tools, replay = self.sources.load_model_material(proof.position.identity.run_id, bundle,
                                                        server_now=self.runtime.scheduler.clock())
        # Construction is lazy. Both projections use this same object and only
        # preloaded bytes; these ports cannot resolve credentials or perform I/O.
        provider = _provider(spec, tools, artifacts=_PreparationPorts(), credentials=_PreparationPorts())
        before = measure_dispatch(spec, bundle, tools, provider=provider, replay_artifacts=replay)
        after = measure_dispatch(spec, candidate, tools, provider=provider, replay_artifacts=replay)
        if before != original.measurement or (before.quality, before.counter_version, before.profile_sha256) != (
                after.quality, after.counter_version, after.profile_sha256):
            raise StorageError("COMPACTION_MEASUREMENT_CHANGED")
        value = spec.document()
        capacity = value["capacity"]
        budget = min(capacity["input_limit_tokens"],
                     capacity["context_tokens"] - capacity["max_output_tokens"] - capacity["margin_tokens"])
        fits = (budget > 0 and after.input_tokens <= budget and after.request_bytes <= capacity["max_request_bytes"]
                and len(candidate["messages"]) <= capacity["max_messages"])
        disposition: Disposition = "capacity_exceeded" if not fits else (
            "useful" if after.input_tokens < before.input_tokens and after.request_bytes < before.request_bytes
            else "no_benefit")
        content = canonical_bytes(candidate)
        selection = prepared.material.original
        evaluation = canonical_bytes({"format": _FORMAT, "policy_id": _POLICY,
            "position": asdict(proof.position), "request": asdict(proof.request), "ready_ref": ready.ready_ref,
            "ready_binding_sha256": ready.binding_sha256, "selection": asdict(selection),
            "material_sha256": prepared.material.sha256, "facts_sha256": prepared.material.data.facts_sha256,
            "history_ref": asdict(ready.history_ref), "dispatch_sha256": spec.sha256,
            "replacement_input_sha256": sha256(content).hexdigest(), "replacement_input_size_bytes": len(content),
            "replaced_unit_ids": [unit.unit_id for unit in selection.units],
            "original_message_interval": list(interval),
            "original_measurement": asdict(before), "replacement_measurement": asdict(after),
            "capacity": capacity, "input_budget_tokens": budget, "disposition": disposition,
            "adopted": False, "successor_step_id": None})
        return _Measured(content, evaluation, before, after, disposition)

    @staticmethod
    def _command(proof: StoppedCompactionResult, ready: ReadyCompaction) -> dict[str, Any]:
        return dict(loads(canonical_bytes({"format": _FORMAT, "policy_id": _POLICY, "request": asdict(proof.request),
                "ready_ref": ready.ready_ref, "position": asdict(proof.position)})))

    @staticmethod
    def _response(ready: ReadyCompaction, measured: _Measured, refs: tuple[ArtifactRef, ArtifactRef]) -> dict[str, Any]:
        digest = sha256(measured.evaluation).hexdigest()
        return {"format": _FORMAT, "ready_ref": ready.ready_ref, "input_ref": asdict(refs[0]),
            "evaluation_ref": asdict(refs[1]), "evaluation_sha256": digest,
            "disposition": measured.disposition, "receipt_ref": "compaction_replacement_" + digest}

    def _existing(self, tx: SqliteUnitOfWork, proof: StoppedCompactionResult, ready: ReadyCompaction,
                  measured: _Measured) -> MeasuredCompaction | None:
        try:
            prior = tx.find_receipt("compaction_replacement:" + proof.position.identity.run_id,
                proof.request.summary_request.request_id, self._command(proof, ready))
        except IdempotencyConflict as error:
            raise StorageError(_CORRUPT) from error
        if prior is None:
            return None
        refs = (ArtifactRef(**prior.response_body["input_ref"]), ArtifactRef(**prior.response_body["evaluation_ref"]))
        if prior.response_status != 201 or canonical_bytes(prior.response_body) != canonical_bytes(self._response(ready, measured, refs)):
            raise StorageError(_CORRUPT)
        for ref, kind, content in zip(refs, _KINDS, (measured.input_bytes, measured.evaluation), strict=True):
            row = tx.execute("SELECT * FROM artifacts WHERE id=? AND run_id=?",
                             (ref.artifact_id, proof.position.identity.run_id)).fetchone()
            if (row is None or (row["content_hash"], row["size"], row["classification"], row["kind"]) != (
                    ref.sha256, ref.size_bytes, "restricted_raw", kind)
                    or ref.classification != "restricted_raw" or ref.sha256 != sha256(content).hexdigest()
                    or ref.size_bytes != len(content)):
                raise StorageError(_CORRUPT)
        digest = sha256(measured.evaluation).hexdigest()
        return MeasuredCompaction(ready, refs[0], refs[1], measured.original, measured.replacement,
                                  measured.disposition, digest, "compaction_replacement_" + digest)

    def _read(self, result: MeasuredCompaction, measured: _Measured) -> None:
        for ref, expected in ((result.input_ref, measured.input_bytes), (result.evaluation_ref, measured.evaluation)):
            if self.sources.artifacts.read_internal(ref, run_id=result.ready.request.identity.run_id) != expected:
                raise ArtifactIntegrityError("Compaction replacement differs from its original publication")

    def _evaluate(self, proof: StoppedCompactionResult) -> MeasuredCompaction:
        with self.ready.inspector.material._operation():
            self.ready._open(proof.position.identity)
            prepared = self.ready.inspector._inspect_with(proof, self.ready._prepare)
            with self.database.transaction() as tx:
                evidence = self.ready._current(tx, proof, prepared)
                contents = (prepared.candidate.content, prepared.candidate.history.content, canonical_bytes(evidence))
                ready = self.ready._existing(tx, proof, evidence, contents)
                if ready is None:
                    raise AdmissionDenied("COMPACTION_READY_REQUIRED")
                spec = self._current(tx, proof, prepared, ready, evidence)
            self.ready._read(ready, contents)
            measured = self._measure(proof, prepared, ready, evidence, spec)
            with self.database.transaction() as tx:
                if self._current(tx, proof, prepared, ready, evidence) != spec:
                    raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
                result = self._existing(tx, proof, ready, measured)
            if result is None:
                publications = []
                for content in (measured.input_bytes, measured.evaluation):
                    self.ready._open(proof.position.identity)
                    publication = self.sources.writer.publish_raw(proof.position.identity.run_id, content)
                    try:
                        self.sources._published(publication, proof.position.identity.run_id, content)
                    except AdmissionDenied as error:
                        raise ArtifactIntegrityError("Replacement publication differs from its requested bytes") from error
                    publications.append(publication)
                with self.database.transaction() as tx:
                    if self._current(tx, proof, prepared, ready, evidence) != spec:
                        raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
                    result = self._existing(tx, proof, ready, measured)
                    if result is None:
                        now = _stamp(self.runtime.scheduler.clock())
                        for publication, kind in zip(publications, _KINDS, strict=True):
                            self.sources.registry.register(tx, publication, kind=kind, created_at=now)
                        refs = (publications[0].reference, publications[1].reference)
                        tx.store_receipt("compaction_replacement:" + proof.position.identity.run_id,
                            proof.request.summary_request.request_id, self._command(proof, ready), 201,
                            self._response(ready, measured, refs), now)
                        result = self._existing(tx, proof, ready, measured)
                    self.ready._open(proof.position.identity)
                    self.runtime.scheduler._ready()
                    tx.commit()
            assert result is not None
            self._read(result, measured)
            with self.database.transaction() as tx:
                if (self._current(tx, proof, prepared, ready, evidence) != spec
                        or self._existing(tx, proof, ready, measured) != result):
                    raise StorageError(_CORRUPT)
            return result

    async def evaluate(self, expected: GraphPosition) -> MeasuredCompaction:
        return await self.coordinator.at_compaction_result(expected, self._evaluate)
