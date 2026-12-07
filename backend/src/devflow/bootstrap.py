"""Trusted desktop composition and ownership of the backend process lifetime."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from pathlib import Path
import stat
import sys
from uuid import uuid4

import contracts
from devflow.api.content import ProjectionContentService
from devflow.api.desktop import DesktopSession, DrainFacts
from devflow.api.owner import OwnerWatch
from devflow.api.observation import ObservationApi
from devflow.api.pipe import write_listening_pipe
from devflow.api.server import DesktopHttpServer
from devflow.api.workbench import WorkbenchApi
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
from devflow.infrastructure.checkpoints.layout import ReadOnlyPreflight
from devflow.infrastructure.checkpoints.sqlite import _StoreLease, open_checkpoint_store
from devflow.infrastructure.execution.windows import WindowsExecutionBackend
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.health import HealthGate
from devflow.runtime.queries import RunQueries
from devflow.runtime.ports.artifacts import ArtifactAccessDenied
from devflow.runtime.ports.storage import MigrationError, StorageError
from devflow.workspaces.registration import WindowsWorkspaceObserver


VERSIONS = {"api": 2, "event": 2, "hitl": 1, "question": 1, "tools": 2, "graph": 1}
CAPABILITIES = ("desktop.lifecycle", "projection.read", "run.observe", "workbench.read", "workbench.create", "artifacts.read")

# An unsuccessful close cannot release ownership. Keep both the actual
# inspection and its leases reachable until process teardown or verified cleanup.
_FAILED_CHECKPOINT_PREFLIGHTS: list[tuple[_StoreLease, ReadOnlyPreflight, DataDirectoryLease | None]] = []


def _private_file(path: Path) -> None:
    if path.exists() or path.is_symlink():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or getattr(info, "st_file_attributes", 0) & 0x400:
            raise StorageError("Storage file is not an ordinary private file")


def _checkpoint_preflight(path: Path, *, directory_lease: DataDirectoryLease | None = None) -> None:
    """Reject incompatible stores before the saver can change WAL or create tables."""
    path = path.absolute()
    for suffix in ("", "-wal", "-shm", "-journal", ".driver.lock"):
        _private_file(Path(str(path) + suffix))
    if directory_lease is not None:
        directory_lease.require_held()
    inspection = ReadOnlyPreflight(path)
    lease = _StoreLease(path.with_name(path.name + ".driver.lock"))
    try:
        try:
            inspection.inspect()
            lease.require_held()
        except StorageError as error:
            raise MigrationError("Foreign or unsupported checkpoint database") from error
    finally:
        try:
            inspection.close()
            lease.close()
        except BaseException:
            _FAILED_CHECKPOINT_PREFLIGHTS.append((lease, inspection, directory_lease))
            raise


def _close_directory_lease(lease: DataDirectoryLease) -> None:
    if not any(directory is lease for _, _, directory in _FAILED_CHECKPOINT_PREFLIGHTS):
        lease.close()


class _ProjectionAccess:
    def __init__(self, session: DesktopSession, database: SqliteDatabase) -> None:
        self._session, self._database = session, database

    def authenticate(self, authorization: str | None) -> None:
        self._session.authenticate(authorization)

    def require_run_access(self, run_id: str) -> None:
        with self._database.snapshot() as connection:
            if connection.execute("SELECT 1 FROM runs WHERE id=?", (run_id,)).fetchone() is None:
                raise ArtifactAccessDenied("Run is unavailable in this application profile")


async def run_desktop(data_directory: Path, startup_document: bytes, *, owner_watch: OwnerWatch | None = None) -> None:
    """The main process supplies the trusted directory and exclusive pipe request.

    This composition exposes lifecycle/projection/observation capabilities. Execution APIs
    are added only when their complete runtime use cases are wired here.
    """
    health = HealthGate()
    exit_requested = asyncio.Event()
    async with AsyncExitStack() as stack:
        lease = DataDirectoryLease(data_directory).__enter__()
        stack.callback(_close_directory_lease, lease)
        owner_task: asyncio.Task[str] | None = None
        if owner_watch is not None:
            owner_watch.require_alive()
            owner_task = asyncio.create_task(owner_watch.wait_lost(lambda: health.hold("desktop_owner_lost")))

            async def close_owner() -> None:
                owner_task.cancel()
                try:
                    await owner_task
                except asyncio.CancelledError:
                    pass
                finally:
                    owner_watch.close()

            stack.push_async_callback(close_owner)
        for name in ("business.sqlite3", "business.sqlite3-wal", "business.sqlite3-shm",
                     "checkpoints.sqlite3", "checkpoints.sqlite3-wal", "checkpoints.sqlite3-shm",
                     "checkpoints.sqlite3.driver.lock"):
            _private_file(lease.directory / name)
        checkpoint_path = lease.directory / "checkpoints.sqlite3"
        _checkpoint_preflight(checkpoint_path, directory_lease=lease)
        database = SqliteDatabase(lease.directory / "business.sqlite3")
        database.initialize()
        artifacts_path = lease.directory / "artifacts"
        artifacts_path.mkdir(exist_ok=True)
        registry = SqliteArtifactRegistry(database)
        store = LocalArtifactStore(artifacts_path, registry, catalog_registry=SqliteCatalogArtifactRegistry(database))
        saver = await stack.enter_async_context(open_checkpoint_store(checkpoint_path))
        # No process-capable Gateway is installed in this composition yet.
        supervisor = WindowsExecutionBackend(verify_reservation=lambda reservation: False)
        stack.callback(supervisor.close)

        async def stop_local() -> DrainFacts:
            await asyncio.to_thread(supervisor.close)
            await saver.close()
            # All current publishers are synchronous and no execution driver was
            # created by this composition. Persistent reservations are checked
            # independently by DesktopLifecycle before it reports safe exit.
            return DrainFacts(True, True, True, True, True, True, True)

        lifecycle = DesktopLifecycle(database, health, lease, stop_local, instance_id="backend_" + uuid4().hex)
        lifecycle.reconcile()
        capabilities = CAPABILITIES + (("desktop.owner_watch",) if owner_watch is not None else ())
        session = DesktopSession(health, lifecycle, versions=VERSIONS, capabilities=capabilities, owner_watch=owner_watch)
        content = ProjectionContentService(_ProjectionAccess(session, database), registry, store)
        workspace_observer = WindowsWorkspaceObserver(protected_roots=(
            lease.directory, Path(__file__).resolve().parents[1],
            Path(contracts.__file__).resolve().parent, Path(sys.executable).resolve().parent,
        ))
        workbench = WorkbenchApi(database, health, observe_root=workspace_observer)
        server = await DesktopHttpServer(session, content, on_safe_response=exit_requested.set,
                                         observation=ObservationApi(RunQueries(database), artifacts_enabled=True, health=health),
                                         workbench=workbench).start()
        stack.push_async_callback(server.close)
        response = session.accept_startup(startup_document, host=server.host, port=server.port)
        write_listening_pipe(sys.stdout.buffer, response, protocol_version=2 if owner_watch is not None else 1)
        try:
            if owner_task is None:
                await exit_requested.wait()
            else:
                exit_task = asyncio.create_task(exit_requested.wait())
                try:
                    await asyncio.wait((exit_task, owner_task), return_when=asyncio.FIRST_COMPLETED)
                    if owner_task.done():
                        owner_task.result()
                        session.owner_lost()
                finally:
                    exit_task.cancel()
                    try:
                        await exit_task
                    except asyncio.CancelledError:
                        pass
        finally:
            health.hold("backend_exit")
            await lifecycle.wait_shutdown()
