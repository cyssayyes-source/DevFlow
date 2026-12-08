"""Read a pending successor's original representation without granting dispatch."""

from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Any

from contracts.validation import loads
from devflow.agent.compaction_documents import compaction_request, compaction_retry
from devflow.agent.logical_model import preparation
from devflow.context.builder import canonical_bytes
from devflow.context.documents import _bytes as bounded_document
from devflow.context.documents_v2 import validate_prepared_context
from devflow.infrastructure.models.documents_v2 import validate_model_input
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_context import _message
from devflow.runtime.compaction_model import StoppedCompactionExchange
from devflow.runtime.compaction_records import _agent, _graph
from devflow.runtime.compaction_successor_records import SuccessorRecord, require_successor_record
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.model_dispatch import _PreparationPorts, _provider, measure_dispatch
from devflow.runtime.ports.agent import ModelOutcome, ModelRoleRequest
from devflow.runtime.ports.artifacts import ArtifactIntegrityError, ArtifactRef
from devflow.runtime.ports.compaction_boundary import StoppedCompactionResult
from devflow.runtime.ports.context import InputMeasurement, PreparedContext, ToolExposureSnapshot
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from devflow.runtime.ports.storage import StorageError


_CORRUPT = "COMPACTION_SUCCESSOR_CONTEXT_CORRUPT"


def _same(left: Any, right: Any) -> None:
    if canonical_bytes(left) != canonical_bytes(right):
        raise StorageError(_CORRUPT)


@dataclass(frozen=True, slots=True)
class InspectedSuccessorContext:
    """Original bytes and facts, not an active checkpoint or adoption proof."""

    record: SuccessorRecord
    proof: StoppedCompactionResult
    input_bytes: bytes
    manifest_bytes: bytes
    assembly_bytes: bytes
    evidence_bytes: bytes


