"""Trusted persisted local-index settings and original adopted-receipt lookup."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict
import os
from pathlib import Path
import stat
from threading import Event, RLock
from time import monotonic
from typing import Any
from uuid import uuid4

from contracts.validation import ContractError, loads
from devflow.infrastructure.private_directory import verify_private_directory
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.workspaces.policy import validate_relative_path
from devflow.runtime.local_index_bindings import IndexContextProvider, LocalIndexContext
from devflow.runtime.local_index_download import LocalIndexDownloader, verify_model_directory
from devflow.runtime.local_index_service import LocalIndexRecord, LocalIndexService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import StorageError
from devflow.tools.types import ToolRef
from devflow.workspaces.models import WorkspaceError
from devflow.tools.executor import ExecutionControl
from devflow.tools.index_queries import IndexWorkspace
from devflow.tools.local_embeddings import SemanticSearchSettings
from devflow.tools.validation import canonical_bytes, digest, validate_harness


class LocalIndexManagement:
    """Management only: no Run, model/tool call, workspace claim or authorization.

    Root invokes mutators from its trusted native settings boundary and retains
    async download until it drains. Status never discloses a selected local path.
    """

    def __init__(self, service: LocalIndexService, directory: Path, *,
            require_held: Callable[[], None], downloader: LocalIndexDownloader | None = None) -> None:
        self.service, self.directory, self._require_held = service, directory, require_held
        self._downloader = downloader or LocalIndexDownloader(directory, require_held=require_held)
        if self._downloader.directory != directory:
            raise ValueError("The original private management directory is required")
        self._lock = RLock()
        self._stop: Event | None = None
        self._download: dict[str, Any] = {"phase": "idle", "file": None,
            "received_bytes": 0, "total_bytes": service.status()["provisioning"]["download_size_bytes"],
            "error_code": None}
        self._enabled = False
        self._selected: str | None = None
        self._settings_revision = 0
        self._identity = verify_private_directory(directory)
        self._workspace = WindowsWorkspace(directory, max_file_bytes=16384)
        self._downloader.recover()
        self._load()
        service.configure(SemanticSearchSettings(self._enabled, self._selected))

    @property
    def database(self) -> SqliteDatabase:
        """Database identity used to bind this capability to the desktop session."""
        return self.service.database

    def _owned(self) -> None:
        self._require_held()
        verify_private_directory(self.directory, expected_identity=self._identity)

    def require_held(self) -> None:
        """Verify that the original private management directory is held."""
        self._owned()

    @property
    def ownership_guard(self) -> Callable[[], None]:
        """Original composition lease guard used for identity binding."""
        return self._require_held

    def _load(self) -> None:
        self._owned()
        path = self.directory / "settings.json"
        if not path.exists():
            return
        with self._workspace.locked_file("settings.json") as raw:
            if len(raw) > 16384:
                raise StorageError("INDEX_SETTINGS_CORRUPT")
            try:
                value = loads(raw)
            except ContractError as error:
                raise StorageError("INDEX_SETTINGS_CORRUPT") from error
        if (type(value) is not dict or set(value) != {"version", "enabled", "model_path", "revision"}
                or value["version"] != "local-index-settings.v1" or type(value["enabled"]) is not bool
                or value["model_path"] is not None and (type(value["model_path"]) is not str
                    or not 1 <= len(value["model_path"]) <= 4096)
                or type(value["revision"]) is not int or not 1 <= value["revision"] < 2 ** 53):
            raise StorageError("INDEX_SETTINGS_CORRUPT")
        self._enabled, self._selected, self._settings_revision = value["enabled"], value["model_path"], value["revision"]

    def _save(self, enabled: bool, selected: str | None) -> None:
        self._owned()
        value: dict[str, Any] = {"version": "local-index-settings.v1", "enabled": enabled,
            "model_path": selected, "revision": self._settings_revision + 1}
        raw = canonical_bytes(value, 16384)
        with self._workspace.directory():
            path = self.directory / "settings.json"
            if path.exists():
                info = path.stat(follow_symlinks=False)
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.is_symlink()
                        or getattr(info, "st_file_attributes", 0) & 0x400):
                    raise StorageError("INDEX_SETTINGS_CORRUPT")
            temporary = self.directory / ("settings-" + uuid4().hex + ".tmp")
            try:
                with temporary.open("xb") as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                self._owned()
                os.replace(temporary, path)
            finally:
                if temporary.exists():
                    temporary.unlink()
        self._enabled, self._selected, self._settings_revision = enabled, selected, value["revision"]

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {**self.service.status(), "model_selected": self._selected is not None,
                "settings_revision": self._settings_revision, "download": dict(self._download)}

    def _expected(self, revision: int | None) -> None:
        if revision is not None and (type(revision) is not int or revision != self._settings_revision):
            raise AdmissionDenied("INDEX_SETTINGS_REVISION_CONFLICT")

    def set_enabled(self, enabled: bool, *, expected_revision: int | None = None) -> dict[str, Any]:
        if type(enabled) is not bool:
            raise ContractError("Explicit index enablement is required", "INDEX_SETTINGS_INVALID")
        with self._lock:
            self._owned()
            self._expected(expected_revision)
            if self._stop is not None:
                raise AdmissionDenied("INDEX_MANAGEMENT_BUSY")
            self._save(enabled, self._selected)
            self.service.configure(SemanticSearchSettings(enabled, self._selected))
            return self.status()

    def select_model(self, selected_path: str, *, control: ExecutionControl,
                     expected_revision: int | None = None) -> dict[str, Any]:
        """Root supplies only the result of its trusted native file/directory picker."""
        if type(selected_path) is not str or not 1 <= len(selected_path) <= 4096:
            raise ContractError("Explicit native model selection is required", "INDEX_SETTINGS_INVALID")
        with self._lock:
            self._owned()
            self._expected(expected_revision)
            if self._stop is not None:
                raise AdmissionDenied("INDEX_MANAGEMENT_BUSY")
            try:
                path = verify_model_directory(Path(selected_path), control)
            except OSError as error:
                raise ContractError("Selected local model is unavailable", "INDEX_MODEL_NOT_READY") from error
            self._save(self._enabled, str(path))
            self.service.configure(SemanticSearchSettings(self._enabled, str(path)))
            return self.status()

    def cancel_download(self) -> dict[str, Any]:
        with self._lock:
            self._owned()
            if self._stop is not None and self._download["phase"] != "ready":
                self._stop.set()
            return self.status()

    async def download(self, *, confirmed: bool, control: ExecutionControl,
                       expected_revision: int | None = None) -> dict[str, Any]:
        if confirmed is not True:
            raise ContractError("Explicit native model confirmation is required", "INDEX_DOWNLOAD_CONFIRMATION_REQUIRED")
        with self._lock:
            self._owned()
            self._expected(expected_revision)
            if self._stop is not None:
                raise AdmissionDenied("INDEX_MANAGEMENT_BUSY")
            stop = Event()
            self._stop = stop
            self._download.update(phase="starting", received_bytes=0, error_code=None)
        bounded = ExecutionControl(min(control.deadline, monotonic() + 1800),
            lambda: stop.is_set() or control.stop_requested())

        def progress(value: dict[str, Any]) -> None:
            with self._lock:
                # Ready includes the atomic settings commit, not only file bytes.
                self._download.update(value | ({"phase": "verifying"} if value["phase"] == "ready" else {}))

        def provision() -> dict[str, Any]:
            path = self._downloader.download(confirmed=True, control=bounded, progress=progress)
            bounded.check()
            with self._lock:
                bounded.check()
                self._save(self._enabled, str(path))
                self.service.configure(SemanticSearchSettings(self._enabled, str(path)))
                self._download.update(phase="ready", error_code=None)
                return self.status()

        task = asyncio.create_task(asyncio.to_thread(provision))
        cancelled = False
        try:
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    cancelled = True
                    stop.set()
                except Exception:
                    break
            # A completed atomic management commit remains a completed fact if
            # cancellation arrives after that commit; it is never reported lost.
            return task.result()
        except BaseException as error:
            code = error.code if isinstance(error, ContractError) else (
                "TOOL_CANCELLED" if isinstance(error, asyncio.CancelledError) else "INDEX_DOWNLOAD_FAILED")
            with self._lock:
                self._download.update(phase="cancelled" if code == "TOOL_CANCELLED" else "failed", error_code=code)
            if cancelled:
                raise asyncio.CancelledError from error
            raise
        finally:
            with self._lock:
                self._stop = None


class LocalIndexReceiptReader:
    """Read only the original exact succeeded/adopted build call and artifacts."""

    def __init__(self, database: SqliteDatabase, service: LocalIndexService, build_tool: ToolRef) -> None:
        validate_harness("ToolRef", build_tool)
        if database is not service.database:
            raise ValueError("The original index artifact and receipt data domain is required")
        self._database, self._service = database, service
        self._artifacts = SqliteArtifactRegistry(database)
        self._tool = canonical_bytes(build_tool)

    @staticmethod
    def _record(value: Any) -> LocalIndexRecord:
        try:
            if type(value) is not dict or set(value) != set(LocalIndexRecord.__dataclass_fields__):
                raise ValueError("Invalid index receipt fields")
            identity = GraphIdentity(**value["identity"])
            validate_relative_path(value["scope"], directory=True)
            if (type(value["call_id"]) is not str or not 1 <= len(value["call_id"]) <= 128
                    or type(value["revision"]) is not str or not 1 <= len(value["revision"]) <= 128
                    or type(value["indexed_files"]) is not int or not 1 <= value["indexed_files"] <= 128
                    or type(value["configuration_revision"]) is not int or value["configuration_revision"] < 1):
                raise ValueError("Invalid index receipt values")
            snapshot, manifest = ArtifactRef(**value["snapshot_ref"]), ArtifactRef(**value["manifest_ref"])
            if (snapshot.classification != "restricted_raw" or manifest.classification != "restricted_raw"
                    or snapshot.size_bytes > 12 * 1048576 or manifest.size_bytes > 1048576):
                raise ValueError("Invalid bounded original index artifacts")
            return LocalIndexRecord(identity, value["call_id"], snapshot,
                manifest, value["revision"], value["scope"],
                value["indexed_files"], value["configuration_revision"])
        except (TypeError, ValueError, ContractError, WorkspaceError) as error:
            raise StorageError("INDEX_BUILD_RECEIPT_CORRUPT") from error

    def latest(self, identity: GraphIdentity, workspace: IndexWorkspace, *,
               authorize: Callable[[], None]) -> LocalIndexRecord | None:
        authorize()
        with self._database.snapshot() as reader:
            row = reader.execute("SELECT * FROM tool_calls WHERE run_id=? AND tool_ref=? "
                "AND operation='observe' AND status='succeeded' AND adopted=1 ORDER BY finished_at DESC,id DESC LIMIT 1",
                (identity.run_id, self._tool.decode())).fetchone()
        if row is None:
            return None
        try:
            if len(row["request"].encode("utf-8")) > 32768 or len(row["result"].encode("utf-8")) > 1048576:
                raise ValueError("Original build receipt exceeds its bound")
            request, result = loads(row["request"]), loads(row["result"])
            if (digest(request) != row["request_hash"] or request["operation"] != "observe"
                    or request["observation_profile"] != "local-index-build-v1"
                    or canonical_bytes(request["tool"]) != self._tool or request["call_id"] != row["id"]
                    or request["identity"]["run_id"] != identity.run_id
                    or request["identity"]["execution_epoch"] != row["execution_epoch"]
                    or row["execution_epoch"] > identity.execution_epoch or result["kind"] != "completed"
                    or result["outcome"] != "succeeded" or result["call_id"] != row["id"]
                    or canonical_bytes(result["tool"]) != self._tool):
                raise ValueError("Original build receipt binding differs")
            reference = ArtifactRef(**result["data_ref"])
            if reference.classification != "restricted_raw" or reference.size_bytes > 262144:
                raise ValueError("Invalid original build result")
            payload = loads(self._service.store.read_internal(reference, run_id=identity.run_id))
            if set(payload) != {"data", "error_code"} or payload["error_code"] is not None or set(payload["data"]) != {"index"}:
                raise ValueError("Invalid original build data")
            record = self._record(payload["data"]["index"])
            if (asdict(record.identity) != request["identity"] or record.call_id != row["id"]
                    or record.identity.graph_thread_id != identity.graph_thread_id
                    or record.identity.graph_version != identity.graph_version
                    or record.identity.state_schema_version != identity.state_schema_version
                    or record.scope != request["arguments"]["scope"]
                    or record.indexed_files != len(request["arguments"]["paths"])):
                raise ValueError("Index record differs from original build arguments")
            manifest = loads(self._service.store.read_internal(record.manifest_ref, run_id=identity.run_id))
            if (manifest["workspace"] != asdict(workspace) or manifest["identity"] != request["identity"]
                    or manifest["call_id"] != row["id"] or manifest["snapshot_ref"] != asdict(record.snapshot_ref)):
                raise ValueError("Index manifest differs from original workspace/build")
            for ref in (record.manifest_ref, record.snapshot_ref):
                registered = self._artifacts.get_artifact(ref.artifact_id)
                if registered is None or registered.run_id != identity.run_id or registered.reference != ref:
                    raise ValueError("Index artifact is not registered to original Run")
        except (KeyError, TypeError, ValueError, ContractError) as error:
            raise StorageError("INDEX_BUILD_RECEIPT_CORRUPT") from error
        authorize()
        return record

    def context_provider(self, workspace_for: Callable[[GraphIdentity], IndexWorkspace], *,
            authorize: Callable[[GraphIdentity], None]) -> IndexContextProvider:
        def context(identity: GraphIdentity) -> LocalIndexContext:
            authorize(identity)
            workspace = workspace_for(identity)
            return LocalIndexContext(identity, workspace, self._service,
                authorize=lambda: authorize(identity),
                record_reader=lambda: self.latest(identity, workspace, authorize=lambda: authorize(identity)))
        return context
