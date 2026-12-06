"""Copy the pinned saver layout without decoding checkpoint or pending-write data."""

from __future__ import annotations

from importlib.metadata import version
from collections.abc import Callable
import asyncio
import math
import os
from pathlib import Path
import sqlite3
import stat
import time

import aiosqlite

from devflow.runtime.ports.checkpoint_backup import CheckpointBackupError
from devflow.runtime.ports.storage import StorageError


class BackupBudget:
    def __init__(self, max_bytes: int, timeout_seconds: float) -> None:
        if type(max_bytes) is not int or not 0 < max_bytes <= 256 * 1024 * 1024:
            raise ValueError("Checkpoint backup max_bytes must be in [1, 268435456]")
        if (type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                or not 0 < timeout_seconds <= 60):
            raise ValueError("Checkpoint backup timeout_seconds must be in (0, 60]")
        self.max_bytes = max_bytes
        self.deadline = time.monotonic() + timeout_seconds
        self.interrupted = False

    def check(self) -> None:
        if time.monotonic() >= self.deadline:
            raise CheckpointBackupError("CHECKPOINT_BACKUP_TIMEOUT")

    def size(self, size: int) -> None:
        if size > self.max_bytes:
            raise CheckpointBackupError("CHECKPOINT_BACKUP_LIMIT")

    def progress(self) -> int:
        try:
            self.check()
        except CheckpointBackupError:
            self.interrupted = True
            return 1
        return 0

    def source_error(self, error: BaseException) -> None:
        if (isinstance(error, sqlite3.Error) and self.interrupted
                and getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT):
            raise CheckpointBackupError("CHECKPOINT_BACKUP_TIMEOUT") from error
        raise StorageError("CHECKPOINT_BACKUP_SOURCE_READ_FAILED") from error


_DDL = {
    "checkpoints": """CREATE TABLE checkpoints (
        thread_id TEXT NOT NULL, checkpoint_ns TEXT NOT NULL DEFAULT '',
        checkpoint_id TEXT NOT NULL, parent_checkpoint_id TEXT, type TEXT,
        checkpoint BLOB, metadata BLOB,
        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id))""",
    "writes": """CREATE TABLE writes (
        thread_id TEXT NOT NULL, checkpoint_ns TEXT NOT NULL DEFAULT '',
        checkpoint_id TEXT NOT NULL, task_id TEXT NOT NULL,
        task_path TEXT NOT NULL DEFAULT '', idx INTEGER NOT NULL,
        channel TEXT NOT NULL, type TEXT, value BLOB,
        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx))""",
}


def _normalized(sql: str) -> str:
    return " ".join(sql.replace(")", " ) ").replace("(", " ( ").replace(",", " , ").split())


def _check_layout(objects: list[tuple[str, str, str, str | None]], user_version: int) -> None:
    if version("langgraph-checkpoint-sqlite") != "3.1.3" or user_version != 0:
        raise RuntimeError("Unsupported checkpoint backup layout")
    expected = {(name, "table") for name in _DDL}
    expected.update(("sqlite_autoindex_" + name + "_1", "index") for name in _DDL)
    if len(objects) != 4 or {(row[1], row[0]) for row in objects} != expected:
        raise RuntimeError("Unsupported checkpoint backup layout")
    for kind, name, table, sql in objects:
        if kind == "table":
            if table != name or sql is None or _normalized(sql) != _normalized(_DDL[name]):
                raise RuntimeError("Unsupported checkpoint backup layout")
        elif sql is not None or name != "sqlite_autoindex_" + table + "_1" or table not in _DDL:
            raise RuntimeError("Unsupported checkpoint backup layout")


async def verify_source(conn: aiosqlite.Connection, path: str,
                        budget: BackupBudget | None = None) -> None:
    try:
        await _verify_source(conn, path)
    except (sqlite3.Error, OSError) as error:
        if budget is not None:
            budget.source_error(error)
        raise StorageError("CHECKPOINT_BACKUP_SOURCE_READ_FAILED") from error
    except RuntimeError as error:
        raise StorageError(str(error)) from error


