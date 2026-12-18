"""Initial graph execution requires an unused thread across all namespaces."""

import asyncio
from dataclasses import asdict
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from langgraph.checkpoint.base import empty_checkpoint

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.application.runs.graph import GraphIdentity, WaitBinding
from tests.agent.test_graph_adapter import compile_fixture


class StartHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "checkpoints.sqlite3"
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.path))
        self.identity = GraphIdentity("run-start", "thread-start", 1, "start-history.v1", 1)
        self.visits = []
        self.graph = compile_fixture(self.saver, self.visits)
        self.driver = DurableGraphAdapter(self.graph, self.saver, self.identity)

    def initial(self):
        return {"identity": asdict(self.identity),
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
                "wait_binding": asdict(WaitBinding("approval", "approval-start", 1))}

    def config(self, namespace="", *, thread=None):
        return {"configurable": {"thread_id": thread or self.identity.graph_thread_id,
                                 "checkpoint_ns": namespace, "checkpoint_id": "orphan"}}

    async def rows(self):
        return tuple([tuple(await self.saver.conn.execute_fetchall("SELECT * FROM " + table + " ORDER BY rowid"))
                      for table in ("checkpoints", "writes")])

    async def test_any_original_namespace_history_refuses_start_without_deserialization_or_new_rows(self):
        for namespace in ("", "old-human:task", "old-tool:task|human:task"):
            for kind in ("checkpoint", "writes"):
                with self.subTest(namespace=namespace, kind=kind):
                    if kind == "checkpoint":
                        await self.saver.aput(self.config(namespace), empty_checkpoint(), {}, {})
                    else:
                        await self.saver.aput_writes(self.config(namespace), [("wait_entry", "old-entry")], "old-task")
                    before = await self.rows()
                    with patch.object(self.saver.serde, "loads_typed", side_effect=AssertionError("read historical payload")):
                        with self.assertRaisesRegex(GraphConflict, "Existing thread"):
                            await self.driver.start(self.initial())
                    self.assertEqual(await self.rows(), before)
                    self.assertEqual(self.visits, [])
                    self.assertFalse(self.saver.driver_active(self.identity.graph_thread_id))
                    await self.saver.adelete_thread(self.identity.graph_thread_id)

    async def test_other_thread_history_does_not_prevent_real_first_execution(self):
        other = self.config("old-human:task", thread="other-thread")
        await self.saver.aput(other, empty_checkpoint(), {}, {})
        await self.saver.aput_writes(other, [("wait_entry", "old-entry")], "old-task")
        before = await self.rows()
        position = await self.driver.start(self.initial())
        self.assertEqual(position.next_nodes, ("operation",))
        await self.driver.advance(position)
        self.assertEqual(self.visits, ["operation"])
        after = await self.rows()
        self.assertEqual(tuple(tuple(row for row in table if row[0] == "other-thread") for table in after), before)

    async def test_orphan_history_still_refuses_after_actual_store_reopen(self):
        await self.saver.aput_writes(self.config("old-human:task"), [("wait_entry", "old-entry")], "old-task")
        before = await self.rows()
        await self.saver.close()
        async with open_checkpoint_store(self.path) as reopened:
            driver = DurableGraphAdapter(compile_fixture(reopened, self.visits), reopened, self.identity)
            with self.assertRaises(GraphConflict):
                await driver.start(self.initial())
            for index, table in enumerate(("checkpoints", "writes")):
                self.assertEqual(tuple(await reopened.conn.execute_fetchall("SELECT * FROM " + table + " ORDER BY rowid")), before[index])
        self.assertEqual(self.visits, [])

    async def test_queued_cancelled_writer_refuses_start_and_is_drained_before_owner_release(self):
        await self.saver.lock.acquire()
        writer = asyncio.create_task(self.saver.aput_writes(self.config("old-human:task"), [("wait_entry", "old")], "old-task"))
        starter = None
        try:
            async with asyncio.timeout(2):
                while not self.saver.pending(self.identity.graph_thread_id):
                    await asyncio.sleep(0)
            writer.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await writer
            starter = asyncio.create_task(self.driver.start(self.initial()))
            async with asyncio.timeout(2):
                while not self.saver.driver_active(self.identity.graph_thread_id):
                    await asyncio.sleep(0)
            await asyncio.sleep(0)
            self.assertFalse(starter.done())
            self.assertEqual(self.visits, [])
        finally:
            self.saver.lock.release()
            await self.saver.drain(self.identity.graph_thread_id)
            if starter is not None:
                with self.assertRaisesRegex(RuntimeError, "drained original driver"):
                    await starter
            await asyncio.gather(writer, return_exceptions=True)
        self.assertFalse(self.saver.driver_active(self.identity.graph_thread_id))
        self.assertEqual(len((await self.rows())[0]), 0)
        self.assertEqual(len((await self.rows())[1]), 1)

    async def test_failed_write_with_no_rows_cannot_be_treated_as_unused(self):
        async def failed():
            raise sqlite3.OperationalError("original write failed")
        with self.assertRaises(sqlite3.OperationalError):
            await self.saver._write(self.identity.graph_thread_id, failed)
        await self.saver.drain(self.identity.graph_thread_id)
        self.assertEqual(await self.rows(), ((), ()))
        with self.assertRaisesRegex(RuntimeError, "drained original driver"):
            await self.driver.start(self.initial())
        self.assertEqual(await self.rows(), ((), ()))
        self.assertEqual(self.visits, [])

    async def test_source_query_failure_propagates_before_graph_dispatch(self):
        def deny_read(action, table, column, database, trigger):
            return sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_READ and table == "writes" else sqlite3.SQLITE_OK
        await self.saver.conn.set_authorizer(deny_read)
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                await self.driver.start(self.initial())
        finally:
            await self.saver.conn.set_authorizer(None)
        self.assertEqual(await self.rows(), ((), ()))
        self.assertEqual(self.visits, [])
        self.assertFalse(self.saver.driver_active(self.identity.graph_thread_id))

    async def test_query_cancellation_keeps_original_sqlite_work_and_driver_gate(self):
        thread = self.identity.graph_thread_id
        with self.assertRaisesRegex(RuntimeError, "drained original driver"):
            await self.saver.thread_is_unused(thread)
        self.saver.acquire_driver(thread)
        entered, release = threading.Event(), threading.Event()

        def blocked():
            entered.set()
            release.wait(10)
            return 0
        await self.saver.conn.set_progress_handler(blocked, 1)
        reader = asyncio.create_task(self.saver.thread_is_unused(thread))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            for _ in range(3):
                reader.cancel()
                await asyncio.sleep(0)
                self.assertFalse(reader.done())
                self.assertTrue(self.saver.lock.locked())
                with self.assertRaises(RuntimeError):
                    self.saver.acquire_driver(thread)
                with self.assertRaises(RuntimeError):
                    await self.saver.close()
        finally:
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await reader
            await self.saver.conn.set_progress_handler(None, 0)
            self.saver.release_driver(thread)
        position = await self.driver.start(self.initial())
        self.assertEqual(position.next_nodes, ("operation",))

    async def test_writer_admitted_during_query_invalidates_initial_absence(self):
        entered, release = threading.Event(), threading.Event()

        def blocked():
            entered.set()
            release.wait(10)
            return 0
        await self.saver.conn.set_progress_handler(blocked, 1)
        starter = asyncio.create_task(self.driver.start(self.initial()))
        writer = None
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            writer = asyncio.create_task(self.saver.aput_writes(self.config("old-human:task"), [("wait_entry", "old")], "old-task"))
            async with asyncio.timeout(2):
                while not self.saver.pending(self.identity.graph_thread_id):
                    await asyncio.sleep(0)
        finally:
            release.set()
            with self.assertRaisesRegex(RuntimeError, "drained original driver"):
                await starter
            if writer is not None:
                await writer
            await self.saver.conn.set_progress_handler(None, 0)
        self.assertEqual(len((await self.rows())[0]), 0)
        self.assertEqual(len((await self.rows())[1]), 1)
        self.assertEqual(self.visits, [])


if __name__ == "__main__":
    unittest.main()
