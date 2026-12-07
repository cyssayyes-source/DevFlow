"""Prepare actual SQLite failure states using only the isolated installed runtime."""

import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

sys.path.insert(0, sys.argv[1])

from devflow.infrastructure.checkpoints.sqlite import _StoreLease, open_checkpoint_store
from devflow.infrastructure.sqlite.instance import DataDirectoryLease


root = Path(sys.argv[2])
mode = sys.argv[3]
root.mkdir(parents=True, exist_ok=True)
path = root / "checkpoints.sqlite3"


async def schema(directory):
    reference = Path(directory) / "reference.sqlite3"
    async with open_checkpoint_store(reference):
        pass
    with closing(sqlite3.connect(reference)) as connection:
        return connection.execute("SELECT name,sql FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()


if mode == "leases":
    with DataDirectoryLease(root):
        lease = _StoreLease(path.with_name(path.name + ".driver.lock"))
        lease.require_held()
        lease.close()
    print(json.dumps({"released": True}))
elif mode == "inspect":
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
        tables = connection.execute("SELECT name,sql FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
        counts = [connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                  for name, _ in tables if name in ("checkpoints", "writes")]
    print(json.dumps({"tables": tables, "counts": counts}))
else:
    assert mode in ("foreign-closed-wal", "foreign-surviving-wal", "foreign-hot-journal", "compatible-wal")
    assert not path.exists()
    if mode == "compatible-wal":
        with tempfile.TemporaryDirectory(prefix="devflow-checkpoint-reference-") as directory:
            tables = asyncio.run(schema(directory))
        connection = sqlite3.connect(path)
        connection.execute("PRAGMA journal_mode=WAL")
        for _, statement in tables:
            connection.execute(statement)
        connection.commit()
        print(json.dumps({"tables": tables}), flush=True)
        # Simulate a writer exit that leaves the committed schema only in WAL.
        os._exit(0)
    connection = sqlite3.connect(path)
    if mode == "foreign-hot-journal":
        connection.execute("PRAGMA journal_mode=DELETE")
        connection.execute("PRAGMA cache_size=10")
        connection.execute("CREATE TABLE unrelated(value BLOB)")
        connection.executemany("INSERT INTO unrelated VALUES (?)", [(b"a" * 4096,)] * 256)
        connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("UPDATE unrelated SET value=?", (b"b" * 4096,))
    else:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE unrelated(value BLOB)")
        connection.execute("INSERT INTO unrelated VALUES (x'00112233')")
        connection.commit()
    print(json.dumps({"mode": mode}), flush=True)
    if mode != "foreign-closed-wal":
        os._exit(0)
    connection.close()