async def _verify_source(conn: aiosqlite.Connection, path: str) -> None:
    if conn.in_transaction:
        raise RuntimeError("Checkpoint backup requires a committed source")
    async with conn.execute("PRAGMA database_list") as cursor:
        databases = list(await cursor.fetchall())
    main = [row for row in databases if row[1] == "main"]
    if (len(main) != 1 or str(Path(main[0][2]).resolve()) != path
            or any(row[1] != "main" and (row[1] != "temp" or row[2] != "") for row in databases)):
        raise RuntimeError("Checkpoint backup source does not match its bound store")
    # quick_check initializes SQLite's empty internal temp database.
    if any(row[1] == "temp" for row in databases):
        async with conn.execute("SELECT 1 FROM sqlite_temp_master LIMIT 1") as cursor:
            if await cursor.fetchone() is not None:
                raise RuntimeError("Unsupported checkpoint temporary objects")
    async with conn.execute("PRAGMA user_version") as cursor:
        row = await cursor.fetchone()
    async with conn.execute("SELECT type,name,tbl_name,sql FROM sqlite_master LIMIT 5") as cursor:
        objects = await cursor.fetchall()
    if row is None:
        raise RuntimeError("Checkpoint backup has no layout version")
    _check_layout([tuple(item) for item in objects], row[0])


def _regular(info: os.stat_result) -> bool:
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _verify_target(path: Path, descriptor: int) -> None:
    opened, current = os.fstat(descriptor), path.lstat()
    if (not _regular(opened) or not _regular(current)
            or (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino)):
        raise RuntimeError("Checkpoint backup target identity changed")


def create_target(path: Path) -> tuple[sqlite3.Connection, int]:
    if not path.is_absolute():
        raise ValueError("Checkpoint backup target must be absolute")
    for parent in reversed(path.parents):
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
            raise RuntimeError("Checkpoint backup target directory is unsafe")
    for suffix in ("-wal", "-shm", "-journal"):
        if os.path.lexists(str(path) + suffix):
            raise FileExistsError("Checkpoint backup target has existing SQLite sidecars")
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
                         | getattr(os, "O_NOFOLLOW", 0), 0o600)
    connection = None
    try:
        _verify_target(path, descriptor)
        connection = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None,
                                     check_same_thread=False, timeout=0)
        _verify_target(path, descriptor)
        return connection, descriptor
    except BaseException:
        try:
            if connection is not None:
                connection.close()
        finally:
            os.close(descriptor)
        raise


def verify_target(connection: sqlite3.Connection, path: Path, descriptor: int,
                  budget: BackupBudget) -> None:
    budget.check()
    connection.set_progress_handler(budget.progress, 1000)
    if connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
        raise RuntimeError("Checkpoint backup target is not standalone")
    _check_layout(connection.execute("SELECT type,name,tbl_name,sql FROM sqlite_master LIMIT 5").fetchall(),
                  connection.execute("PRAGMA user_version").fetchone()[0])
    if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise RuntimeError("Checkpoint backup target failed SQLite integrity checking")
    _verify_target(path, descriptor)
    budget.size(os.fstat(descriptor).st_size)
    budget.check()
    os.fsync(descriptor)
    budget.check()


def close_target(connection: sqlite3.Connection, descriptor: int) -> None:
    try:
        connection.close()
    finally:
        os.close(descriptor)


def _source_identity(path: str, require_lease: Callable[[], None]) -> tuple[int, int]:
    try:
        require_lease()
        info = Path(path).lstat()
        if not _regular(info):
            raise StorageError("CHECKPOINT_BACKUP_SOURCE_IDENTITY_CHANGED")
        return info.st_dev, info.st_ino
    except (OSError, RuntimeError) as error:
        if isinstance(error, StorageError):
            raise
        raise StorageError("CHECKPOINT_BACKUP_SOURCE_UNAVAILABLE") from error


