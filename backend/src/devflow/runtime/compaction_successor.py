"""Distinct immutable successor context; registration does not permit sending."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from typing import Any

from contracts.validation import loads
from devflow.agent.documents.agent import encode_agent_document
from devflow.context.builder import canonical_bytes
from devflow.context.documents import ContextDocumentError, _bytes as bounded_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import agent_context, compaction
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_ready import _Prepared
from devflow.runtime.compaction_replacement import CompactionReplacementService, MeasuredCompaction, _Measured
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ModelRoleRequest
from devflow.application.common.artifacts import ArtifactIntegrityError, ArtifactRef
from devflow.agent.state.compaction_boundary import StoppedCompactionResult
from devflow.agent.state.compaction_successor import CompactionSuccessor
from devflow.agent.state.ports import GraphPosition
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.application.common.time import utc_timestamp
from devflow.runtime.sources import RegisteredContext


_FORMAT = "devflow.compaction-successor.v1"
_CORRUPT = "COMPACTION_SUCCESSOR_CORRUPT"
_KINDS = ("compaction_successor_manifest", "compaction_successor_assembly")


@dataclass(frozen=True, slots=True)
class _Documents:
    request: ModelRoleRequest
    manifest: bytes
    assembly: bytes
    snapshot_ref: ArtifactRef
    origin: bytes


class CompactionSuccessorService:
    """Register a useful replacement while retaining its original stopped owner.

    All input comes from original A103/A104 records. Neither a request ID nor
    replacement bytes are accepted from the caller. The ordinary role snapshot
    and context stay unchanged; this separate table cannot pass ordinary model
    preparation, source registration, dispatch or role-adoption checks.
    """

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.replacement = CompactionReplacementService(coordinator, runtime)
        self.ready = self.replacement.ready
        self.coordinator, self.runtime = coordinator, runtime
        self.database, self.sources = runtime.database, runtime.sources

    def _origin(self, tx: SqliteUnitOfWork, proof: StoppedCompactionResult, prepared: _Prepared,
                result: MeasuredCompaction, measured: _Measured, evidence: dict[str, Any],
                spec: FrozenModelDispatchSpec) -> tuple[bytes, ArtifactRef]:
        if (self.replacement._current(tx, proof, prepared, result.ready, evidence) != spec
                or self.replacement._existing(tx, proof, result.ready, measured) != result):
            raise StorageError(_CORRUPT)
        original = proof.request.original_request
        role = self.runtime.require_role_request(tx, proof.position.identity, original)
        selection = prepared.material.original
        binding = agent_context.binding(tx, proof.position.identity.run_id, selection.basis.sources.assembly_id)
        if binding is None or binding["basis"] != encode_agent_document(selection.basis).decode():
            raise StorageError(_CORRUPT)
        snapshot = self.sources._bound(tx, selection.basis)
        if (snapshot["request_id"] != original.request_id or snapshot["role"] != original.role
                or snapshot["identity"] != asdict(proof.position.identity)):
            raise StorageError(_CORRUPT)
        reference = self.sources._reference(tx, binding["source_ref"], selection.identity.run_id, "restricted_raw")
        if reference.sha256 != sha256(canonical_bytes(snapshot)).hexdigest():
            raise StorageError(_CORRUPT)
        return canonical_bytes({"role_request": dict(role), "basis": asdict(selection.basis),
                                "snapshot_ref": asdict(reference)}), reference

    def _documents(self, proof: StoppedCompactionResult, prepared: _Prepared,
                   result: MeasuredCompaction, measured: _Measured, spec: FrozenModelDispatchSpec,
                   origin: bytes, snapshot: ArtifactRef) -> _Documents:
        selection = prepared.material.original
        request = replace(proof.request.original_request, request_id="successor_" + sha256(canonical_bytes({
            "format": _FORMAT, "compaction": asdict(proof.request),
            "ready_ref": result.ready.ready_ref, "evaluation_ref": asdict(result.evaluation_ref),
            "origin_sha256": sha256(origin).hexdigest()})).hexdigest())
        encode_agent_document(request)
        original = self.replacement._original(prepared)
        manifest = loads(original.manifest_bytes)
        evaluation = loads(measured.evaluation)
        # The independent assembly retains the exact measured input. The manifest
        # retains the original dependency set even though selected text is replaced.
        assembly_value = {"format": "devflow.compaction-successor-assembly.v1",
            "request": asdict(request), "bundle": loads(measured.input_bytes),
            "tool_exposure": loads(original.exposure.document_bytes)}
        try:
            assembly = bounded_document(assembly_value)
            content = bounded_document({"format": "devflow.compaction-successor-manifest.v1",
                "identity": asdict(selection.identity), "request": asdict(request),
                "compaction": asdict(proof.request), "origin": loads(origin),
                "original_context": {"input_ref": asdict(selection.input_ref),
                    "manifest_ref": asdict(selection.manifest_ref), "assembly_ref": asdict(selection.assembly_ref)},
                "ready_ref": result.ready.ready_ref, "ready_binding_sha256": result.ready.binding_sha256,
                "candidate_ref": asdict(result.ready.candidate_ref), "history_ref": asdict(result.ready.history_ref),
                "evaluation_ref": asdict(result.evaluation_ref), "replacement_receipt_ref": result.receipt_ref,
                "input_ref": asdict(result.input_ref), "assembly_sha256": sha256(assembly).hexdigest(),
                "exposure_ref": asdict(selection.exposure_ref), "dispatch_sha256": spec.sha256,
                "source_dependencies": [asdict(item) for item in selection.basis.sources.sources],
                "source_validity_digest": selection.basis.sources.source_validity_digest,
                "original_units": manifest["units"], "replaced_unit_ids": evaluation["replaced_unit_ids"],
                "original_message_interval": evaluation["original_message_interval"],
                "measurement": asdict(result.replacement_measurement), "capacity": spec.document()["capacity"],
                "state": "pending_adoption"})
        except ContextDocumentError as error:
            raise AdmissionDenied("COMPACTION_SUCCESSOR_DOCUMENT_LIMIT") from error
        return _Documents(request, content, assembly, snapshot, origin)

    @staticmethod
    def _command(proof: StoppedCompactionResult, result: MeasuredCompaction) -> dict[str, Any]:
        return dict(loads(canonical_bytes({"format": _FORMAT, "compaction": asdict(proof.request),
            "position": asdict(proof.position), "ready_ref": result.ready.ready_ref,
            "evaluation_ref": asdict(result.evaluation_ref)})))

    @staticmethod
    def _value(proof: StoppedCompactionResult, prepared: _Prepared, result: MeasuredCompaction,
               documents: _Documents, spec: FrozenModelDispatchSpec,
               refs: tuple[ArtifactRef, ArtifactRef]) -> dict[str, Any]:
        selection = prepared.material.original
        guard = replace(selection.basis.sources, assembly_id=documents.request.request_id,
                        manifest_sha256=refs[0].sha256)
        context = RegisteredContext(selection.identity.run_id, guard, result.input_ref, refs[0], refs[1],
                                    selection.exposure_ref)
        return {"format": _FORMAT, "compaction": asdict(proof.request), "position": asdict(proof.position),
                "request": asdict(documents.request), "context": asdict(context),
                "basis": asdict(replace(selection.basis, sources=guard)), "origin": loads(documents.origin),
                "ready_ref": result.ready.ready_ref, "evaluation_ref": asdict(result.evaluation_ref),
                "dispatch_sha256": spec.sha256, "measurement": asdict(result.replacement_measurement),
                "state": "pending_adoption"}

    def _existing(self, tx: SqliteUnitOfWork, proof: StoppedCompactionResult, prepared: _Prepared,
                  result: MeasuredCompaction, documents: _Documents,
                  spec: FrozenModelDispatchSpec) -> CompactionSuccessor | None:
        identity = proof.position.identity
        row = compaction.successor_for_ready(tx, proof.request.summary_request.request_id)
        try:
            receipt = tx.find_receipt("compaction_successor:" + identity.run_id,
                proof.request.summary_request.request_id, self._command(proof, result))
        except IdempotencyConflict as error:
            raise StorageError(_CORRUPT) from error
        if row is None and receipt is None:
            return None
        if row is None or receipt is None:
            raise StorageError(_CORRUPT)
        references: list[ArtifactRef] = []
        for field, kind, content in zip(("manifest_ref", "assembly_ref"), _KINDS,
                                         (documents.manifest, documents.assembly), strict=True):
            artifact = agent_context.registered_artifact(tx, identity.run_id, row[field])
            if artifact is None or artifact["kind"] != kind or artifact["classification"] != "restricted_raw":
                raise StorageError(_CORRUPT)
            reference = ArtifactRef(artifact["id"], artifact["content_hash"], artifact["size"], artifact["classification"])
            if (reference.sha256, reference.size_bytes) != (sha256(content).hexdigest(), len(content)):
                raise StorageError(_CORRUPT)
            references.append(reference)
        value = self._value(proof, prepared, result, documents, spec, (references[0], references[1]))
        content = canonical_bytes(value)
        digest = sha256(content).hexdigest()
        ref = "compaction_successor_" + digest
        expected = {"binding": value, "sha256": digest, "receipt_ref": ref}
        if (tuple(row[name] for name in ("id", "run_id", "ready_id", "original_request_id", "original_context_id",
                "original_snapshot_ref", "input_ref", "evaluation_ref", "binding", "binding_hash")) != (
                documents.request.request_id, identity.run_id, proof.request.summary_request.request_id,
                proof.request.original_request.request_id, prepared.material.original.basis.sources.assembly_id,
                documents.snapshot_ref.artifact_id, result.input_ref.artifact_id, result.evaluation_ref.artifact_id,
                content.decode(), digest)
                or receipt.response_status != 201 or canonical_bytes(receipt.response_body) != canonical_bytes(expected)):
            raise StorageError(_CORRUPT)
        guard = replace(prepared.material.original.basis.sources, assembly_id=documents.request.request_id,
                        manifest_sha256=references[0].sha256)
        return CompactionSuccessor(proof.request, documents.request, result.ready.ready_ref,
            result.ready.candidate_ref, result.ready.history_ref, result.evaluation_ref,
            result.input_ref, references[0], references[1], prepared.material.original.exposure_ref,
            documents.snapshot_ref, guard, result.replacement_measurement, spec.sha256, digest, ref)

    def _read(self, result: CompactionSuccessor, documents: _Documents) -> None:
        for ref, content in ((result.manifest_ref, documents.manifest), (result.assembly_ref, documents.assembly)):
            if self.sources.artifacts.read_internal(ref, run_id=result.compaction.identity.run_id) != content:
                raise ArtifactIntegrityError("Successor context differs from its original publication")

    def _register(self, proof: StoppedCompactionResult) -> CompactionSuccessor:
        with self.ready.inspector.material.operation():
            self.ready.require_open(proof.position.identity)
            prepared = self.ready.inspector._inspect_with(proof, self.ready._prepare)
            with self.database.transaction() as tx:
                evidence = self.ready._current(tx, proof, prepared)
                contents = (prepared.candidate.content, prepared.candidate.history.content, canonical_bytes(evidence))
                ready = self.ready._existing(tx, proof, evidence, contents)
                if ready is None:
                    raise AdmissionDenied("COMPACTION_READY_REQUIRED")
                spec = self.replacement._current(tx, proof, prepared, ready, evidence)
            self.ready._read(ready, contents)
            measured = self.replacement._measure(proof, prepared, ready, evidence, spec)
            with self.database.transaction() as tx:
                result = self.replacement._existing(tx, proof, ready, measured)
                if result is None:
                    raise AdmissionDenied("COMPACTION_REPLACEMENT_REQUIRED")
                if result.disposition != "useful":
                    raise AdmissionDenied("COMPACTION_REPLACEMENT_NOT_USEFUL")
                origin, snapshot = self._origin(tx, proof, prepared, result, measured, evidence, spec)
            self.replacement._read(result, measured)
            documents = self._documents(proof, prepared, result, measured, spec, origin, snapshot)
            with self.database.transaction() as tx:
                if self._origin(tx, proof, prepared, result, measured, evidence, spec) != (origin, snapshot):
                    raise AdmissionDenied("COMPACTION_SUCCESSOR_CHANGED")
                existing = self._existing(tx, proof, prepared, result, documents, spec)
            if existing is None:
                publications = []
                for content in (documents.manifest, documents.assembly):
                    self.ready.require_open(proof.position.identity)
                    publication = self.sources.writer.publish_raw(proof.position.identity.run_id, content)
                    try:
                        self.sources._published(publication, proof.position.identity.run_id, content)
                    except AdmissionDenied as error:
                        raise ArtifactIntegrityError("Successor publication differs from its requested bytes") from error
                    publications.append(publication)
                with self.database.transaction() as tx:
                    if self._origin(tx, proof, prepared, result, measured, evidence, spec) != (origin, snapshot):
                        raise AdmissionDenied("COMPACTION_SUCCESSOR_CHANGED")
                    existing = self._existing(tx, proof, prepared, result, documents, spec)
                    if existing is None:
                        now = utc_timestamp(self.runtime.scheduler.clock())
                        for publication, kind in zip(publications, _KINDS, strict=True):
                            self.sources.registry.register(tx, publication, kind=kind, created_at=now)
                        value = self._value(proof, prepared, result, documents, spec,
                                            (publications[0].reference, publications[1].reference))
                        content = canonical_bytes(value)
                        digest = sha256(content).hexdigest()
                        compaction.insert_successor(
                            tx, successor_id=documents.request.request_id, run_id=proof.position.identity.run_id,
                            ready_id=proof.request.summary_request.request_id,
                            original_request_id=proof.request.original_request.request_id,
                            original_context_id=prepared.material.original.basis.sources.assembly_id,
                            snapshot_id=snapshot.artifact_id, replacement_id=result.input_ref.artifact_id,
                            evaluation_id=result.evaluation_ref.artifact_id,
                            input_id=publications[0].reference.artifact_id, evidence_id=publications[1].reference.artifact_id,
                            binding=content.decode(), digest=digest, now=now,
                        )
                        tx.store_receipt("compaction_successor:" + proof.position.identity.run_id,
                            proof.request.summary_request.request_id, self._command(proof, result), 201,
                            loads(canonical_bytes({"binding": value, "sha256": digest,
                                                   "receipt_ref": "compaction_successor_" + digest})), now)
                        existing = self._existing(tx, proof, prepared, result, documents, spec)
                    self.ready.require_open(proof.position.identity)
                    self.runtime.scheduler.require_ready()
                    tx.commit()
            assert existing is not None
            self._read(existing, documents)
            with self.database.transaction() as tx:
                if (self._origin(tx, proof, prepared, result, measured, evidence, spec) != (origin, snapshot)
                        or self._existing(tx, proof, prepared, result, documents, spec) != existing):
                    raise StorageError(_CORRUPT)
            return existing

    async def register(self, expected: GraphPosition) -> CompactionSuccessor:
        return await self.coordinator.at_compaction_result(expected, self._register)
