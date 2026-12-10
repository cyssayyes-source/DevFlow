"""Idle connection scopes retain fresh transactions across owned async tasks."""

import asyncio
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteDatabase


class ConnectionSessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.db = SqliteDatabase(Path(directory) / "business.sqlite3")
        self.db.initialize()
        with self.db.transaction() as tx:
            tx.execute("CREATE TABLE connection_probe (value INTEGER NOT NULL)")
            tx.execute("INSERT INTO connection_probe VALUES (0)")
            tx.commit()
        self.connections = []
        connect = self.db._connect

        def tracked(*, readonly=False):
            connection = connect(readonly=readonly)
            self.connections.append(connection)
            return connection

        self.enterContext(patch.object(self.db, "_connect", tracked))

    def read(self):
        return self.db.read_one("SELECT value FROM connection_probe")[0]

    def write(self, value):
        with self.db.transaction() as tx:
            connection, identifier = tx._connection, tx.transaction_id
            tx.execute("UPDATE connection_probe SET value=?", (value,))
            tx.commit()
        return connection, identifier

    def assert_closed(self, connection):
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")

    async def test_child_task_reuses_idle_connection_with_fresh_commits_and_reads(self):
        with self.db.read_session(), self.db.write_session():
            first, first_id = self.write(1)
            self.assertEqual(self.read(), 1)

            async def next_transaction():
                await asyncio.sleep(0)
                self.assertEqual(self.read(), 1)
                return self.write(2)

            second, second_id = await asyncio.create_task(next_transaction())
            self.assertIs(first, second)
            self.assertNotEqual(first_id, second_id)
            self.assertEqual(self.read(), 2)
            other = SqliteDatabase(self.db.path)
            with other.transaction() as tx:
                tx.execute("UPDATE connection_probe SET value=3")
                tx.commit()
            self.assertEqual(self.read(), 3)
            self.assertEqual(len(self.connections), 2)
            self.assertTrue(all(not item.in_transaction for item in self.connections))
            self.assertEqual(first.execute("PRAGMA synchronous").fetchone()[0], 2)
        for connection in self.connections:
            self.assert_closed(connection)

    async def test_cancelled_scope_closes_idle_connections_before_delayed_child_reuses_context(self):
        ready, release = asyncio.Event(), asyncio.Event()
        children = []

        async def delayed():
            await release.wait()
            self.write(2)
            return self.read()

        async def owner():
            with self.db.read_session(), self.db.write_session():
                self.write(1)
                self.assertEqual(self.read(), 1)
                children.append(asyncio.create_task(delayed()))
                ready.set()
                await asyncio.Future()

        task = asyncio.create_task(owner())
        try:
            await asyncio.wait_for(ready.wait(), 5)
            original = tuple(self.connections)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            for connection in original:
                self.assert_closed(connection)
            release.set()
            self.assertEqual(await asyncio.wait_for(children[0], 5), 2)
            self.assertEqual(len(self.connections), 4)
            for connection in self.connections:
                self.assert_closed(connection)
        finally:
            task.cancel()
            release.set()
            await asyncio.gather(task, *children, return_exceptions=True)

    async def test_cancelled_begin_preserves_idle_connection_settings_and_no_partial_write(self):
        with self.db.write_session():
            original, _ = self.write(1)
            blocker = sqlite3.connect(self.db.path, isolation_level=None)
            blocker.execute("BEGIN IMMEDIATE")

            async def blocked_write():
                async with self.db.async_transaction() as tx:
                    tx.execute("UPDATE connection_probe SET value=99")
                    tx.commit()

            task = asyncio.create_task(blocked_write())
            try:
                await asyncio.sleep(0.03)
                self.assertFalse(task.done())
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            finally:
                blocker.rollback()
                blocker.close()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            self.assertFalse(original.in_transaction)
            self.assertEqual(original.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
            self.assertEqual(original.execute("PRAGMA synchronous").fetchone()[0], 2)
            self.assertEqual(self.read(), 1)
            reused, _ = self.write(2)
            self.assertIs(original, reused)
        for connection in self.connections:
            self.assert_closed(connection)


if __name__ == "__main__":
    unittest.main()
