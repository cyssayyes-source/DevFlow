"""Original graph/saver binding is local, immutable and never a drain proof."""

import asyncio
from dataclasses import asdict, FrozenInstanceError
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.infrastructure.checkpoints.sqlite import CheckpointStoreInUse, open_checkpoint_store
from devflow.application.workspace_protection.checkpoint import CheckpointBoundGraph, CheckpointStoreBinding
from devflow.application.runs.graph import GraphIdentity, WaitBinding
from tests.agent.test_graph_adapter import compile_fixture


class CheckpointBindingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "checkpoints.sqlite3"
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.path))
        self.visits = []
        self.identity = GraphIdentity("binding-run", "binding-thread", 1, "binding-fixture.v1", 1)
        self.graph = compile_fixture(self.saver, self.visits)
        self.driver = DurableGraphAdapter(self.graph, self.saver, self.identity)

    def initial(self):
        return {"identity": asdict(self.identity), "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
                "wait_binding": asdict(WaitBinding("approval", "binding-approval", 1))}

    async def rows(self):
        return {table: await self.saver.conn.execute_fetchall("SELECT * FROM " + table + " ORDER BY rowid")
                for table in ("checkpoints", "writes")}

    async def test_actual_store_binding_survives_stop_and_freeze_without_checkpoint_io(self):
        self.assertIsInstance(self.driver, CheckpointBoundGraph)
        binding = self.driver.checkpoint_store_binding()
        databases = await self.saver.conn.execute_fetchall("PRAGMA database_list")
        self.assertEqual(binding, CheckpointStoreBinding(str(Path(databases[0][2]).resolve()), self.saver.store_instance_id))
        with self.assertRaises(FrozenInstanceError):
            binding.store_path = "changed"
        same_store = DurableGraphAdapter(self.graph, self.saver, self.identity)
        self.assertEqual(same_store.checkpoint_store_binding(), binding)
        position = await self.driver.start(self.initial())
        self.assertEqual((await self.driver.stop_and_drain(timeout=1)).checkpoint_id, position.checkpoint_id)
        before = await self.rows()
        self.assertTrue(before["checkpoints"])
        async with self.saver.hold_frozen_store() as frozen:
            frozen.require_held()
            with patch.object(self.saver.conn, "execute", side_effect=AssertionError("Binding read must not query SQLite")):
                self.assertEqual(self.driver.checkpoint_store_binding(), binding)
            self.assertEqual((binding.store_path, binding.store_instance_id), (frozen.store_path, frozen.store_instance_id))
        self.assertEqual(await self.rows(), before)
        self.assertEqual(self.visits, [])

    async def test_alternate_same_directory_saver_cannot_replace_original_binding(self):
        binding = self.driver.checkpoint_store_binding()
        async with open_checkpoint_store(self.path.with_name("unrelated-empty.sqlite3")) as other:
            other_graph = compile_fixture(other, [])
            other_driver = DurableGraphAdapter(other_graph, other, self.identity)
            self.assertNotEqual(other_driver.checkpoint_store_binding(), binding)
            with self.assertRaisesRegex(ValueError, "tracked checkpoint store"):
                DurableGraphAdapter(self.graph, other, self.identity)
            with patch.object(self.driver, "saver", other):
                with self.assertRaisesRegex(GraphConflict, "binding changed"):
                    self.driver.checkpoint_store_binding()
                with self.assertRaisesRegex(GraphConflict, "binding changed"):
                    await self.driver.start(self.initial())
            with patch.object(self.graph, "checkpointer", other):
                with self.assertRaisesRegex(GraphConflict, "binding changed"):
                    self.driver.checkpoint_store_binding()
            with patch.object(self.driver, "graph", other_graph), patch.object(self.driver, "saver", other):
                with self.assertRaisesRegex(GraphConflict, "binding changed"):
                    self.driver.checkpoint_store_binding()
            self.assertEqual(await other.conn.execute_fetchall("SELECT count(*) FROM checkpoints"), [(0,)])
        self.assertEqual(self.driver.checkpoint_store_binding(), binding)
        self.assertEqual(await self.rows(), {"checkpoints": [], "writes": []})

    async def test_stopped_read_rejects_rebinding_and_releases_the_original_owner(self):
        position = await self.driver.start(self.initial())
        await self.driver.stop_and_drain(timeout=5)
        before = await self.rows()
        async with open_checkpoint_store(self.path.with_name("other.sqlite3")) as other:
            async def read(snapshot):
                self.assertEqual(self.driver.position_from_snapshot(snapshot), position)
                self.assertTrue(self.saver.driver_active(self.identity.graph_thread_id))
                self.driver.saver = other

            with patch.object(self.driver, "saver", self.saver):
                with self.assertRaisesRegex(GraphConflict, "binding changed"):
                    await self.driver.read_stopped_checkpoint(position, read)
            self.assertFalse(other.driver_active(self.identity.graph_thread_id))
        self.assertFalse(self.saver.driver_active(self.identity.graph_thread_id))
        self.assertEqual(await self.rows(), before)
        self.assertEqual(await self.driver.inspect(), position)

    async def test_reopened_same_path_has_new_instance_and_old_driver_is_unusable(self):
        original = self.driver.checkpoint_store_binding()
        await self.saver.close()
        with self.assertRaisesRegex(RuntimeError, "closed"):
            self.driver.checkpoint_store_binding()
        async with open_checkpoint_store(self.path) as reopened:
            driver = DurableGraphAdapter(compile_fixture(reopened, []), reopened, self.identity)
            current = driver.checkpoint_store_binding()
            self.assertEqual(current.store_path, original.store_path)
            self.assertNotEqual(current.store_instance_id, original.store_instance_id)
            with self.assertRaisesRegex(RuntimeError, "closed"):
                self.driver.checkpoint_store_binding()

    async def test_live_saver_path_or_instance_change_cannot_rebind_driver(self):
        for name, changed in (("_store_path", str(self.path.with_name("different.sqlite3"))),
                              ("_store_instance_id", "different-live-store")):
            with self.subTest(field=name), patch.object(self.saver, name, changed):
                with self.assertRaisesRegex(GraphConflict, "binding changed"):
                    self.driver.checkpoint_store_binding()

    async def test_lost_original_lease_rejects_binding(self):
        self.saver._lease.close()
        with self.assertRaises(CheckpointStoreInUse):
            self.driver.checkpoint_store_binding()

    async def test_other_event_loop_cannot_verify_original_binding(self):
        async def foreign():
            with self.assertRaisesRegex(RuntimeError, "owning event loop"):
                self.driver.checkpoint_store_binding()
        await asyncio.to_thread(lambda: asyncio.run(foreign()))


if __name__ == "__main__":
    unittest.main()
