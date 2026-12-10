"""Authoritative generic context and exact measured tool exposure registration."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import hmac
import sqlite3
from types import MappingProxyType
from typing import Any, TYPE_CHECKING, cast

from contracts.validation import ContractError, loads
from contracts.model_attempt_v1 import CONTRACT_VERSION as ATTEMPT_CONTRACT_VERSION
from devflow.agent.decisions import DecisionBasis
from devflow.agent.agent_documents import decode_agent_document
from devflow.context.builder import canonical_bytes, freeze_tool_exposure
from devflow.context.documents import encode_context_document, decode_context_document as decode_common
from devflow.context.documents_v2 import decode_context_document, validate_prepared_context
from devflow.infrastructure.models.documents_v2 import validate_model_document
from devflow.infrastructure.models.attempt_providers import ADAPTER_VERSION as ATTEMPT_ADAPTER_VERSION
from devflow.infrastructure.models.tool_projection import FixedToolProjection
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata, _definition_references
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.artifacts import ArtifactRecord, ArtifactRef, ArtifactWriter, InternalArtifactReader
from devflow.runtime.ports.context import InputMeasurement, PreparedContext, Role, SourceGuard, SourceVersion, ToolExposureSnapshot
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.storage import IdempotencyConflict, StorageError
from devflow.runtime.ports.tools import ToolRef
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import validate_harness

from .sources import ContextPublication, ContextSourceService, EMPTY_EVIDENCE_DIGEST, RegisteredContext, _Fact, _HistorySelection, _json, _time
from .model_dispatch import FrozenModelDispatchSpec, measure_dispatch, validate_dispatch_request
from .replay_sources import ReplaySourceService
from .run_limits import read_run_limits

if TYPE_CHECKING:
    from .scheduler import RunScheduler


@dataclass(frozen=True, slots=True)
class ExposurePublication:
    run_id: str
    profile: bytes
    config_hash: str
    snapshot: ToolExposureSnapshot
    catalog_refs: tuple[bytes, ...]
    records: tuple[ArtifactRecord, ...]
    _issuer: object = field(repr=False, compare=False)
    _proof: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class RegisteredExposure:
    reference: ArtifactRef
    snapshot: ToolExposureSnapshot


@dataclass(frozen=True, slots=True)
class GenericContextPublication(ContextPublication):
    dispatch: FrozenModelDispatchSpec


class GenericContextSourceService(ContextSourceService):
    """Separate v2 assembly records over the shared authoritative source ledger."""

    def __init__(self, database: SqliteDatabase, artifacts: InternalArtifactReader,
                 writer: ArtifactWriter, *, catalog: SqliteToolMetadata) -> None:
        super().__init__(database, artifacts, writer)
        self.catalog = catalog
        self.replay = ReplaySourceService(self)

    def _fact(self, tx: SqliteUnitOfWork, run: sqlite3.Row, source_id: str, kind: str, *,
              selection: _HistorySelection | None = None) -> _Fact:
        fact = self.replay.fact(tx, run, source_id) if kind == "artifact" else None
        return super()._fact(tx, run, source_id, kind, selection=selection) if fact is None else fact

    def _current_source(self, tx: SqliteUnitOfWork, run: sqlite3.Row, row: sqlite3.Row | None,
                        now: datetime, *, selection: _HistorySelection | None = None) -> SourceVersion:
        if row is None or row["kind"] != "artifact":
            return super()._current_source(tx, run, row, now, selection=selection)
        with self.replay.verification(tx, now):
            fact = self.replay.fact(tx, run, row["source_id"], now)
            if fact is not None:
                return self._current_fact(row, fact, now)
            return super()._current_source(tx, run, row, now, selection=selection)

    def _current_many(self, tx: SqliteUnitOfWork, run: sqlite3.Row, source_ids: tuple[str, ...],
                      now: datetime) -> tuple[SourceVersion, ...]:
        with self.replay.verification(tx, now):
            return super()._current_many(tx, run, source_ids, now)

    def _guard(self, tx: SqliteUnitOfWork, run: sqlite3.Row, context: dict[str, Any],
               guard: SourceGuard, server_now: datetime) -> None:
        with self.replay.verification(tx, server_now):
            super()._guard(tx, run, context, guard, server_now)

    def _units(self, tx: SqliteUnitOfWork, run: sqlite3.Row, manifest: dict[str, Any],
               bundle: dict[str, Any], server_now: datetime) -> None:
        for unit, messages in self.replay.partition_units(tx, run, manifest, bundle, server_now):
            if self.replay.expected(tx, run, unit["source_ids"], server_now) is None:
                super()._units(tx, run, {**manifest, "units": [unit]}, {**bundle, "messages": messages}, server_now)

    def load_model_material(self, run_id: str, bundle: dict[str, Any], *, server_now: datetime | None = None
                            ) -> tuple[Mapping[str, bytes], Mapping[str, bytes]]:
        """Authorize exact selected history before reading pure projector inputs."""
        now = server_now or datetime.now(timezone.utc)
        current = self.load_tool_material(run_id, ArtifactRef(**bundle["tool_exposure_ref"]))
        history = self.replay.material(run_id, bundle=bundle, server_now=now)
        merged = dict(current)
        for identifier, content in history.tool_artifacts.items():
            if identifier in merged and merged[identifier] != content:
                raise AdmissionDenied("CONTEXT_REPLAY_ARTIFACT_MISMATCH")
            merged[identifier] = content
        if len(merged) > 4096 or sum(map(len, merged.values())) > 32 * 1024 * 1024:
            raise AdmissionDenied("CONTEXT_TOOL_MATERIAL_TOO_LARGE")
        return MappingProxyType(merged), history.artifacts

    @staticmethod
    def _identity(run: sqlite3.Row, identity: GraphIdentity) -> None:
        if identity != GraphIdentity(run["id"], run["graph_thread_id"], run["execution_epoch"],
                                    run["graph_version"], run["state_schema_version"]):
            raise AdmissionDenied("CONTEXT_IDENTITY_CONFLICT")

    @staticmethod
    def _profile(config: dict[str, Any], profile: dict[str, Any]) -> None:
        validate_model_document("ModelProfile", profile)
        if (any(profile[key] != config["model"][key] for key in ("provider_id", "model_id", "api_profile"))
                or profile["config_version"] != config["provider_binding"]["config_version"]):
            raise AdmissionDenied("CONTEXT_PROFILE_CONFLICT")

    @staticmethod
    def _catalog_ref(tx: SqliteUnitOfWork, config: dict[str, Any], reference: dict[str, Any]) -> None:
        row = tx.execute("SELECT * FROM catalog_artifacts WHERE id=?", (reference["artifact_id"],)).fetchone()
        if row is None or (row["owner_id"], row["content_hash"], row["size"], row["classification"]) != (
                config["catalog_owner_id"], reference["sha256"], reference["size_bytes"], "restricted_raw"):
            raise AdmissionDenied("CONTEXT_CATALOG_ARTIFACT_MISMATCH")

    def _tool_facts(self, tx: SqliteUnitOfWork, config: dict[str, Any], exposure: dict[str, Any],
                    catalog_refs: tuple[bytes, ...]) -> None:
        if exposure["catalog"] != config["catalog"]:
            raise AdmissionDenied("CONTEXT_CATALOG_MISMATCH")
        expected_refs = {canonical_bytes(config["catalog"]["manifest_ref"])}
        for entry in exposure["entries"]:
            tool = entry["tool"]
            configured = next((item for item in config["tools"] if item["tool"] == tool), None)
            row = tx.execute("SELECT d.tool_ref,d.definition,a.status,a.revision FROM tool_definitions d "
                "JOIN tool_availability a USING(tool_id,version,owner_id) "
                "WHERE d.tool_id=? AND d.version=? AND d.owner_id=?",
                (tool["tool_id"], tool["version"], config["catalog_owner_id"])).fetchone()
            if (configured is None or row is None or loads(row["tool_ref"]) != tool or row["status"] != "enabled"
                    or row["revision"] != configured["availability_revision"]):
                raise AdmissionDenied("CONTEXT_TOOL_AVAILABILITY_CHANGED")
            for reference in _definition_references(tool, loads(row["definition"])):
                expected_refs.add(canonical_bytes(reference))
        if set(catalog_refs) != expected_refs or len(catalog_refs) != len(expected_refs):
            raise AdmissionDenied("CONTEXT_CATALOG_MATERIAL_MISMATCH")
        for encoded in catalog_refs:
            self._catalog_ref(tx, config, loads(encoded))

    def _exposure_proof(self, publication: ExposurePublication) -> bytes:
        body = canonical_bytes({"run_id": publication.run_id, "profile": publication.profile.decode(),
            "config_hash": publication.config_hash, "snapshot": publication.snapshot.sha256,
            "catalog_refs": [encoded.decode() for encoded in publication.catalog_refs],
            "records": [asdict(record) for record in publication.records]})
        return hmac.digest(self._key, body, "sha256")

    def prepare_exposure(self, run_id: str, *, model_profile: Mapping[str, Any], role: Role,
                         tools: tuple[tuple[str, ToolRef], ...]) -> ExposurePublication:
        """Load immutable catalog material and publish exact B provider projections."""
        profile = loads(canonical_bytes(dict(model_profile)))
        if type(tools) is not tuple or len(tools) > 128:
            raise AdmissionDenied("CONTEXT_TOOL_EXPOSURE_INVALID")
        with self.database.transaction() as tx:
            run = self._run(tx, run_id)
            config, config_hash = loads(run["config_snapshot"]), run["config_hash"]
            self._profile(config, profile)
        registry = ToolRegistry(self.catalog.read_artifact, self.catalog.availability)
        projection = FixedToolProjection(profile, registry.schemas)
        refs = {canonical_bytes(config["catalog"]["manifest_ref"])}
        entries, records = [], []
        projection_bytes = 0
        for name, tool in tools:
            if tool not in [item["tool"] for item in config["tools"]]:
                raise AdmissionDenied("CONTEXT_EXPOSURE_NOT_CONFIGURED")
            registry.register(tool)
            definition = registry.resolve(config["catalog"], tool)
            for reference in _definition_references(tool, definition):
                self.catalog.read_artifact(reference, 1_048_576)
                refs.add(canonical_bytes(reference))
            raw = canonical_bytes(projection.project(name, definition))
            projection_bytes += len(raw)
            if projection_bytes > 1_048_576:
                raise AdmissionDenied("CONTEXT_TOOL_MATERIAL_TOO_LARGE")
            record = self.writer.publish_raw(run_id, raw)
            self._published(record, run_id, raw)
            records.append(record)
            entries.append({"provider_name": name, "tool": tool, "provider_schema_ref": asdict(record.reference)})
        # The empty case still validates the exact frozen catalog manifest.
        manifest = loads(self.catalog.read_artifact(config["catalog"]["manifest_ref"], 1_048_576))
        validate_harness("ToolCatalogManifest", manifest)
        if (manifest["catalog_id"], manifest["version"], sha256(canonical_bytes(manifest)).hexdigest()) != (
                config["catalog"]["catalog_id"], config["catalog"]["version"], config["catalog"]["catalog_digest"]):
            raise AdmissionDenied("CONTEXT_CATALOG_MISMATCH")
        snapshot = freeze_tool_exposure(role=role, catalog=config["catalog"],
            profile_sha256=sha256(canonical_bytes(profile)).hexdigest(), entries=tuple(entries))
        record = self.writer.publish_raw(run_id, snapshot.document_bytes)
        self._published(record, run_id, snapshot.document_bytes)
        records.append(record)
        unsigned = ExposurePublication(run_id, canonical_bytes(profile), config_hash, snapshot,
            tuple(sorted(refs)), tuple(records), self._issuer, b"")
        return ExposurePublication(run_id, unsigned.profile, config_hash, snapshot, unsigned.catalog_refs,
                                   unsigned.records, self._issuer, self._exposure_proof(unsigned))

    @staticmethod
    def _published(record: ArtifactRecord, run_id: str, content: bytes) -> None:
        if (record.run_id, record.reference.sha256, record.reference.size_bytes, record.reference.classification) != (
                run_id, sha256(content).hexdigest(), len(content), "restricted_raw"):
            raise AdmissionDenied("CONTEXT_PUBLICATION_INVALID")

    def register_exposure(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                          publication: ExposurePublication, *, server_now: datetime) -> RegisteredExposure:
        with tx._operation():
            if (type(publication) is not ExposurePublication or publication._issuer is not self._issuer
                    or not hmac.compare_digest(publication._proof, self._exposure_proof(publication))
                    or identity.run_id != publication.run_id):
                raise AdmissionDenied("CONTEXT_PUBLICATION_REQUIRED")
            run = self._run(tx, identity.run_id)
            self._identity(run, identity)
            if run["config_hash"] != publication.config_hash:
                raise AdmissionDenied("CONTEXT_PROFILE_CONFLICT")
            config, profile = loads(run["config_snapshot"]), loads(publication.profile)
            self._profile(config, profile)
            exposure = decode_common("ModelToolExposure", publication.snapshot.document_bytes)
            if sha256(publication.snapshot.document_bytes).hexdigest() != publication.snapshot.sha256:
                raise AdmissionDenied("CONTEXT_PUBLICATION_INVALID")
            self._tool_facts(tx, config, exposure, publication.catalog_refs)
            for record in publication.records[:-1]:
                self.registry.register(tx, record, kind="generic_provider_schema", created_at=_time(server_now))
            record = publication.records[-1]
            self.registry.register(tx, record, kind="generic_tool_exposure", created_at=_time(server_now))
            existing = tx.execute("SELECT * FROM context_tool_exposures WHERE exposure_id=?", (record.reference.artifact_id,)).fetchone()
            if existing is None:
                tx.execute("INSERT INTO context_tool_exposures VALUES(?,?,?,?,?,?,?,?)", (
                    record.reference.artifact_id, identity.run_id, publication.profile.decode(),
                    publication.snapshot.document_bytes.decode(), publication.snapshot.sha256, run["config_hash"],
                    _json([loads(value) for value in publication.catalog_refs]), _time(server_now)))
            self._exposure(tx, run, asdict(record.reference))
            return RegisteredExposure(record.reference, publication.snapshot)

    def _exposure(self, tx: SqliteUnitOfWork, run: sqlite3.Row, reference: dict[str, Any]) -> dict[str, Any]:
        if asdict(self._reference(tx, reference["artifact_id"], run["id"], "restricted_raw")) != reference:
            raise AdmissionDenied("CONTEXT_EXPOSURE_REFERENCE_MISMATCH")
        row = tx.execute("SELECT * FROM context_tool_exposures WHERE exposure_id=? AND run_id=?",
                         (reference["artifact_id"], run["id"])).fetchone()
        if (row is None or row["exposure_hash"] != reference["sha256"] or row["config_hash"] != run["config_hash"]
                or sha256(row["exposure"].encode()).hexdigest() != row["exposure_hash"]):
            raise AdmissionDenied("CONTEXT_EXPOSURE_NOT_REGISTERED")
        config, profile = loads(run["config_snapshot"]), loads(row["profile"])
        self._profile(config, profile)
        exposure = cast(dict[str, Any], decode_common("ModelToolExposure", row["exposure"].encode()))
        if exposure["profile_digest"] != sha256(canonical_bytes(profile)).hexdigest():
            raise AdmissionDenied("CONTEXT_PROFILE_CONFLICT")
        self._tool_facts(tx, config, exposure, tuple(canonical_bytes(item) for item in loads(row["catalog_refs"])))
        for entry in exposure["entries"]:
            ref = entry["provider_schema_ref"]
            if asdict(self._reference(tx, ref["artifact_id"], run["id"], "restricted_raw")) != ref:
                raise AdmissionDenied("CONTEXT_EXPOSURE_REFERENCE_MISMATCH")
        return exposure

    def load_tool_material(self, run_id: str, exposure_ref: ArtifactRef) -> Mapping[str, bytes]:
        with self.database.transaction() as tx:
            run = self._run(tx, run_id)
            exposure = self._exposure(tx, run, asdict(exposure_ref))
            row = tx.execute("SELECT catalog_refs FROM context_tool_exposures WHERE exposure_id=?",
                             (exposure_ref.artifact_id,)).fetchone()
            assert row is not None
            catalog_refs = loads(row["catalog_refs"])
        run_refs = [asdict(exposure_ref), *(entry["provider_schema_ref"] for entry in exposure["entries"])]
        if len(catalog_refs) + len(run_refs) > 4096 or sum(
                reference["size_bytes"] for reference in [*catalog_refs, *run_refs]) > 32 * 1024 * 1024:
            raise AdmissionDenied("CONTEXT_TOOL_MATERIAL_TOO_LARGE")
        material = {reference["artifact_id"]: self.catalog.read_artifact(reference, 1_048_576) for reference in catalog_refs}
        for reference in run_refs:
            material[reference["artifact_id"]] = self.artifacts.read_internal(ArtifactRef(**reference), run_id=run_id)
        with self.database.transaction() as tx:
            self._exposure(tx, self._run(tx, run_id), asdict(exposure_ref))
        return MappingProxyType(material)

    def _dispatch_proof(self, run_id: str, prepared: PreparedContext, records: tuple[ArtifactRecord, ...],
                        dispatch: FrozenModelDispatchSpec) -> bytes:
        return hmac.digest(self._key, self._proof(run_id, prepared, records) + dispatch.content, "sha256")

    def _dispatch_facts(self, tx: SqliteUnitOfWork, run: sqlite3.Row, dispatch: FrozenModelDispatchSpec) -> None:
        value = dispatch.document()
        config = loads(run["config_snapshot"])
        if (value["run_id"] != run["id"] or value["provider_binding"] != config["provider_binding"]
                or value["tool_catalog"] != config["catalog"]):
            raise AdmissionDenied("MODEL_DISPATCH_SPEC_MISMATCH")
        self._profile(config, value["model_binding"]["profile"])
        if (value["model_binding"]["profile"]["adapter_version"] == ATTEMPT_ADAPTER_VERSION
                and read_run_limits(tx, run["id"]).mode != "loop_only.v1"):
            raise AdmissionDenied("MODEL_DISPATCH_LIMITS_MISMATCH")
        binding = value["provider_binding"]
        provider = tx.execute("SELECT p.* FROM provider_configurations p JOIN provider_configuration_heads h "
            "USING(config_id,config_version) WHERE p.config_id=? AND p.config_version=? AND h.revoked_at IS NULL",
            (binding["config_id"], binding["config_version"])).fetchone()
        if provider is None or any(provider[key] != value for key, value in binding.items()):
            raise AdmissionDenied("PROVIDER_BINDING_REVOKED")
        self._exposure(tx, run, value["tool_exposure_ref"])

    def prepare_context(self, run_id: str, prepared: PreparedContext, *,
                        dispatch: FrozenModelDispatchSpec | None = None) -> GenericContextPublication:
        return self._prepare_context(run_id, prepared, dispatch=dispatch, server_now=None)

    def build_context(self, run_id: str, *, dispatch: FrozenModelDispatchSpec, response_refs: tuple[str, ...],
                      build: Callable[[Mapping[str, bytes], Mapping[str, bytes]], PreparedContext],
                      server_now: datetime, clock: Callable[[], datetime]) -> GenericContextPublication:
        """Keep verified bytes local to one synchronous build/publication operation."""
        history = self.replay.material(run_id, response_refs, server_now=server_now)
        material = dict(self.load_tool_material(run_id, ArtifactRef(**dispatch.document()["tool_exposure_ref"])))
        for identifier, content in history.tool_artifacts.items():
            if identifier in material and material[identifier] != content:
                raise AdmissionDenied("CONTEXT_REPLAY_ARTIFACT_MISMATCH")
            material[identifier] = content
        if len(material) > 4096 or sum(map(len, material.values())) > 32 * 1024 * 1024:
            raise AdmissionDenied("CONTEXT_TOOL_MATERIAL_TOO_LARGE")
        tools = MappingProxyType(material)
        prepared = build(tools, history.artifacts)
        return self._prepare_context(run_id, prepared, dispatch=dispatch,
                                     loaded=(tools, history.artifacts, response_refs),
                                     server_now=clock())

    def _prepare_context(self, run_id: str, prepared: PreparedContext, *,
                         dispatch: FrozenModelDispatchSpec | None,
                         server_now: datetime | None,
                         loaded: tuple[Mapping[str, bytes], Mapping[str, bytes], tuple[str, ...]] | None = None
                         ) -> GenericContextPublication:
        if type(dispatch) is not FrozenModelDispatchSpec:
            raise AdmissionDenied("MODEL_DISPATCH_SPEC_REQUIRED")
        validate_prepared_context(prepared)
        assembly = decode_context_document("ContextAssembly", prepared.assembly_bytes)
        manifest = decode_context_document("ContextManifest", prepared.manifest_bytes)
        if assembly["bundle"]["context"]["run_id"] != run_id:
            raise AdmissionDenied("CONTEXT_RUN_MISMATCH")
        reference = assembly["bundle"]["tool_exposure_ref"]
        with self.database.transaction() as tx:
            run = self._run(tx, run_id)
            self._dispatch_facts(tx, run, dispatch)
            exposure = self._exposure(tx, run, reference)
        if canonical_bytes(exposure) != prepared.exposure.document_bytes:
            raise AdmissionDenied("CONTEXT_EXPOSURE_REFERENCE_MISMATCH")
        now = server_now or datetime.now(timezone.utc)
        if loaded is None:
            material, replay = self.load_model_material(run_id, assembly["bundle"], server_now=now)
        else:
            material, replay, response_refs = loaded
            # Materialization is reusable; current source authority is not.
            with self.database.transaction() as tx, self.replay.verification(tx, now):
                run = self._run(tx, run_id)
                selected = self.replay._bundle_documents(tx, run, assembly["bundle"], now)
                if not {doc["source_ids"][0] for doc in selected} <= set(response_refs):
                    raise AdmissionDenied("CONTEXT_REPLAY_NOT_REGISTERED")
                self._guard(tx, run, assembly["bundle"]["context"], prepared.source_guard, now)
        measurement = measure_dispatch(dispatch, assembly["bundle"], material, replay_artifacts=replay)
        if measurement != prepared.measurement or dispatch.document()["capacity"] != manifest["capacity"]:
            raise AdmissionDenied("MODEL_DISPATCH_MEASUREMENT_MISMATCH")
        records = tuple(self.writer.publish_raw(run_id, raw) for raw in (
            prepared.input_bytes, prepared.manifest_bytes, prepared.assembly_bytes))
        for record, raw in zip(records, (prepared.input_bytes, prepared.manifest_bytes, prepared.assembly_bytes)):
            self._published(record, run_id, raw)
        records += (ArtifactRecord(run_id, ArtifactRef(**reference)),)
        return GenericContextPublication(run_id, prepared, records, self._issuer,
            self._dispatch_proof(run_id, prepared, records, dispatch), dispatch)

    def register_context(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                         publication: ContextPublication, *, server_now: datetime) -> RegisteredContext:
        with tx._operation(), self.replay.verification(tx, server_now):
            checked, run, manifest, bundle = self._validate_publication(tx, identity, publication, server_now)
            checked.dispatch.require_sendable()
            self._units(tx, run, manifest, bundle, server_now)
            return self._store_context(tx, identity, checked, server_now)

    def _validate_publication(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                              publication: ContextPublication, server_now: datetime
                              ) -> tuple[GenericContextPublication, sqlite3.Row, dict[str, Any], dict[str, Any]]:
        if (type(publication) is not GenericContextPublication or publication._issuer is not self._issuer
                or publication.run_id != identity.run_id or len(publication.records) != 4
                or not hmac.compare_digest(publication._proof, self._dispatch_proof(
                    publication.run_id, publication.prepared, publication.records, publication.dispatch))):
            raise AdmissionDenied("CONTEXT_PUBLICATION_REQUIRED")
        prepared = publication.prepared
        validate_prepared_context(prepared)
        assembly = decode_context_document("ContextAssembly", prepared.assembly_bytes)
        manifest = decode_context_document("ContextManifest", prepared.manifest_bytes)
        bundle, context = assembly["bundle"], assembly["bundle"]["context"]
        run = self._context(tx, identity.run_id, context)
        self._identity(run, identity)
        self._dispatch_facts(tx, run, publication.dispatch)
        exposure = self._exposure(tx, run, bundle["tool_exposure_ref"])
        if canonical_bytes(exposure) != prepared.exposure.document_bytes:
            raise AdmissionDenied("CONTEXT_EXPOSURE_REFERENCE_MISMATCH")
        self._profile(loads(run["config_snapshot"]), bundle["model_profile"])
        candidates = manifest["candidate_sources"]
        current = self._current_many(tx, run, tuple(item["source_id"] for item in candidates), server_now)
        for candidate, actual in zip(candidates, current):
            if actual != SourceVersion(**candidate):
                raise AdmissionDenied("CONTEXT_SOURCE_CHANGED")
        self._verify_guard(context, prepared.source_guard, current, server_now)
        return publication, run, manifest, bundle

    def _store_context(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                       publication: GenericContextPublication, server_now: datetime) -> RegisteredContext:
        """Persist a publication after its owning representation validator succeeds."""
        prepared = publication.prepared
        bundle = decode_context_document("ContextAssembly", prepared.assembly_bytes)["bundle"]
        existing = tx.execute("SELECT * FROM generic_context_assemblies WHERE assembly_id=?",
                              (prepared.source_guard.assembly_id,)).fetchone()
        if existing is not None:
            if (existing["run_id"], existing["identity"], existing["input_hash"], existing["manifest_hash"],
                    existing["assembly_hash"], existing["exposure_hash"], existing["exposure_ref"], existing["dispatch_hash"]) != (
                    identity.run_id, _json(asdict(identity)), prepared.input_sha256, prepared.manifest_sha256,
                    prepared.assembly_sha256, prepared.exposure.sha256, bundle["tool_exposure_ref"]["artifact_id"], publication.dispatch.sha256):
                raise IdempotencyConflict("Generic context assembly identity is already bound")
            return self._registered(tx, existing)
        for name, record in zip(("input", "manifest", "assembly"), publication.records[:3]):
            self.registry.register(tx, record, kind="generic_context_" + name, created_at=_time(server_now))
        tx.execute("INSERT INTO generic_context_assemblies VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            prepared.source_guard.assembly_id, identity.run_id, _json(asdict(identity)), _json(bundle["context"]),
            encode_context_document("SourceGuard", prepared.source_guard).decode(), prepared.manifest_bytes.decode(),
            *(record.reference.artifact_id for record in publication.records), prepared.input_sha256,
            prepared.manifest_sha256, prepared.assembly_sha256, prepared.exposure.sha256,
            publication.dispatch.content.decode(), publication.dispatch.sha256, _time(server_now)))
        return RegisteredContext(identity.run_id, prepared.source_guard, *(record.reference for record in publication.records))

    def _basis_facts(self, tx: SqliteUnitOfWork, basis: DecisionBasis,
                     server_now: datetime) -> tuple[RegisteredContext, dict[str, Any], FrozenModelDispatchSpec]:
        self._basis_scope(tx, basis, server_now)
        return self._assembly_facts(tx, basis, server_now)

    def _basis_scope(self, tx: SqliteUnitOfWork, basis: DecisionBasis, server_now: datetime) -> None:
        if basis.plan is not None or basis.step_id is not None or basis.evidence_digest != EMPTY_EVIDENCE_DIGEST:
            raise AdmissionDenied("CONTEXT_PLAN_EVIDENCE_UNSUPPORTED")

    def _assembly_facts(self, tx: SqliteUnitOfWork, basis: DecisionBasis,
                        server_now: datetime) -> tuple[RegisteredContext, dict[str, Any], FrozenModelDispatchSpec]:
        """Verify original assembly/source facts independently of execution scope."""
        return self._verified_assembly(tx, basis, server_now, historical=False)

    def replay_source_check(self, tx: SqliteUnitOfWork, basis: DecisionBasis, server_now: datetime) -> None:
        """Verify original sources without granting authority under the old input head."""
        self._verified_assembly(tx, basis, server_now, historical=True)

    def _verified_assembly(self, tx: SqliteUnitOfWork, basis: DecisionBasis, server_now: datetime, *,
                           historical: bool) -> tuple[RegisteredContext, dict[str, Any], FrozenModelDispatchSpec]:
        _time(server_now)
        with self.replay.verification(tx, server_now) as scope:
            key = (canonical_bytes(asdict(basis)), historical)
            verified = scope.assemblies.get(key)
            if verified is None and historical:
                # Current validation includes all historical facts plus execution eligibility.
                verified = scope.assemblies.get((key[0], False))
            if verified is not None:
                return deepcopy(verified)
            if key in scope.active_assemblies or len(scope.active_assemblies) >= 128:
                raise AdmissionDenied("CONTEXT_REPLAY_LINEAGE_INVALID")
            scope.active_assemblies.add(key)
            try:
                result = self._load_assembly(tx, basis, server_now, historical=historical)
                if tx.validation_revision() != scope.revision:
                    raise AdmissionDenied("CONTEXT_REPLAY_VALIDATION_CHANGED")
                if len(scope.assemblies) < 128:
                    scope.assemblies[key] = deepcopy(result)
                return result
            finally:
                scope.active_assemblies.remove(key)

    def _load_assembly(self, tx: SqliteUnitOfWork, basis: DecisionBasis, server_now: datetime, *,
                       historical: bool) -> tuple[RegisteredContext, dict[str, Any], FrozenModelDispatchSpec]:
        row = tx.execute("SELECT * FROM generic_context_assemblies WHERE assembly_id=? AND run_id=?",
                         (basis.sources.assembly_id, basis.run_id)).fetchone()
        if row is None:
            raise AdmissionDenied("CONTEXT_ASSEMBLY_NOT_REGISTERED")
        registered = self._registered(tx, row)
        if registered.guard != basis.sources:
            raise AdmissionDenied("CONTEXT_GUARD_MISMATCH")
        context = loads(row["context"])
        if (basis.execution_epoch, basis.applied_input_seq, basis.context_revision) != (
                context["execution_epoch"], context["based_input_seq"], context["context_revision"]):
            raise AdmissionDenied("CONTEXT_BASIS_SUPERSEDED")
        if sha256(row["manifest"].encode()).hexdigest() != registered.guard.manifest_sha256:
            raise AdmissionDenied("CONTEXT_REGISTRATION_CORRUPT")
        run = self._run(tx, basis.run_id) if historical else self._context(tx, basis.run_id, context)
        if (context["run_id"], context["workspace_id"], context["execution_epoch"]) != (
                run["id"], run["workspace_id"], run["execution_epoch"]):
            raise AdmissionDenied("CONTEXT_IDENTITY_CONFLICT")
        self._guard(tx, run, context, registered.guard, server_now)
        self._exposure(tx, run, asdict(registered.exposure_ref))
        dispatch = FrozenModelDispatchSpec(row["dispatch_spec"].encode())
        if dispatch.sha256 != row["dispatch_hash"]:
            raise AdmissionDenied("CONTEXT_REGISTRATION_CORRUPT")
        self._dispatch_facts(tx, run, dispatch)
        return registered, decode_context_document("ContextManifest", row["manifest"].encode()), dispatch

    @staticmethod
    def _request_binding(registered: RegisteredContext, manifest: dict[str, Any], request: dict[str, Any], *,
                         role: str, input_token_bound: int, counter_version: str,
                         dispatch: FrozenModelDispatchSpec) -> None:
        try:
            validate_model_document("ModelStepRequest", request)
        except ContractError as exc:
            raise AdmissionDenied("CONTEXT_MODEL_PROTOCOL_MISMATCH") from exc
        dispatch.check_prepared_step(request)
        if (request["context"] != manifest["context"] or request["role"] != role or role != manifest["role"]
                or request["input_ref"] != asdict(registered.input_ref) or request["input_hash"] != registered.input_ref.sha256):
            raise AdmissionDenied("CONTEXT_MODEL_INPUT_MISMATCH")
        if sha256(canonical_bytes(request["model_profile"])).hexdigest() != manifest["model_profile_sha256"]:
            raise AdmissionDenied("CONTEXT_MODEL_PROFILE_MISMATCH")
        if any(request[key] != manifest[key] for key in ("tool_catalog", "tool_exposure_ref", "tool_exposure_digest")):
            raise AdmissionDenied("CONTEXT_MODEL_EXPOSURE_MISMATCH")
        if (type(input_token_bound) is not int or input_token_bound < manifest["measurement"]["input_tokens"]
                or counter_version != manifest["measurement"]["counter_version"]
                or request["max_output_tokens"] > manifest["capacity"]["max_output_tokens"]):
            raise AdmissionDenied("CONTEXT_MODEL_CAPACITY_MISMATCH")

    def check_request(self, tx: SqliteUnitOfWork, basis: DecisionBasis, request: dict[str, Any], *,
                      role: str, input_token_bound: int, counter_version: str, server_now: datetime) -> None:
        registered, manifest, dispatch = self._basis_facts(tx, basis, server_now)
        self._request_binding(registered, manifest, request, role=role,
                              input_token_bound=input_token_bound, counter_version=counter_version, dispatch=dispatch)

    def source_check(self, tx: SqliteUnitOfWork, basis: DecisionBasis, server_now: datetime) -> None:
        registered, manifest, dispatch = self._basis_facts(tx, basis, server_now)
        for step in tx.execute("SELECT input_artifact_id,input_hash,role,request,input_bound,counter_version "
                "FROM model_steps WHERE run_id=? AND json_extract(basis,'$.value.sources.assembly_id')=?",
                (basis.run_id, basis.sources.assembly_id)).fetchall():
            request = loads(step["request"])
            if (step["input_artifact_id"], step["input_hash"]) != (registered.input_ref.artifact_id, registered.input_ref.sha256):
                raise AdmissionDenied("CONTEXT_MODEL_INPUT_MISMATCH")
            self._request_binding(registered, manifest, request, role=step["role"],
                                  input_token_bound=step["input_bound"], counter_version=step["counter_version"], dispatch=dispatch)

    def load_dispatch(self, request: dict[str, Any]) -> tuple[FrozenModelDispatchSpec, dict[str, Any], Mapping[str, bytes], Mapping[str, bytes], InputMeasurement]:
        """Load a registered original step, then read and remeasure outside UoW."""
        return self._load_dispatch(request)

    def load_compaction_dispatch(self, request: dict[str, Any], *, scheduler: RunScheduler
                                 ) -> tuple[FrozenModelDispatchSpec, dict[str, Any], Mapping[str, bytes], Mapping[str, bytes], InputMeasurement]:
        """Read an explicitly enabled summary using its original source owner."""
        if getattr(self, "scheduler", None) is not scheduler or scheduler.database is not self.database:
            raise AdmissionDenied("COMPACTION_SOURCE_OWNER_REQUIRED")
        validate_dispatch_request(request)
        try:
            return self._load_dispatch(request, scheduler=scheduler)
        except AdmissionDenied as error:
            if error.code in {"MODEL_DISPATCH_SPEC_INVALID", "CONTEXT_REGISTRATION_CORRUPT",
                              "CONTEXT_ASSEMBLY_NOT_REGISTERED", "CONTEXT_GUARD_MISMATCH"}:
                raise StorageError("COMPACTION_MODEL_PREPARATION_CORRUPT") from error
            raise
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
            raise StorageError("COMPACTION_MODEL_PREPARATION_CORRUPT") from error

    def load_fallback_dispatch(self, request: dict[str, Any], *, scheduler: RunScheduler
                               ) -> tuple[FrozenModelDispatchSpec, dict[str, Any], Mapping[str, bytes], Mapping[str, bytes], InputMeasurement]:
        if getattr(self, "scheduler", None) is not scheduler or scheduler.database is not self.database:
            raise AdmissionDenied("COMPACTION_SOURCE_OWNER_REQUIRED")
        validate_dispatch_request(request)
        try:
            return self._load_dispatch(request, fallback_scheduler=scheduler)
        except AdmissionDenied as error:
            if error.code in {"MODEL_DISPATCH_SPEC_INVALID", "CONTEXT_REGISTRATION_CORRUPT",
                              "CONTEXT_ASSEMBLY_NOT_REGISTERED", "CONTEXT_GUARD_MISMATCH"}:
                raise StorageError("COMPACTION_FALLBACK_PREPARATION_CORRUPT") from error
            raise
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
            raise StorageError("COMPACTION_FALLBACK_PREPARATION_CORRUPT") from error

    def _compaction_dispatch_facts(self, tx: SqliteUnitOfWork, request: dict[str, Any], row: sqlite3.Row,
                                   attempt: sqlite3.Row, basis: DecisionBasis, registered: RegisteredContext,
                                   dispatch: FrozenModelDispatchSpec, scheduler: RunScheduler) -> bytes:
        from devflow.agent.dispatch import require_dispatch_position
        from devflow.runtime.compaction_attempts import (
            require_compaction_dispatch_position, require_compaction_preparation,
        )
        from devflow.runtime.compaction_versions import COMPACTION_GRAPHS

        value = dispatch.document()
        if (value["version"] != 2 or value["role"] != "compactor"
                or request["contract_version"] != ATTEMPT_CONTRACT_VERSION
                or value["model_binding"]["profile"]["adapter_version"] != ATTEMPT_ADAPTER_VERSION):
            raise AdmissionDenied("COMPACTION_DISPATCH_PROTOCOL_MISMATCH")
        scheduler._ready()
        run = self._run(tx, basis.run_id)
        identity = GraphIdentity(run["id"], run["graph_thread_id"], run["execution_epoch"],
                                 run["graph_version"], run["state_schema_version"])
        if (identity.graph_version, identity.state_schema_version) not in COMPACTION_GRAPHS:
            raise AdmissionDenied("COMPACTION_GRAPH_REQUIRED")
        # The original reservation survives pause. Physical sending still uses
        # the Gateway's current cancellation, authorization and source fence.
        scheduler._authorize_run(tx, identity.run_id)
        record, prepared = require_compaction_preparation(tx, scheduler, identity, row)
        if (canonical_bytes(asdict(record.basis)) != canonical_bytes(asdict(basis))
                or canonical_bytes(asdict(record.context)) != canonical_bytes(asdict(registered))
                or record.dispatch.content != dispatch.content):
            raise StorageError("COMPACTION_MODEL_PREPARATION_CORRUPT")
        if (row["status"] != "requesting" or row["accepted_attempt_id"] is not None
                or row["version"] != request["step"]["expected_step_version"] + 1
                or (attempt["run_id"], attempt["model_step_id"], attempt["execution_epoch"], attempt["worker_id"],
                    attempt["request_id"], attempt["attempt_no"], attempt["reserved_tokens"], attempt["reserved_seconds"]) != (
                    identity.run_id, row["id"], identity.execution_epoch, scheduler.worker_id, request["request_id"],
                    request["attempt_no"], row["input_bound"] + value["max_output_tokens"], value["timeout_seconds"])):
            raise AdmissionDenied("MODEL_DISPATCH_STEP_MISMATCH")
        try:
            position = require_dispatch_position(identity)
        except ValueError as error:
            raise AdmissionDenied("COMPACTION_DISPATCH_SEGMENT_REQUIRED") from error
        if (position.kind != "boundary" or position.waits or len(position.tasks) != 2
                or position.tasks[0].node != "compactor" or position.tasks[-1].node != "request_once"
                or position.tasks[-1].checkpoint_namespace != "compactor:" + position.tasks[0].task_id):
            raise AdmissionDenied("COMPACTION_DISPATCH_SEGMENT_REQUIRED")
        require_compaction_dispatch_position(tx, scheduler, identity, node="request_once", expected=position)
        segments = tx.execute("SELECT * FROM graph_segments WHERE run_id=? AND status IN ('reserved','unknown')",
                              (identity.run_id,)).fetchall()
        if len(segments) != 1:
            raise AdmissionDenied("COMPACTION_DISPATCH_SEGMENT_REQUIRED")
        segment = segments[0]
        if segment["status"] != "reserved" or segment["finished_at"] is not None:
            raise AdmissionDenied("COMPACTION_DISPATCH_SEGMENT_REQUIRED")
        self._basis_facts(tx, basis, scheduler.clock())
        return canonical_bytes({"step": dict(row), "attempt": dict(attempt), "segment": dict(segment),
                                "request": asdict(record.request), "preparation": asdict(prepared)})

    def _load_dispatch(self, request: dict[str, Any], *, scheduler: RunScheduler | None = None,
                       fallback_scheduler: RunScheduler | None = None
                       ) -> tuple[FrozenModelDispatchSpec, dict[str, Any], Mapping[str, bytes], Mapping[str, bytes], InputMeasurement]:
        validate_dispatch_request(request)
        with self.database.transaction() as tx:
            basis, registered, manifest, dispatch, original = self._dispatch_registration(
                tx, request, scheduler, fallback_scheduler=fallback_scheduler)
        content = self.artifacts.read_internal(registered.input_ref, run_id=basis.run_id)
        bundle = loads(content)
        material, replay = self.load_model_material(basis.run_id, bundle)
        measurement = measure_dispatch(dispatch, bundle, material, replay_artifacts=replay)
        if asdict(measurement) != manifest["measurement"]:
            raise AdmissionDenied("MODEL_DISPATCH_MEASUREMENT_MISMATCH")
        with self.database.transaction() as tx:
            if scheduler is None and fallback_scheduler is None:
                self._dispatch_facts(tx, self._run(tx, basis.run_id), dispatch)
            elif self._dispatch_registration(tx, request, scheduler, fallback_scheduler=fallback_scheduler)[-1] != original:
                raise AdmissionDenied("COMPACTION_DISPATCH_CHANGED")
        return dispatch, bundle, material, replay, measurement

    def _dispatch_registration(self, tx: SqliteUnitOfWork, request: dict[str, Any], scheduler: RunScheduler | None, *,
                               fallback_scheduler: RunScheduler | None = None
                               ) -> tuple[DecisionBasis, RegisteredContext, dict[str, Any], FrozenModelDispatchSpec, bytes | None]:
        step = request["step"]
        if ((read_run_limits(tx, step["context"]["run_id"]).mode == "loop_only.v1")
                != (request["contract_version"] == ATTEMPT_CONTRACT_VERSION)):
            raise AdmissionDenied("MODEL_DISPATCH_LIMITS_MISMATCH")
        row = tx.execute("SELECT * FROM model_steps WHERE id=? AND run_id=?",
            (step["model_step_id"], step["context"]["run_id"])).fetchone()
        attempt = tx.execute("SELECT * FROM model_attempts WHERE id=?", (request["attempt_id"],)).fetchone()
        if (row is None or attempt is None or canonical_bytes(loads(attempt["request"])) != canonical_bytes(request)
                or attempt["local_retirement_ref"] is not None or attempt["status"] not in {"reserved", "requesting"}
                or row["current_attempt_id"] != attempt["id"]):
            raise AdmissionDenied("MODEL_DISPATCH_STEP_MISMATCH")
        from devflow.runtime.compaction_fallback_authority import fallback_dispatch_facts, fallback_for_step

        run = self._run(tx, step["context"]["run_id"])
        identity = GraphIdentity(run["id"], run["graph_thread_id"], run["execution_epoch"],
                                 run["graph_version"], run["state_schema_version"])
        fallback = fallback_for_step(tx, identity, row)
        if fallback is not None and fallback_scheduler is None:
            raise AdmissionDenied("COMPACTION_FALLBACK_DISPATCH_NOT_ENABLED")
        if fallback_scheduler is not None and (fallback is None or scheduler is not None):
            raise AdmissionDenied("COMPACTION_FALLBACK_REQUIRED")
        original = loads(row["request"])
        original["expected_step_version"] = step["expected_step_version"]
        if canonical_bytes(original) != canonical_bytes(step):
            raise AdmissionDenied("MODEL_DISPATCH_STEP_MISMATCH")
        basis = cast(DecisionBasis, decode_agent_document(row["basis"].encode(), expected_type=DecisionBasis))
        assembly = tx.execute("SELECT * FROM generic_context_assemblies WHERE assembly_id=? AND run_id=?",
            (basis.sources.assembly_id, basis.run_id)).fetchone()
        if assembly is None:
            raise AdmissionDenied("CONTEXT_ASSEMBLY_NOT_REGISTERED")
        registered = self._registered(tx, assembly)
        if registered.guard != basis.sources or sha256(assembly["manifest"].encode()).hexdigest() != basis.sources.manifest_sha256:
            raise AdmissionDenied("CONTEXT_GUARD_MISMATCH")
        manifest = decode_context_document("ContextManifest", assembly["manifest"].encode())
        dispatch = FrozenModelDispatchSpec(assembly["dispatch_spec"].encode())
        if dispatch.sha256 != assembly["dispatch_hash"]:
            raise AdmissionDenied("CONTEXT_REGISTRATION_CORRUPT")
        facts = None
        if fallback_scheduler is not None:
            dispatch.require_sendable()
            facts = fallback_dispatch_facts(tx, fallback_scheduler, identity, row, attempt, request)
            self._basis_facts(tx, basis, fallback_scheduler.clock())
        elif scheduler is None:
            dispatch.require_sendable()
        else:
            facts = self._compaction_dispatch_facts(tx, request, row, attempt, basis, registered, dispatch, scheduler)
        self._dispatch_facts(tx, self._run(tx, basis.run_id), dispatch)
        self._request_binding(registered, manifest, step, role=row["role"], input_token_bound=row["input_bound"],
                              counter_version=row["counter_version"], dispatch=dispatch)
        if request["credential_ref"] != dispatch.document()["model_binding"]["credential_ref"]:
            raise AdmissionDenied("MODEL_DISPATCH_SPEC_MISMATCH")
        return basis, registered, manifest, dispatch, facts

    def tool_check(self, tx: SqliteUnitOfWork, request: dict[str, Any], config: dict[str, Any]) -> None:
        try:
            validate_model_document("ModelStepRequest", request)
        except ContractError as exc:
            raise AdmissionDenied("CONTEXT_MODEL_PROTOCOL_MISMATCH") from exc
        run = self._run(tx, request["context"]["run_id"])
        if loads(run["config_snapshot"]) != config:
            raise AdmissionDenied("CONTEXT_PROFILE_CONFLICT")
        exposure = self._exposure(tx, run, request["tool_exposure_ref"])
        if (exposure["catalog"] != request["tool_catalog"] or exposure["role"] != request["role"]
                or exposure["profile_digest"] != sha256(canonical_bytes(request["model_profile"])).hexdigest()):
            raise AdmissionDenied("CONTEXT_MODEL_EXPOSURE_MISMATCH")
