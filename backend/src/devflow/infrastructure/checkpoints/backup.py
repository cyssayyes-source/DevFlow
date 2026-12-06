"""Copy the pinned saver layout without decoding checkpoint or pending-write data."""

from __future__ import annotations

from importlib.metadata import version
import os
from pathlib import Path
import sqlite3
import stat

import aiosqlite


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


async def verify_source(conn: aiosqlite.Connection, path: str) -> None:
    if conn.in_transaction:
        raise RuntimeError("Checkpoint backup requires a committed source")
    async with conn.execute("PRAGMA database_list") as cursor:
        databases = list(await cursor.fetchall())
    if len(databases) != 1 or databases[0][1] != "main" or str(Path(databases[0][2]).resolve()) != path:
        raise RuntimeError("Checkpoint backup source does not match its bound store")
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
                                     check_same_thread=False)
        _verify_target(path, descriptor)
        return connection, descriptor
    except BaseException:
        if connection is not None:
            connection.close()
        os.close(descriptor)
        raise


def verify_target(connection: sqlite3.Connection, path: Path, descriptor: int) -> None:
    if connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
        raise RuntimeError("Checkpoint backup target is not standalone")
    _check_layout(connection.execute("SELECT type,name,tbl_name,sql FROM sqlite_master LIMIT 5").fetchall(),
                  connection.execute("PRAGMA user_version").fetchone()[0])
    if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise RuntimeError("Checkpoint backup target failed SQLite integrity checking")
    _verify_target(path, descriptor)
    os.fsync(descriptor)


def close_target(connection: sqlite3.Connection, descriptor: int) -> None:
    try:
        connection.close()
    finally:
        os.close(descriptor)
