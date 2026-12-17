"""Explicit derived-index preparation inside the original runtime's authority."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
import hashlib
import hmac
from importlib.metadata import PackageNotFoundError
import secrets
from threading import RLock
from typing import Any, Literal, TypeVar

from contracts.validation import ContractError, loads, validate
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.workspaces.policy import validate_relative_path
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRecord, ArtifactRef, ArtifactRegistry
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import StorageError
from devflow.workspaces.models import FileSnapshot, WorkspaceError, WorkspacePort
from devflow.workspaces.policy import is_permitted_workspace_path
from devflow.tools.executor import ExecutionControl
from devflow.tools.index_queries import IndexQueryTools, IndexWorkspace, SemanticPage, SemanticQuery
from devflow.tools.local_embeddings import LocalEmbeddings, SemanticSearchSettings, offline_model_options
from devflow.tools.native_types import FileAccessGuard
from devflow.tools.semantic_index import IndexSource, LocalSemanticIndex
from devflow.tools.symbol_index import TreeSitterSymbols
from devflow.tools.validation import canonical_bytes


_MAX_FILES = 128
_MAX_SOURCE_BYTES = 8 * 1024 * 1024
_MAX_SNAPSHOT_BYTES = 12 * 1024 * 1024
_MAX_MANIFEST_BYTES = 1024 * 1024
_T = TypeVar("_T")


async def _worker(work: Callable[[], _T]) -> _T:
    task = asyncio.create_task(asyncio.to_thread(work))
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    result = task.result()
    if cancelled:
        raise asyncio.CancelledError
    return result


@dataclass(frozen=True, slots=True)
class LocalIndexRecord:
    identity: GraphIdentity
    call_id: str
    snapshot_ref: ArtifactRef
    manifest_ref: ArtifactRef
    revision: str
    scope: str
    indexed_files: int
    configuration_revision: int


@dataclass(frozen=True, slots=True)
class PreparedLocalIndex:
    record: LocalIndexRecord
    snapshot: ArtifactRecord
    manifest: ArtifactRecord
    proof: bytes


class _SelectedPathsIndex:
    def __init__(self, index: LocalSemanticIndex) -> None:
        self.index = index

    async def query(self, request: SemanticQuery, control: ExecutionControl) -> SemanticPage:
        page = await self.index.query(request, control)
        # An explicit path selection never proves exhaustive directory coverage.
        return replace(page, coverage=replace(page.coverage, complete=False))


class LocalIndexService:
    """Prepare and register a cache; never schedule or authorize its own work.

    The original owner supplies the exact invocation's current authority and
    ExecutionControl. Registration joins that owner's UoW and calls its original
    reservation recheck. No filesystem operation is started by a query or restore.
    """

    def __init__(self, database: SqliteDatabase, store: LocalArtifactStore) -> None:
        self.database, self.store = database, store
        self._artifacts = store.registry
        self._lock = RLock()
        self._key = secrets.token_bytes(32)
        self._revision = 0
        self._enabled = False
        self._model: LocalEmbeddings | None = None
        self._model_error: str | None = None

    @property
    def registry(self) -> ArtifactRegistry:
        """Committed artifact registration capability for index records."""
        return self._artifacts

    def configure(self, settings: SemanticSearchSettings) -> dict[str, Any]:
        """Trusted management input; run file verification in the retained worker."""
        if type(settings) is not SemanticSearchSettings:
            raise TypeError("An explicit local semantic setting is required")
        if type(settings.enabled) is not bool or (settings.model_path is not None and type(settings.model_path) is not str):
            raise ValueError("A boolean setting and optional explicit model path are required")
        model, error = None, None
        try:
            model = settings.create_embeddings()
        except ContractError as failure:
            error = failure.code
        except PackageNotFoundError:
            error = "INDEX_PROFILE_MISMATCH"
        with self._lock:
            self._enabled = settings.enabled
            self._model = model
            self._model_error = error
            self._revision += 1
            return self.status()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {"enabled": self._enabled, "model_ready": self._model is not None,
                "model_error_code": self._model_error,
                "configuration_revision": self._revision,
                "model_profile_sha256": None if self._model is None else self._model.profile_sha256,
                "provisioning": offline_model_options()}

    def _configuration(self) -> tuple[LocalEmbeddings, int]:
        with self._lock:
            if self._model is None:
                raise AdmissionDenied("INDEX_MODEL_NOT_READY" if self._enabled else "INDEX_DISABLED")
            return self._model, self._revision

    def _current(self, model: LocalEmbeddings, revision: int) -> None:
        with self._lock:
            if self._model is not model or self._revision != revision:
                raise AdmissionDenied("INDEX_CONFIGURATION_CHANGED")

    @staticmethod
    def _guard(guard: FileAccessGuard, control: ExecutionControl, scope: str) -> FileAccessGuard:
        def allowed(path: str, operation: Literal["list", "read"]) -> bool:
            control.check()
            validate_relative_path(path, directory=True)
            covered = scope == "." or path.casefold() == scope.casefold() or path.casefold().startswith(scope.casefold() + "/")
            return covered and is_permitted_workspace_path(path) and guard(path, operation) is True
        return allowed

    @staticmethod
    def _source(workspace: WorkspacePort, identity: IndexWorkspace, path: str,
                guard: FileAccessGuard, control: ExecutionControl) -> tuple[IndexSource, FileSnapshot]:
        if not guard(path, "read"):
            raise WorkspaceError("FILE_ACCESS_DENIED", "Index source is outside the current authorized scope")
        control.check()
        observation = workspace.inspect_file(path)
        control.check()
        value, content = observation.snapshot, observation.content
        if (value.root_identity != identity.root_identity or value.path != path or not value.exists
                or value.identity is None or type(content) is not bytes or value.size != len(content)
                or value.sha256 != hashlib.sha256(content).hexdigest()):
            raise WorkspaceError("FILE_OBSERVATION_INVALID", "Index source does not match its original workspace observation")
        if len(content) > _MAX_SOURCE_BYTES:
            raise WorkspaceError("TOOL_SCAN_LIMIT", "Index source exceeds the selected byte bound")
        if not guard(path, "read"):
            raise WorkspaceError("FILE_ACCESS_DENIED", "Index source authority changed during reading")
        return IndexSource(path, content, value.sha256), value

    async def prepare_build(self, identity: GraphIdentity, call_id: str, workspace: WorkspacePort,
            index_workspace: IndexWorkspace, *, paths: tuple[str, ...], scope: str,
            access_guard: FileAccessGuard, control: ExecutionControl,
            authorize: Callable[[], None]) -> PreparedLocalIndex:
        """Build only explicit paths after original job admission; no directory scan."""
        validate("common.schema.json", call_id, "Id", version=2)
        validate_relative_path(scope, directory=True)
        if (type(paths) is not tuple or not 1 <= len(paths) <= _MAX_FILES
                or any(type(path) is not str or not 1 <= len(path) <= 1024 for path in paths)
                or len({path.casefold() for path in paths}) != len(paths)
                or not callable(access_guard) or not callable(authorize)):
            raise AdmissionDenied("INDEX_SCOPE_INVALID")
        for path in paths:
            validate_relative_path(path)
        model, revision = self._configuration()
        guard = self._guard(access_guard, control, scope)
        authorize()
        if not guard(scope, "list"):
            raise WorkspaceError("FILE_ACCESS_DENIED", "Index build scope is not authorized")

        def collect() -> tuple[tuple[IndexSource, ...], tuple[FileSnapshot, ...]]:
            sources, observations = [], []
            size = 0
            for path in sorted(paths):
                source, observed = self._source(workspace, index_workspace, path, guard, control)
                sources.append(source)
                observations.append(observed)
                size += len(source.content)
                if size > _MAX_SOURCE_BYTES:
                    raise WorkspaceError("TOOL_SCAN_LIMIT", "Index sources exceed the aggregate byte bound")
            return tuple(sources), tuple(observations)

        sources, observations = await _worker(collect)
        index = await LocalSemanticIndex.build(index_workspace, sources, model, control,
            access_guard=guard, scope=scope)
        try:
            self._current(model, revision)
            authorize()

            def verify_sources() -> None:
                for original in observations:
                    _, current = self._source(workspace, index_workspace, original.path, guard, control)
                    if current != original:
                        raise WorkspaceError("INDEX_SOURCE_CHANGED", "Index source changed before cache publication")

            await _worker(verify_sources)
            control.check()
            raw = index.snapshot()
            if len(raw) > _MAX_SNAPSHOT_BYTES:
                raise AdmissionDenied("INDEX_SNAPSHOT_LIMIT")
            snapshot = await _worker(lambda: self.store.publish_raw(identity.run_id, raw))
            document = {"version": "local-index.v1", "identity": asdict(identity), "call_id": call_id,
                "workspace": asdict(index_workspace), "scope": scope, "revision": index.revision,
                "configuration_revision": revision, "profile": asdict(index.profile),
                "snapshot_ref": asdict(snapshot.reference), "sources": [asdict(item) for item in observations],
                "coverage": "explicit-paths", "atomic_snapshot": False}
            encoded = canonical_bytes(document, _MAX_MANIFEST_BYTES)
            manifest = await _worker(lambda: self.store.publish_raw(identity.run_id, encoded))
            self._current(model, revision)
            control.check()
            authorize()
            record = LocalIndexRecord(identity, call_id, snapshot.reference, manifest.reference,
                index.revision, scope, len(sources), revision)
            signature = hmac.digest(self._key, canonical_bytes(asdict(record)), "sha256")
            return PreparedLocalIndex(record, snapshot, manifest, signature)
        finally:
            index.close()

    def register(self, tx: SqliteUnitOfWork, prepared: PreparedLocalIndex, *,
            recheck: Callable[[SqliteUnitOfWork], None], created_at: str) -> LocalIndexRecord:
        """Stage both artifacts in the original result UoW, without committing it."""
        if type(prepared) is not PreparedLocalIndex or not callable(recheck):
            raise AdmissionDenied("INDEX_PREFLIGHT_REQUIRED")
        record = prepared.record
        expected = hmac.digest(self._key, canonical_bytes(asdict(record)), "sha256")
        if (not hmac.compare_digest(prepared.proof, expected)
                or prepared.snapshot.reference != record.snapshot_ref or prepared.manifest.reference != record.manifest_ref
                or prepared.snapshot.run_id != record.identity.run_id or prepared.manifest.run_id != record.identity.run_id):
            raise AdmissionDenied("INDEX_PREFLIGHT_REQUIRED")
        with self._lock:
            if self._model is None or self._revision != record.configuration_revision:
                raise AdmissionDenied("INDEX_CONFIGURATION_CHANGED")
            recheck(tx)
            self._artifacts.register(tx, prepared.snapshot, kind="local_index_snapshot", created_at=created_at)
            self._artifacts.register(tx, prepared.manifest, kind="local_index_manifest", created_at=created_at)
        return record

    def query_tools(self, run_id: str, workspace: WorkspacePort, index_workspace: IndexWorkspace, *,
            access_guard: FileAccessGuard, control: ExecutionControl, record: LocalIndexRecord | None = None,
            symbols: bool = False, max_total_read_bytes: int = 16777216,
            max_result_bytes: int = 220000) -> IndexQueryTools:
        """Open a committed cache with current guards; never build or download."""
        index = None
        if record is not None and type(record) is not LocalIndexRecord:
            raise AdmissionDenied("INDEX_RECORD_INVALID")
        guard = self._guard(access_guard, control, "." if record is None else record.scope)
        if record is not None:
            model, revision = self._configuration()
            if record.identity.run_id != run_id:
                raise AdmissionDenied("INDEX_RUN_MISMATCH")
            if (record.manifest_ref.classification != "restricted_raw" or record.manifest_ref.size_bytes > _MAX_MANIFEST_BYTES
                    or record.snapshot_ref.classification != "restricted_raw" or record.snapshot_ref.size_bytes > _MAX_SNAPSHOT_BYTES
                    or type(record.indexed_files) is not int or not 1 <= record.indexed_files <= _MAX_FILES):
                raise AdmissionDenied("INDEX_RECORD_INVALID")
            raw = self.store.read_internal(record.manifest_ref, run_id=run_id)
            document = loads(raw)
            if (type(document) is not dict or set(document) != {"version", "identity", "call_id", "workspace", "scope",
                    "revision", "configuration_revision", "profile", "snapshot_ref", "sources", "coverage", "atomic_snapshot"}
                    or len(raw) > _MAX_MANIFEST_BYTES or document.get("version") != "local-index.v1"
                    or document.get("identity") != asdict(record.identity) or document.get("call_id") != record.call_id
                    or document.get("workspace") != asdict(index_workspace) or document.get("revision") != record.revision
                    or document.get("scope") != record.scope or document.get("snapshot_ref") != asdict(record.snapshot_ref)
                    or document.get("configuration_revision") != record.configuration_revision
                    or type(document.get("sources")) is not list or len(document["sources"]) != record.indexed_files
                    or document["coverage"] != "explicit-paths" or document["atomic_snapshot"] is not False):
                raise StorageError("INDEX_RECORD_CORRUPT")
            snapshot = self.store.read_internal(record.snapshot_ref, run_id=run_id)
            if len(snapshot) > _MAX_SNAPSHOT_BYTES:
                raise StorageError("INDEX_RECORD_CORRUPT")
            self._current(model, revision)
            original_guard = guard

            def current_guard(path: str, operation: Literal["list", "read"]) -> bool:
                self._current(model, revision)
                return original_guard(path, operation)

            guard = current_guard
            index = LocalSemanticIndex.restore(snapshot, record.snapshot_ref.sha256, index_workspace, model, access_guard=guard)
            if index.revision != record.revision or document.get("profile") != asdict(index.profile):
                index.close()
                raise StorageError("INDEX_RECORD_CORRUPT")
        parser = TreeSitterSymbols() if symbols else None
        try:
            return IndexQueryTools(workspace, index_workspace, access_guard=guard,
                semantic_profile=None if index is None else index.profile,
                semantic_index=None if index is None else _SelectedPathsIndex(index),
                symbol_profile=None if parser is None else parser.profile, symbol_index=parser,
                max_total_read_bytes=max_total_read_bytes, max_result_bytes=max_result_bytes)
        except BaseException:
            if index is not None:
                index.close()
            raise
