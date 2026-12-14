"""The pinned SQLite layout shared by initialization and opaque backup copying."""

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path
import shutil
import sqlite3
import stat
from tempfile import TemporaryDirectory

import aiosqlite

from devflow.application.common.errors import StorageError


CHECKPOINT_DDL = {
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


def _normalized(sql: str) -> str:
    return " ".join(sql.replace(")", " ) ").replace("(", " ( ").replace(",", " , ").split())


def check_layout(objects: list[tuple[str, str, str, str | None]], user_version: int,
                 application_id: int = 0, *, allow_empty: bool = False) -> bool:
    if (version("langgraph-checkpoint-sqlite") != "3.1.3"
            or user_version != 0 or application_id != 0):
        raise RuntimeError("Unsupported checkpoint layout version")
    if not objects and allow_empty:
        return False
    expected = {(name, "table") for name in CHECKPOINT_DDL}
    expected.update(("sqlite_autoindex_" + name + "_1", "index") for name in CHECKPOINT_DDL)
    if len(objects) != 4 or {(row[1], row[0]) for row in objects} != expected:
        raise RuntimeError("Unsupported checkpoint layout")
    for kind, name, table, sql in objects:
        if kind == "table":
            if table != name or sql is None or _normalized(sql) != _normalized(CHECKPOINT_DDL[name]):
                raise RuntimeError("Unsupported checkpoint layout")
        elif sql is not None or name != "sqlite_autoindex_" + table + "_1" or table not in CHECKPOINT_DDL:
            raise RuntimeError("Unsupported checkpoint layout")
    return True


async def inspect_layout(conn: aiosqlite.Connection, *, allow_empty: bool = False) -> bool:
    async with conn.execute("PRAGMA user_version") as cursor:
        user_version = await cursor.fetchone()
    async with conn.execute("PRAGMA application_id") as cursor:
        application_id = await cursor.fetchone()
    async with conn.execute("SELECT type,name,tbl_name,sql FROM sqlite_master LIMIT 5") as cursor:
        objects = await cursor.fetchall()
    if user_version is None or application_id is None:
        raise RuntimeError("Checkpoint layout identity is missing")
    return check_layout([tuple(row) for row in objects], user_version[0], application_id[0],
                        allow_empty=allow_empty)


class ReadOnlyPreflight:
    """Inspect before SQLite can recover a journal or create source WAL sidecars.

    Normally immutable mode reads the main file directly. A surviving WAL must
    be interpreted by SQLite on a private copy, since immutable mode ignores it.
    The caller holds the store lease throughout inspection and actual cleanup.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self.connection: sqlite3.Connection | None = None
        self.directory: TemporaryDirectory[str] | None = None

    @staticmethod
    def _identity(path: Path) -> tuple[int, int, int, int, int] | None:
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode):
            raise StorageError("Checkpoint source is not a regular file")
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    def inspect(self) -> None:
        try:
            check_layout([], 0, allow_empty=True)
            wal = Path(str(self.path) + "-wal")
            journal = Path(str(self.path) + "-journal")
            paths = (self.path, wal, journal, Path(str(self.path) + "-shm"))
            before = tuple(self._identity(path) for path in paths)
            if before[2] is not None and before[2][2]:
                raise StorageError("Checkpoint rollback journal requires explicit recovery")
            if before[0] is None:
                if any(item is not None for item in before[1:]):
                    raise StorageError("Checkpoint sidecar has no main database")
                return
            target, options = self.path, "?mode=ro&immutable=1"
            if before[1] is not None and before[1][2]:
                self.directory = TemporaryDirectory(prefix=".checkpoint-preflight-", dir=self.path.parent)
                target = Path(self.directory.name) / "checkpoints.sqlite3"
                shutil.copyfile(self.path, target)
                shutil.copyfile(wal, Path(str(target) + "-wal"))
                options = "?mode=ro"
            if tuple(self._identity(path) for path in paths) != before:
                raise StorageError("Checkpoint files changed during preflight")
            self.connection = sqlite3.connect(target.as_uri() + options, uri=True, check_same_thread=False)
            conn = self.connection
            conn.execute("BEGIN")
            check_layout(conn.execute("SELECT type,name,tbl_name,sql FROM sqlite_master LIMIT 5").fetchall(),
                         conn.execute("PRAGMA user_version").fetchone()[0],
                         conn.execute("PRAGMA application_id").fetchone()[0], allow_empty=True)
            if conn.execute("PRAGMA quick_check(1)").fetchall() != [("ok",)]:
                raise RuntimeError("Checkpoint integrity check failed")
            if tuple(self._identity(path) for path in paths) != before:
                raise StorageError("Checkpoint files changed during preflight")
        except (sqlite3.Error, OSError, RuntimeError) as error:
            raise StorageError("Checkpoint read-only preflight rejected") from error

    def close(self) -> None:
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        if self.directory is not None:
            self.directory.cleanup()
            self.directory = None


async def initialize_layout(conn: aiosqlite.Connection) -> None:
    """Reject foreign schemas before writes; create only an empty unowned store."""
    try:
        if conn.in_transaction:
            raise RuntimeError("Checkpoint initialization requires a committed connection")
        await inspect_layout(conn, allow_empty=True)
        async with conn.execute("PRAGMA quick_check(1)") as cursor:
            integrity = await cursor.fetchall()
        if [tuple(row) for row in integrity] != [("ok",)]:
            raise RuntimeError("Checkpoint integrity check failed")
        # Recheck after acquiring SQLite's writer lock. No SDK setup or implicit
        # legacy migration may run before or instead of this transaction.
        async with conn.execute("BEGIN IMMEDIATE"):
            pass
        try:
            if not await inspect_layout(conn, allow_empty=True):
                for sql in CHECKPOINT_DDL.values():
                    async with conn.execute(sql):
                        pass
            await inspect_layout(conn)
            await conn.commit()
        except BaseException as error:
            try:
                await conn.rollback()
            except BaseException:
                error.add_note("Checkpoint initialization rollback did not complete")
            raise
        async with conn.execute("PRAGMA journal_mode=WAL") as cursor:
            mode = await cursor.fetchone()
        if mode is None or mode[0] != "wal":
            raise RuntimeError("Checkpoint WAL mode is unavailable")
    except (sqlite3.Error, RuntimeError) as error:
        raise StorageError("Checkpoint initialization rejected") from error
