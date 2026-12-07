"""Trusted desktop composition and ownership of the backend process lifetime."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack, closing
from pathlib import Path
import sqlite3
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
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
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
CAPABILITIES = ("desktop.lifecycle", "projection.read", "run.observe", "workbench.read", "workbench.create")

_CHECKPOINT_DDL = {
    "checkpoints": """CREATE TABLE checkpoints (
        thread_id TEXT NOT NULL,
        checkpoint_ns TEXT NOT NULL DEFAULT '',
        checkpoint_id TEXT NOT NULL,
        parent_checkpoint_id TEXT,
        type TEXT,
        checkpoint BLOB,
        metadata BLOB,
        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
    )""",
    "writes": """CREATE TABLE writes (
        thread_id TEXT NOT NULL,
        checkpoint_ns TEXT NOT NULL DEFAULT '',
        checkpoint_id TEXT NOT NULL,
        task_id TEXT NOT NULL,
        task_path TEXT NOT NULL DEFAULT '',
        idx INTEGER NOT NULL,
        channel TEXT NOT NULL,
        type TEXT,
        value BLOB,
        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
    )""",
}


def _private_file(path: Path) -> None:
    if path.exists() or path.is_symlink():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or getattr(info, "st_file_attributes", 0) & 0x400:
            raise StorageError("Storage file is not an ordinary private file")


def _checkpoint_preflight(path: Path) -> None:
    """Reject incompatible stores before the saver can change WAL or create tables."""
    _private_file(path)
    if not path.exists() or path.stat().st_size == 0:
        return
    # Supported saver 3.1.3 signatures: type, NOT NULL, default, PK ordinal.
    identity_columns = {"thread_id": ("TEXT", 1, None, 1),
                        "checkpoint_ns": ("TEXT", 1, "''", 2),
                        "checkpoint_id": ("TEXT", 1, None, 3)}
    expected = {
        "checkpoints": {**identity_columns, "parent_checkpoint_id": ("TEXT", 0, None, 0),
                        "type": ("TEXT", 0, None, 0), "checkpoint": ("BLOB", 0, None, 0),
                        "metadata": ("BLOB", 0, None, 0)},
        "writes": {**identity_columns, "task_id": ("TEXT", 1, None, 4),
                   "task_path": ("TEXT", 1, "''", 0), "idx": ("INTEGER", 1, None, 5),
                   "channel": ("TEXT", 1, None, 0), "type": ("TEXT", 0, None, 0),
                   "value": ("BLOB", 0, None, 0)},
    }
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, isolation_level=None)) as connection:
        connection.execute("BEGIN")
        if connection.execute("PRAGMA user_version").fetchone()[0] != 0:
            raise MigrationError("Unsupported checkpoint version")
        objects = connection.execute("SELECT type,name,tbl_name,sql FROM sqlite_master").fetchall()
        if not objects:
            return
        tables = {row[1] for row in objects if row[0] == "table"}
        if tables != set(expected) or any(row[0] not in ("table", "index") for row in objects):
            raise MigrationError("Foreign or unsupported checkpoint database")
        # PRAGMAs omit CHECK and conflict clauses. Only the pinned saver's full
        # definitions are supported; whitespace has no semantic role in these DDLs.
        for kind, name, _, sql in objects:
            if kind == "table" and " ".join(sql.split()) != " ".join(_CHECKPOINT_DDL[name].split()):
                raise MigrationError("Unsupported checkpoint table definition")
        for name, columns in expected.items():
            actual = {row[1]: tuple(row[2:6]) for row in connection.execute(f"PRAGMA table_xinfo({name})") if row[6] == 0}
            table = next(row for row in connection.execute("PRAGMA table_list") if row[0] == "main" and row[1] == name)
            if actual != columns or table[3:] != (len(columns), 0, 0):
                raise MigrationError("Unsupported checkpoint table version")
            indexes = connection.execute(f"PRAGMA index_list({name})").fetchall()
            if (len(indexes) != 1 or indexes[0][1:] != (f"sqlite_autoindex_{name}_1", 1, "pk", 0)
                    or connection.execute(f"PRAGMA foreign_key_list({name})").fetchall()):
                raise MigrationError("Unsupported checkpoint identity constraints")
            keys = [row for row in connection.execute(f"PRAGMA index_xinfo(sqlite_autoindex_{name}_1)") if row[5]]
            ordered = sorted((spec[3], column) for column, spec in columns.items() if spec[3])
            if [(row[2], row[3], row[4]) for row in keys] != [(column, 0, "BINARY") for _, column in ordered]:
                raise MigrationError("Unsupported checkpoint primary key")
        if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise StorageError("Checkpoint integrity check failed")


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
        lease = stack.enter_context(DataDirectoryLease(data_directory))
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
        _checkpoint_preflight(checkpoint_path)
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
                                         observation=ObservationApi(RunQueries(database)), workbench=workbench).start()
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
