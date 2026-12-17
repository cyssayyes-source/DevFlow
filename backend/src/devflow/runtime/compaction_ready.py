"""Original validated summary publication, without replacement or adoption."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Any

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_candidate import CompactionCandidateError, prepare_compaction_candidate
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import agent_context, compaction, model_steps
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_model import StoppedCompactionExchange
from devflow.runtime.compaction_records import require_compaction_record
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError, ArtifactRecord, ArtifactRef
from devflow.agent.state.compaction_boundary import StoppedCompactionResult
from devflow.context.compaction_contracts import PreparedCompactionCandidate
from devflow.agent.state.compaction_request import CompactionRequest
from devflow.context.compaction_selection_port import PreparedCompactionSelection
from devflow.agent.state.ports import GraphIdentity, GraphPosition
from devflow.agent.state.logical_model import PreparedLogicalModel
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.application.common.time import utc_timestamp


_FORMAT = "devflow.compaction-ready.v1"
_POLICY = "original-exchange-and-formal-history.v1"
_CORRUPT = "COMPACTION_READY_CORRUPT"
_KINDS = ("compaction_candidate", "compaction_history", "compaction_ready_evidence")


@dataclass(frozen=True, slots=True)
class ReadyCompaction:
    """Validated original bytes; usefulness and successor admission remain unproved."""

    request: CompactionRequest
    preparation: PreparedLogicalModel
    candidate_ref: ArtifactRef
    history_ref: ArtifactRef
    evidence_ref: ArtifactRef
    binding_sha256: str
    ready_ref: str


@dataclass(frozen=True, slots=True)
class _Prepared:
    candidate: PreparedCompactionCandidate
    material: PreparedCompactionSelection
    request: dict[str, Any]
    result: dict[str, Any]


class CompactionReadyService:
    """Retain the original stopped reader through artifact I/O and atomic ready.

    register accepts only a position, not caller-supplied summary text or parsed
    candidate. Replay revalidates and reads the original publication. This does
    not measure a successor, create MemoryEntry, or permit a subsequent send.
    """

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.inspector = StoppedCompactionExchange(coordinator, runtime)
        self.runtime, self.coordinator = runtime, coordinator
        self.database, self.sources = runtime.database, runtime.sources

    def _open(self, identity: GraphIdentity) -> None:
        state = self.coordinator._runs.get(identity)
        if self.coordinator._closed or state is None or state.closed:
            raise AdmissionDenied("GRAPH_DISPATCH_STOPPED")
        self.runtime.gateway._require_open(identity)

    @staticmethod
    def _prepare(request: dict[str, Any], result: dict[str, Any], content: bytes,
                 response: bytes, material: PreparedCompactionSelection) -> _Prepared:
        try:
            candidate = prepare_compaction_candidate(protocol="model-attempt.v1", request=request, result=result,
                input_bytes=content, response_bytes=response, material=material.material, facts=material.facts)
        except CompactionCandidateError as error:
            raise AdmissionDenied("COMPACTION_CANDIDATE_INVALID") from error
        return _Prepared(candidate, material, request, result)

    def _current(self, tx: SqliteUnitOfWork, proof: StoppedCompactionResult, prepared: _Prepared) -> dict[str, Any]:
        identity = proof.position.identity
        self._open(identity)
        current = self.inspector._facts(proof, transaction=tx)
        if canonical_bytes(current) != canonical_bytes((prepared.request, prepared.result)):
            raise AdmissionDenied("COMPACTION_RESULT_CHANGED")
        self.inspector.material.check_material(tx, prepared.material)
        return self._evidence(tx, proof, prepared)

    def _evidence(self, tx: SqliteUnitOfWork, proof: StoppedCompactionResult, prepared: _Prepared) -> dict[str, Any]:
        """Reproduce evidence bytes after the caller verifies the original exchange."""
        identity = proof.position.identity
        record = require_compaction_record(tx, identity, proof.request.summary_request)
        assert proof.outcome is not None
        row = model_steps.retirement_for_attempt(tx, identity.run_id, proof.outcome.attempt_id)
        if row is None:
            raise StorageError(_CORRUPT)
        return {"format": "devflow.compaction-ready-evidence.v1", "policy_id": _POLICY,
            "proof": asdict(proof), "registration_sha256": record.request_sha256,
            "selection_sha256": record.selection_sha256, "material_sha256": prepared.material.sha256,
            "facts_sha256": prepared.material.data.facts_sha256,
            "candidate_sha256": prepared.candidate.sha256, "exchange_sha256": prepared.candidate.exchange.sha256,
            "history_sha256": prepared.candidate.history.sha256, "retirement": dict(row),
            "replacement_evaluation": "pending", "adopted": False}

    @staticmethod
    def _command(proof: StoppedCompactionResult) -> dict[str, Any]:
        return {"format": _FORMAT, "request": asdict(proof.request)}

    @staticmethod
    def _binding(proof: StoppedCompactionResult, evidence: dict[str, Any],
                 references: tuple[ArtifactRef, ...]) -> dict[str, Any]:
        return {"format": _FORMAT, "policy_id": _POLICY, "request": asdict(proof.request),
            "position": asdict(proof.position),
            "preparation": asdict(proof.preparation), "attempt_id": proof.outcome.attempt_id if proof.outcome else None,
            "retirement_ref": evidence["retirement"]["id"], "evidence_sha256": sha256(canonical_bytes(evidence)).hexdigest(),
            "candidate_ref": asdict(references[0]), "history_ref": asdict(references[1]),
            "evidence_ref": asdict(references[2]), "replacement_evaluation": "pending"}

    def _existing(self, tx: SqliteUnitOfWork, proof: StoppedCompactionResult, evidence: dict[str, Any],
                  contents: tuple[bytes, ...]) -> ReadyCompaction | None:
        identity, request = proof.position.identity, proof.request
        row = compaction.ready_by_id(tx, request.summary_request.request_id)
        try:
            prior = tx.find_receipt("compaction_ready:" + identity.run_id, request.summary_request.request_id, self._command(proof))
        except IdempotencyConflict as error:
            raise StorageError(_CORRUPT) from error
        if row is None and prior is None:
            return None
        if row is None or prior is None:
            raise StorageError(_CORRUPT)
        assert isinstance(proof.preparation, PreparedLogicalModel) and proof.outcome is not None
        if (row["run_id"], row["model_step_id"], row["attempt_id"], row["retirement_ref"]) != (
                identity.run_id, proof.preparation.step.model_step_id, proof.outcome.attempt_id, evidence["retirement"]["id"]):
            raise StorageError(_CORRUPT)
        binding = loads(row["binding"])
        if (type(binding) is not dict or canonical_bytes(binding) != row["binding"].encode()
                or sha256(row["binding"].encode()).hexdigest() != row["binding_hash"]):
            raise StorageError(_CORRUPT)
        stored = {"binding": binding, "sha256": row["binding_hash"],
                  "ready_ref": "compaction_ready_" + row["binding_hash"]}
        if prior.response_status != 201 or canonical_bytes(prior.response_body) != canonical_bytes(stored):
            raise StorageError(_CORRUPT)
        if binding.get("position") != loads(canonical_bytes(asdict(proof.position))):
            raise AdmissionDenied("COMPACTION_READY_POSITION_CHANGED")
        references = []
        for field, kind, content in zip(("candidate_ref", "history_ref", "evidence_ref"), _KINDS, contents, strict=True):
            artifact = agent_context.registered_artifact(tx, identity.run_id, row[field])
            if artifact is None or artifact["kind"] != kind or artifact["classification"] != "restricted_raw":
                raise StorageError(_CORRUPT)
            ref = ArtifactRef(artifact["id"], artifact["content_hash"], artifact["size"], artifact["classification"])
            if asdict(ref) != binding[field]:
                raise StorageError(_CORRUPT)
            if ref.sha256 != sha256(content).hexdigest() or ref.size_bytes != len(content):
                raise StorageError(_CORRUPT)
            references.append(ref)
        expected = self._binding(proof, evidence, tuple(references))
        encoded = canonical_bytes(expected)
        digest = sha256(encoded).hexdigest()
        response = {"binding": expected, "sha256": digest, "ready_ref": "compaction_ready_" + digest}
        if (row["binding"].encode() != encoded or row["binding_hash"] != digest or prior.response_status != 201
                or canonical_bytes(prior.response_body) != canonical_bytes(response)):
            raise StorageError(_CORRUPT)
        return ReadyCompaction(request, proof.preparation, references[0], references[1], references[2], digest,
                               "compaction_ready_" + digest)

    def _read(self, ready: ReadyCompaction, contents: tuple[bytes, ...]) -> None:
        for reference, content in zip((ready.candidate_ref, ready.history_ref, ready.evidence_ref), contents, strict=True):
            raw = self.sources.artifacts.read_internal(reference, run_id=ready.request.identity.run_id)
            if raw != content or sha256(raw).hexdigest() != reference.sha256 or len(raw) != reference.size_bytes:
                raise ArtifactIntegrityError("Compaction ready bytes differ from their original registration")

    def _register(self, proof: StoppedCompactionResult) -> ReadyCompaction:
        with self.inspector.material._operation():
            self._open(proof.position.identity)
            prepared = self.inspector._inspect_with(proof, self._prepare)
            with self.database.transaction() as tx:
                evidence = self._current(tx, proof, prepared)
                contents = (prepared.candidate.content, prepared.candidate.history.content, canonical_bytes(evidence))
                existing = self._existing(tx, proof, evidence, contents)
            if existing is not None:
                self._read(existing, contents)
                with self.database.transaction() as tx:
                    if self._current(tx, proof, prepared) != evidence or self._existing(tx, proof, evidence, contents) != existing:
                        raise StorageError(_CORRUPT)
                return existing
            publications: list[ArtifactRecord] = []
            for content in contents:
                self._open(proof.position.identity)
                publication = self.sources.writer.publish_raw(proof.position.identity.run_id, content)
                try:
                    self.sources._published(publication, proof.position.identity.run_id, content)
                except AdmissionDenied as error:
                    raise ArtifactIntegrityError("Compaction publication differs from its requested bytes") from error
                publications.append(publication)
            with self.database.transaction() as tx:
                if self._current(tx, proof, prepared) != evidence:
                    raise AdmissionDenied("COMPACTION_RESULT_CHANGED")
                existing = self._existing(tx, proof, evidence, contents)
                if existing is None:
                    now = utc_timestamp(self.runtime.scheduler.clock())
                    for publication, kind in zip(publications, _KINDS, strict=True):
                        self.sources.registry.register(tx, publication, kind=kind, created_at=now)
                    binding = self._binding(proof, evidence, tuple(item.reference for item in publications))
                    encoded = canonical_bytes(binding)
                    digest = sha256(encoded).hexdigest()
                    assert isinstance(proof.preparation, PreparedLogicalModel) and proof.outcome is not None
                    candidate, history, evidence_artifact = publications
                    compaction.insert_ready(
                        tx, summary_id=proof.request.summary_request.request_id, run_id=proof.position.identity.run_id,
                        step_id=proof.preparation.step.model_step_id, attempt_id=proof.outcome.attempt_id,
                        retirement_id=evidence["retirement"]["id"],
                        artifacts=(candidate.reference.artifact_id, history.reference.artifact_id,
                                   evidence_artifact.reference.artifact_id),
                        binding=encoded.decode(), digest=digest, now=now, command=self._command(proof),
                        response=loads(canonical_bytes({"binding": binding, "sha256": digest,
                                                        "ready_ref": "compaction_ready_" + digest})),
                    )
                    existing = self._existing(tx, proof, evidence, contents)
                self._open(proof.position.identity)
                self.runtime.scheduler.require_ready()
                tx.commit()
            assert existing is not None
            self._read(existing, contents)
            return existing

    async def register(self, expected: GraphPosition) -> ReadyCompaction:
        return await self.coordinator.at_compaction_result(expected, self._register)