class SuccessorContextVerifier:
    """Reusable inside a retained worker; never creates a step or changes a gate.

    The stored proof is checked against business records, not the live saver.
    A preparation caller must separately retain the original active graph reader
    and recheck these records in the transaction that creates its logical step.
    """

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.inspector = StoppedCompactionExchange(coordinator, runtime)
        self.runtime, self.sources = runtime, runtime.sources

    def _read(self, identity: GraphIdentity, reference: ArtifactRef) -> bytes:
        content = self.sources.artifacts.read_internal(reference, run_id=identity.run_id)
        if len(content) != reference.size_bytes or sha256(content).hexdigest() != reference.sha256:
            raise ArtifactIntegrityError("Successor original bytes differ from their registration")
        return content

    @staticmethod
    def _proof(value: Any) -> StoppedCompactionResult:
        result = StoppedCompactionResult(_graph(GraphPosition, value["position"]),
            _graph(GraphPosition, value["origin"]), compaction_request(value["request"]),
            preparation(value["preparation"]),
            None if value["outcome"] is None else _agent(ModelOutcome, value["outcome"]),
            compaction_retry(value["retry_resolution"]))
        _same(asdict(result), value)
        return result

    def _current(self, tx: SqliteUnitOfWork, record: SuccessorRecord, proof: StoppedCompactionResult) -> None:
        successor, identity = record.successor, record.successor.compaction.identity
        current = require_successor_record(tx, identity, successor.request)
        if current != record:
            raise StorageError(_CORRUPT)
        ready = loads(record.ready_binding)
        _same([asdict(proof.position), asdict(proof.request), asdict(proof.preparation),
               None if proof.outcome is None else proof.outcome.attempt_id],
              [ready["position"], ready["request"], ready["preparation"], ready["attempt_id"]])
        if proof.position != record.position:
            raise StorageError(_CORRUPT)
        self.runtime.gateway._require_open(identity)
        self.runtime.scheduler._admit(tx, identity)
        self.inspector._facts(proof, transaction=tx)
        self.inspector.material.selections._check_registered_sources(tx, record.original.selection,
                                                                     self.runtime.scheduler.clock())
        self.sources.source_check(tx, record.original.original_basis, self.runtime.scheduler.clock())

    def check_current(self, tx: SqliteUnitOfWork, result: InspectedSuccessorContext) -> None:
        """Recheck original records and current sources, without graph authority."""
        successor = result.record.successor
        ready = loads(result.record.ready_binding)
        for content, ref in ((result.input_bytes, successor.input_ref),
                             (result.manifest_bytes, successor.manifest_ref),
                             (result.assembly_bytes, successor.assembly_ref),
                             (result.evidence_bytes, ArtifactRef(**ready["evidence_ref"]))):
            if len(content) != ref.size_bytes or sha256(content).hexdigest() != ref.sha256:
                raise StorageError(_CORRUPT)
        _same(asdict(result.proof), loads(result.evidence_bytes)["proof"])
        self._current(tx, result.record, result.proof)

    def _inspect(self, identity: GraphIdentity, request: ModelRoleRequest) -> InspectedSuccessorContext:
        with self.runtime.database.transaction() as tx:
            self.runtime.gateway._require_open(identity)
            self.runtime.scheduler._admit(tx, identity)
            record = require_successor_record(tx, identity, request)
        successor, original = record.successor, record.original.selection
        ready = loads(record.ready_binding)
        evidence_bytes = self._read(identity, ArtifactRef(**ready["evidence_ref"]))
        evidence = loads(evidence_bytes)
        _same(canonical_bytes(evidence).decode(), evidence_bytes.decode())
        proof = self._proof(evidence["proof"])
        with self.runtime.database.transaction() as tx:
            self._current(tx, record, proof)
            attempt_request, attempt_result = self.inspector._facts(proof, transaction=tx)
            retirement = tx.execute("SELECT * FROM model_retirements WHERE id=?", (ready["retirement_ref"],)).fetchone()
            if retirement is None:
                raise StorageError(_CORRUPT)
            _same(evidence["retirement"], dict(retirement))
        candidate = loads(self._read(identity, successor.candidate_ref))
        history = self._read(identity, successor.history_ref)
        _same([candidate["format"], candidate["protocol"], candidate["request_sha256"], candidate["result_sha256"],
               candidate["input_ref"], candidate["response_ref"], candidate["history_sha256"], candidate["history_size_bytes"]],
              ["devflow.compaction-candidate.v1", "model-attempt.v1", sha256(canonical_bytes(attempt_request)).hexdigest(),
               sha256(canonical_bytes(attempt_result)).hexdigest(), asdict(record.original.context.input_ref),
               attempt_result["response_ref"], successor.history_ref.sha256, len(history)])
        _same([evidence["format"], evidence["policy_id"], evidence["registration_sha256"],
               evidence["selection_sha256"], evidence["candidate_sha256"], evidence["exchange_sha256"],
               evidence["history_sha256"], evidence["replacement_evaluation"], evidence["adopted"]],
              ["devflow.compaction-ready-evidence.v1", "original-exchange-and-formal-history.v1",
               record.original.request_sha256, record.original.selection_sha256, successor.candidate_ref.sha256,
               candidate["exchange_sha256"], successor.history_ref.sha256, "pending", False])
        self._read(identity, ArtifactRef(**attempt_result["response_ref"]))
        self._read(identity, record.original.context.input_ref)
        snapshot = self._read(identity, successor.original_snapshot_ref)
        with self.runtime.database.transaction() as tx:
            _same(loads(snapshot), self.sources._bound(tx, record.original.original_basis))
        input_bytes = self._read(identity, successor.input_ref)
        manifest_bytes = self._read(identity, successor.manifest_ref)
        assembly_bytes = self._read(identity, successor.assembly_ref)
        original_bytes = [self._read(identity, ref) for ref in (
            original.input_ref, original.manifest_ref, original.assembly_ref, original.exposure_ref)]
        old_input, old_manifest, old_assembly, exposure = original_bytes
        manifest, bundle = loads(old_manifest), loads(old_input)
        original_context = PreparedContext(old_input, original.input_ref.sha256, old_manifest, original.manifest_ref.sha256,
            original.basis.sources, InputMeasurement(**manifest["measurement"]),
            ToolExposureSnapshot(exposure, original.exposure_ref.sha256), old_assembly, original.assembly_ref.sha256)
        validate_prepared_context(original_context)
        evaluation_bytes = self._read(identity, successor.evaluation_ref)
        with self.runtime.database.transaction() as tx:
            self._current(tx, record, proof)
            run = self.sources._run(tx, identity.run_id)
            self.sources._units(tx, run, manifest, bundle, self.runtime.scheduler.clock())
            units = tuple(self.sources.replay.partition_units(tx, run, manifest, bundle, self.runtime.scheduler.clock()))
        selected = {unit.unit_id for unit in original.units}
        observed: list[str] = []
        messages: list[dict[str, Any]] = []
        offset, start, end = 0, -1, -1
        for unit, group in units:
            if unit["unit_id"] in selected:
                selected_unit = original.units[len(observed)]
                _same([unit["mandatory"], unit["source_ids"], unit["unit_sha256"], unit["ordinal"], len(group)],
                      [False, [selected_unit.source.source_id], selected_unit.unit_sha256, selected_unit.ordinal, 1])
                _same([group[0]["message"]["role"], group[0]["message"]["tool_calls"], group[0]["continuation_ref"]],
                      ["user", [], None])
                if not observed:
                    start = offset
                    messages.append(_message("user", history))
                observed.append(unit["unit_id"])
                end = offset + len(group)
            else:
                messages.extend(group)
            offset += len(group)
        _same(observed, [unit.unit_id for unit in original.units])
        replacement = {**bundle, "messages": messages}
        validate_model_input(replacement)
        if canonical_bytes(replacement) != input_bytes:
            raise StorageError(_CORRUPT)
        tools, replay = self.sources.load_model_material(identity.run_id, bundle, server_now=self.runtime.scheduler.clock())
        provider = _provider(record.dispatch, tools, artifacts=_PreparationPorts(), credentials=_PreparationPorts())
        before = measure_dispatch(record.dispatch, bundle, tools, provider=provider, replay_artifacts=replay)
        after = measure_dispatch(record.dispatch, replacement, tools, provider=provider, replay_artifacts=replay)
        capacity = record.dispatch.document()["capacity"]
        budget = min(capacity["input_limit_tokens"], capacity["context_tokens"] - capacity["max_output_tokens"] - capacity["margin_tokens"])
        if (before != original_context.measurement or after != successor.measurement
                or (before.quality, before.counter_version, before.profile_sha256) !=
                   (after.quality, after.counter_version, after.profile_sha256)
                or not 0 < after.input_tokens <= budget or after.request_bytes > capacity["max_request_bytes"]
                or len(messages) > capacity["max_messages"] or after.input_tokens >= before.input_tokens
                or after.request_bytes >= before.request_bytes):
            raise StorageError(_CORRUPT)
        expected_evaluation = {"format": "devflow.compaction-replacement.v1",
            "policy_id": "whole-formal-history-strict-reduction.v1", "position": asdict(record.position),
            "request": asdict(successor.compaction), "ready_ref": successor.ready_ref,
            "ready_binding_sha256": sha256(record.ready_binding).hexdigest(), "selection": asdict(original),
            "material_sha256": evidence["material_sha256"], "facts_sha256": evidence["facts_sha256"],
            "history_ref": asdict(successor.history_ref), "dispatch_sha256": record.dispatch.sha256,
            "replacement_input_sha256": successor.input_ref.sha256, "replacement_input_size_bytes": len(input_bytes),
            "replaced_unit_ids": observed, "original_message_interval": [start, end],
            "original_measurement": asdict(before), "replacement_measurement": asdict(after),
            "capacity": capacity, "input_budget_tokens": budget, "disposition": "useful", "adopted": False,
            "successor_step_id": None}
        if canonical_bytes(expected_evaluation) != evaluation_bytes:
            raise StorageError(_CORRUPT)
        expected_assembly = {"format": "devflow.compaction-successor-assembly.v1", "request": asdict(request),
                             "bundle": replacement, "tool_exposure": loads(exposure)}
        expected_manifest = {"format": "devflow.compaction-successor-manifest.v1", "identity": asdict(identity),
            "request": asdict(request), "compaction": asdict(successor.compaction), "origin": loads(record.origin),
            "original_context": {"input_ref": asdict(original.input_ref), "manifest_ref": asdict(original.manifest_ref),
                                 "assembly_ref": asdict(original.assembly_ref)},
            "ready_ref": successor.ready_ref, "ready_binding_sha256": sha256(record.ready_binding).hexdigest(),
            "candidate_ref": asdict(successor.candidate_ref), "history_ref": asdict(successor.history_ref),
            "evaluation_ref": asdict(successor.evaluation_ref),
            "replacement_receipt_ref": "compaction_replacement_" + successor.evaluation_ref.sha256,
            "input_ref": asdict(successor.input_ref), "assembly_sha256": successor.assembly_ref.sha256,
            "exposure_ref": asdict(successor.exposure_ref), "dispatch_sha256": record.dispatch.sha256,
            "source_dependencies": [asdict(source) for source in original.basis.sources.sources],
            "source_validity_digest": original.basis.sources.source_validity_digest, "original_units": manifest["units"],
            "replaced_unit_ids": observed, "original_message_interval": [start, end], "measurement": asdict(after),
            "capacity": capacity, "state": "pending_adoption"}
        if bounded_document(expected_assembly) != assembly_bytes or bounded_document(expected_manifest) != manifest_bytes:
            raise StorageError(_CORRUPT)
        result = InspectedSuccessorContext(record, proof, input_bytes, manifest_bytes, assembly_bytes, evidence_bytes)
        with self.runtime.database.transaction() as tx:
            self.check_current(tx, result)
        return result

    def inspect(self, identity: GraphIdentity, request: ModelRoleRequest) -> InspectedSuccessorContext:
        with self.inspector.material._operation():
            return self._inspect(identity, request)