async def copy_backup(conn: aiosqlite.Connection, path: str, target: Path,
                      budget: BackupBudget, require_lease: Callable[[], None]) -> None:
    """Join from the saver-owned task; deadline never abandons queued SQLite I/O."""
    budget.check()
    identity = _source_identity(path, require_lease)

    def check_source() -> None:
        if _source_identity(path, require_lease) != identity:
            raise StorageError("CHECKPOINT_BACKUP_SOURCE_IDENTITY_CHANGED")

    operation_error: BaseException | None = None
    try:
        await conn.set_progress_handler(budget.progress, 1000)
        budget.check()
        try:
            async with conn.execute("PRAGMA page_size") as cursor:
                size_row = await cursor.fetchone()
            async with conn.execute("PRAGMA page_count") as cursor:
                count_row = await cursor.fetchone()
            if (size_row is None or count_row is None or type(size_row[0]) is not int
                    or type(count_row[0]) is not int or not 512 <= size_row[0] <= 65536
                    or size_row[0] & (size_row[0] - 1) or count_row[0] < 1):
                raise StorageError("CHECKPOINT_BACKUP_SOURCE_PAGE_LAYOUT_INVALID")
            page_size, page_count = size_row[0], count_row[0]
            budget.size(page_size * page_count)
            await _verify_source(conn, path)
            budget.check()
            async with conn.execute("PRAGMA quick_check(1)") as cursor:
                integrity = await cursor.fetchall()
            if [tuple(row) for row in integrity] != [("ok",)]:
                raise StorageError("CHECKPOINT_BACKUP_SOURCE_CORRUPT")
        except (sqlite3.Error, OSError) as error:
            budget.source_error(error)
        except RuntimeError as error:
            if isinstance(error, (StorageError, CheckpointBackupError)):
                raise
            raise StorageError(str(error)) from error
        budget.check()
        try:
            connection, descriptor = await asyncio.to_thread(create_target, target)
        except (OSError, sqlite3.Error, RuntimeError) as error:
            raise CheckpointBackupError("CHECKPOINT_BACKUP_TARGET_IO_FAILED") from error
        primary: BaseException | None = None
        try:
            # Register cleanup before checking the deadline after acquisition.
            budget.check()

            def progress(status: int, remaining: int, total: int) -> None:
                check_source()
                if status in (sqlite3.SQLITE_OK, sqlite3.SQLITE_DONE, sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    budget.check()
                budget.size(total * page_size)
                if total and total != page_count:
                    raise StorageError("CHECKPOINT_BACKUP_SOURCE_CHANGED")

            try:
                await conn.backup(connection, pages=128, progress=progress, sleep=0.01)
            except sqlite3.Error as error:
                # Backup errors do not identify the connection. Check the source
                # independently, even if the deadline expired at the same time.
                await conn.set_progress_handler(lambda: 0, 0)
                check_source()
                await verify_source(conn, path)
                raise CheckpointBackupError("CHECKPOINT_BACKUP_COPY_FAILED") from error
            try:
                await asyncio.to_thread(verify_target, connection, target, descriptor, budget)
            except (sqlite3.Error, OSError, RuntimeError) as error:
                if isinstance(error, CheckpointBackupError):
                    raise
                if (isinstance(error, sqlite3.Error) and budget.interrupted
                        and getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT):
                    raise CheckpointBackupError("CHECKPOINT_BACKUP_TIMEOUT") from error
                raise CheckpointBackupError("CHECKPOINT_BACKUP_TARGET_IO_FAILED") from error
            check_source()
            await verify_source(conn, path, budget)
            budget.check()
        except BaseException as error:
            primary = error
            raise
        finally:
            try:
                await asyncio.to_thread(close_target, connection, descriptor)
            except (OSError, sqlite3.Error, RuntimeError) as error:
                if primary is None:
                    raise CheckpointBackupError("CHECKPOINT_BACKUP_TARGET_CLOSE_FAILED") from error
                primary.add_note("Checkpoint target cleanup also failed")
        budget.check()
    except BaseException as error:
        operation_error = error
        raise
    finally:
        try:
            await conn.set_progress_handler(lambda: 0, 0)
        except (sqlite3.Error, OSError, RuntimeError, ValueError) as error:
            if isinstance(operation_error, StorageError):
                operation_error.add_note("Checkpoint source progress-handler cleanup also failed")
            else:
                raise StorageError("CHECKPOINT_BACKUP_SOURCE_CLEANUP_FAILED") from error
