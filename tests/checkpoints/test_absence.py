"""Held absence uses the actual leased SQLite store and all thread namespaces."""

import asyncio
from dataclasses import FrozenInstanceError
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from langgraph.checkpoint.base import empty_checkpoint

from devflow.infrastructure.checkpoints.sqlite import CheckpointStoreInUse, open_checkpoint_store


class CheckpointAbsenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "checkpoint.sqlite3"
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.path))

    @staticmethod
    def config(thread="thread", namespace="", checkpoint_id=None):
        result = {"thread_id": thread, "checkpoint_ns": namespace}
        if checkpoint_id is not None:
            result["checkpoint_id"] = checkpoint_id
        return {"configurable": result}

    async def inspect(self, thread="thread"):
        async with self.saver.hold_absent_thread(thread) as proof:
            return proof

    async def test_empty_fact_is_immutable_and_each_hold_has_distinct_identity(self):
        first = await self.inspect()
        second = await self.inspect()
        self.assertEqual(first.graph_thread_id, "thread")
        self.assertEqual((first.checkpoint_rows, first.write_rows), (0, 0))
        self.assertEqual(first.store_instance_id, self.saver.store_instance_id)
        self.assertEqual(self.saver.store_path, str(self.path.resolve()))
        self.assertEqual(first.store_instance_id, second.store_instance_id)
        self.assertNotEqual(first.inspection_id, second.inspection_id)
        with self.assertRaises(AttributeError):
            self.saver.store_instance_id = "foreign"
        with self.assertRaises(AttributeError):
            self.saver.store_path = "foreign"
        with self.assertRaises(FrozenInstanceError):
            first.graph_thread_id = "foreign"
        self.assertFalse(self.saver.conn.in_transaction)

    async def test_path_comes_from_actual_connection_and_distinguishes_another_empty_store(self):
        async with self.saver.conn.execute("PRAGMA database_list") as cursor:
            databases = await cursor.fetchall()
        self.assertEqual([str(Path(row[2]).resolve()) for row in databases if row[1] == "main"],
                         [self.saver.store_path])
        async with open_checkpoint_store(self.path.with_name("different.sqlite3")) as other:
            async with other.hold_absent_thread("thread") as proof:
                self.assertEqual(proof.graph_thread_id, "thread")
                self.assertNotEqual(other.store_path, self.saver.store_path)
                self.assertNotEqual(other.store_instance_id, self.saver.store_instance_id)

    async def test_snapshotted_write_keeps_an_explicit_null_parent(self):
        config = self.config()
        config["configurable"]["checkpoint_id"] = None
        stored = await self.saver.aput(config, empty_checkpoint(), {}, {})
        actual = await self.saver.aget_tuple(stored)
        self.assertIsNotNone(actual)
        self.assertIsNone(actual.parent_config)

    async def test_root_and_child_checkpoint_rows_each_refuse_absence(self):
        for namespace in ("", "outer:task|inner:task"):
            with self.subTest(namespace=namespace):
                checkpoint = empty_checkpoint()
                await self.saver.aput(self.config(namespace=namespace), checkpoint, {}, {})
                with self.assertRaisesRegex(RuntimeError, "contains checkpoints or writes"):
                    await self.inspect()
                await self.saver.adelete_thread("thread")
                await self.inspect()

    async def test_orphan_writes_in_any_namespace_refuse_without_loading_latest(self):
        for namespace in ("", "child:task"):
            with self.subTest(namespace=namespace):
                config = self.config(namespace=namespace, checkpoint_id="orphan")
                await self.saver.aput_writes(config, [("channel", "value")], "task")
                self.assertIsNone(await self.saver.aget_tuple(config))
                with self.assertRaisesRegex(RuntimeError, "contains checkpoints or writes"):
                    await self.inspect()
                await self.saver.adelete_thread("thread")

    async def test_held_thread_blocks_mutations_and_driver_but_other_thread_can_write(self):
        config = self.config(checkpoint_id="orphan")
        async with self.saver.hold_absent_thread("thread"):
            with self.assertRaisesRegex(RuntimeError, "inspection"):
                self.saver.acquire_driver("thread")
            with self.assertRaisesRegex(RuntimeError, "inspection"):
                await self.saver.aput(self.config(), empty_checkpoint(), {}, {})
            with self.assertRaisesRegex(RuntimeError, "inspection"):
                await self.saver.aput_writes(config, [("channel", "value")], "task")
            with self.assertRaisesRegex(RuntimeError, "inspection"):
                await self.saver.adelete_thread("thread")
            with self.assertRaises(RuntimeError):
                await self.inspect()
            self.saver.acquire_driver("other")
            try:
                await asyncio.wait_for(self.saver.aput(self.config("other", "child"), empty_checkpoint(), {}, {}), 2)
                await self.saver.aput_writes(self.config("other", "other-child", "orphan"), [("x", 1)], "task")
            finally:
                self.saver.release_driver("other")
            with self.assertRaisesRegex(RuntimeError, "release inspections"):
                await self.saver.close()
            self.assertIsNone(self.saver._close_task)
            self.assertFalse(self.saver._closed)
        await self.inspect()
        self.saver.acquire_driver("thread")
        self.saver.release_driver("thread")
        await self.saver.aput(self.config(), empty_checkpoint(), {}, {})

    async def test_active_driver_rejects_inspection_until_released(self):
        self.saver.acquire_driver("thread")
        try:
            with self.assertRaisesRegex(RuntimeError, "active or uncertain"):
                await self.inspect()
        finally:
            self.saver.release_driver("thread")
        await self.inspect()

    async def test_queued_write_remains_visible_after_caller_cancellation(self):
        await self.saver.lock.acquire()
        caller = asyncio.create_task(self.saver.aput(self.config(), empty_checkpoint(), {}, {}))
        try:
            async with asyncio.timeout(2):
                while not self.saver.pending("thread"):
                    await asyncio.sleep(0)
            caller.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await caller
            self.assertEqual(self.saver.pending("thread"), 1)
            with self.assertRaisesRegex(RuntimeError, "active or uncertain"):
                await self.inspect()
        finally:
            self.saver.lock.release()
            await self.saver.drain("thread")
        with self.assertRaisesRegex(RuntimeError, "contains checkpoints or writes"):
            await self.inspect()

    async def test_prior_write_failure_is_not_proof_of_absence(self):
        async def broken_write():
            raise sqlite3.OperationalError("fixture write failed")
        with self.assertRaises(sqlite3.OperationalError):
            await self.saver._write("thread", broken_write)
        await self.saver.drain("thread")
        self.assertEqual(self.saver.pending("thread"), 0)
        self.assertEqual(self.saver.failures("thread"), 1)
        with self.assertRaisesRegex(RuntimeError, "active or uncertain"):
            await self.inspect()

    async def test_queued_config_mutation_cannot_redirect_write_into_held_absent_thread(self):
        for pending_write in (False, True):
            with self.subTest(pending_write=pending_write):
                entered, release = asyncio.Event(), asyncio.Event()

                async def hold():
                    async with self.saver.hold_absent_thread("thread"):
                        entered.set()
                        await release.wait()

                await self.saver.lock.acquire()
                inspector = asyncio.create_task(hold())
                writer = None
                try:
                    async with asyncio.timeout(2):
                        while "thread" not in self.saver._inspections:
                            await asyncio.sleep(0)
                    config = self.config("other", "original-ns", "original-parent")
                    operation = (self.saver.aput_writes(config, [("channel", "value")], "task") if pending_write
                                 else self.saver.aput(config, empty_checkpoint(), {}, {}))
                    writer = asyncio.create_task(operation)
                    async with asyncio.timeout(2):
                        while not self.saver.pending("other"):
                            await asyncio.sleep(0)
                    config["configurable"].update(thread_id="thread", checkpoint_ns="changed", checkpoint_id="changed")
                finally:
                    self.saver.lock.release()
                try:
                    await asyncio.wait_for(entered.wait(), 2)
                    await asyncio.wait_for(writer, 2)
                    self.assertIn("thread", self.saver._inspections)
                    async with self.saver.conn.execute(
                        "SELECT thread_id,checkpoint_ns FROM checkpoints UNION ALL SELECT thread_id,checkpoint_ns FROM writes"
                    ) as cursor:
                        self.assertEqual(await cursor.fetchall(), [("other", "original-ns")])
                    if pending_write:
                        async with self.saver.conn.execute("SELECT checkpoint_id FROM writes") as cursor:
                            self.assertEqual(await cursor.fetchall(), [("original-parent",)])
                finally:
                    release.set()
                    await inspector
                    if writer is not None:
                        await asyncio.gather(writer, return_exceptions=True)
                await self.saver.adelete_thread("other")
                await self.inspect()

    async def test_cancelled_lock_waiter_releases_only_its_own_hold(self):
        await self.saver.lock.acquire()
        caller = asyncio.create_task(self.inspect())
        try:
            async with asyncio.timeout(2):
                while "thread" not in self.saver._inspections:
                    await asyncio.sleep(0)
            with self.assertRaises(RuntimeError):
                await self.inspect()
            self.assertIn("thread", self.saver._inspections)
            caller.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await caller
            self.assertNotIn("thread", self.saver._inspections)
        finally:
            self.saver.lock.release()
        await self.inspect()

    async def test_cancelled_sql_waiter_joins_real_query_before_releasing_gate(self):
        entered, release = threading.Event(), threading.Event()

        def block_sqlite():
            entered.set()
            release.wait(10)
            return 1

        await self.saver.conn.create_function("fixture_block", 0, block_sqlite)

        async def blocked_query():
            async with self.saver.conn.execute("SELECT fixture_block()") as cursor:
                await cursor.fetchone()

        blocker = asyncio.create_task(blocked_query())
        caller = None
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            caller = asyncio.create_task(self.inspect())
            async with asyncio.timeout(2):
                while not self.saver.lock.locked():
                    await asyncio.sleep(0)
            for _ in range(3):
                caller.cancel()
                await asyncio.sleep(0)
                self.assertFalse(caller.done())
                self.assertIn("thread", self.saver._inspections)
                with self.assertRaises(RuntimeError):
                    self.saver.acquire_driver("thread")
        finally:
            release.set()
            await blocker
            if caller is not None:
                result = await asyncio.gather(caller, return_exceptions=True)
                self.assertIsInstance(result[0], asyncio.CancelledError)
        self.assertFalse(self.saver.lock.locked())
        self.assertFalse(self.saver.conn.in_transaction)
        await self.inspect()

    async def test_exception_and_cancellation_inside_hold_release_gate(self):
        with self.assertRaisesRegex(ValueError, "business CAS refused"):
            async with self.saver.hold_absent_thread("thread"):
                raise ValueError("business CAS refused")
        entered = asyncio.Event()

        async def held():
            async with self.saver.hold_absent_thread("thread"):
                entered.set()
                await asyncio.Event().wait()

        caller = asyncio.create_task(held())
        await asyncio.wait_for(entered.wait(), 2)
        caller.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await caller
        await self.inspect()
        self.saver.acquire_driver("thread")
        self.saver.release_driver("thread")

    async def test_sql_failure_releases_gate_without_an_absence_fact(self):
        def deny_read(action, table, column, database, trigger):
            return sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_READ and table == "writes" else sqlite3.SQLITE_OK

        await self.saver.conn.set_authorizer(deny_read)
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                await self.inspect()
            self.assertNotIn("thread", self.saver._inspections)
            self.assertFalse(self.saver.lock.locked())
        finally:
            await self.saver.conn.set_authorizer(None)
        await self.inspect()

    async def test_closing_and_closed_store_refuse_and_reopening_changes_instance(self):
        first = await self.inspect()
        entered, release = asyncio.Event(), asyncio.Event()
        original_close = self.saver.conn.close

        async def blocked_close():
            entered.set()
            await release.wait()
            await original_close()

        with patch.object(self.saver.conn, "close", side_effect=blocked_close):
            closer = asyncio.create_task(self.saver.close())
            await asyncio.wait_for(entered.wait(), 2)
            try:
                with self.assertRaisesRegex(RuntimeError, "closed"):
                    await self.inspect()
                with self.assertRaises(CheckpointStoreInUse):
                    async with open_checkpoint_store(self.path):
                        self.fail("Old store is still closing")
            finally:
                release.set()
                await closer
        with self.assertRaisesRegex(RuntimeError, "closed"):
            await self.inspect()
        async with open_checkpoint_store(self.path) as fresh:
            async with fresh.hold_absent_thread("thread") as second:
                self.assertNotEqual(first.store_instance_id, second.store_instance_id)

    async def test_closed_real_lease_and_uncommitted_connection_refuse(self):
        async with self.saver.conn.execute("BEGIN"):
            pass
        try:
            with self.assertRaisesRegex(RuntimeError, "committed inspection boundary"):
                await self.inspect()
        finally:
            await self.saver.conn.rollback()
        await self.inspect()
        self.saver._lease.close()
        with self.assertRaisesRegex(CheckpointStoreInUse, "lease is not held"):
            await self.inspect()
        with self.assertRaises(CheckpointStoreInUse):
            self.saver.acquire_driver("thread")

    async def test_invalid_thread_and_cross_loop_inspection_refuse(self):
        for value in (None, 1, "", " ", "x" * 257, "x\0y"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                await self.inspect(value)
        with self.assertRaisesRegex(RuntimeError, "owning event loop"):
            await asyncio.to_thread(lambda: asyncio.run(self.inspect()))
        await self.inspect()


if __name__ == "__main__":
    unittest.main()
