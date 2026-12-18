"""Coordinator callbacks retain and verify the exact original graph owner."""

import asyncio
from dataclasses import asdict, replace
import sqlite3
import unittest
from unittest.mock import patch

from devflow.agent.graph_adapter import GraphConflict
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class GraphOwnerAccessTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_agent()
        self.checked_steps = []
        self.other_driver = None

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def checkpoint_check(self, identity, step):
        if self.other_driver is not None:
            self.driver = self.other_driver
        with self.assertRaises(GraphConflict):
            await self.coordinator.verify_prepared_step(identity, replace(step, model_step_id="foreign_step"))
        await self.coordinator.verify_prepared_step(identity, step)
        self.checked_steps.append(step.model_step_id)

    async def start_other_run(self):
        other = self.scheduler.schedule(self.new_run("third")["id"])
        with self.db.snapshot() as connection:
            trigger = connection.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?",
                                         (other.run_id,)).fetchone()[0]
        position = await self.coordinator.start(other, "other_start", {
            "identity": asdict(other), "trigger_ref": trigger,
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
        self.other_driver = self.driver
        return position

    async def facts(self):
        with self.db.snapshot() as connection:
            business = {name: tuple(tuple(row) for row in connection.execute(f"SELECT * FROM {name} ORDER BY rowid"))
                        for name in ("runs", "graph_segments", "run_inputs", "model_attempts", "run_events")}
        checkpoints = {}
        for name in ("checkpoints", "writes"):
            async with self.saver.conn.execute(f"SELECT * FROM {name} ORDER BY rowid") as cursor:
                checkpoints[name] = await cursor.fetchall()
        return business, checkpoints

    async def test_latest_stopped_reader_is_per_run_and_fresh_owner_cannot_claim_it(self):
        await self.open_graph()
        original_position = self.position
        original_reader = self.coordinator._runs[self.identity].reader
        other = await self.start_other_run()
        self.assertIsNot(original_reader.driver, self.driver)
        before = await self.facts()
        for position in (original_position, other):
            facts = await self.coordinator.inspect_stopped_boundary(position)
            self.assertEqual(facts.position, position)
            self.assertEqual(facts.control_status, "not_control")
        self.assertEqual(await self.facts(), before)

        fresh = GraphCoordinator(self.scheduler, self.driver_factory, human=self.human, inputs=self.runtime.inputs)
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_REQUIRED"):
            await fresh.inspect_stopped_boundary(original_position)
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_REQUIRED"):
            await self.coordinator.inspect_stopped_boundary(replace(original_position,
                identity=replace(self.identity, execution_epoch=self.identity.execution_epoch + 1)))
        await self.next_segment()
        self.assertIsNot(self.coordinator._runs[self.identity].reader, original_reader)
        self.assertFalse(self.coordinator._runs[self.identity].drivers)
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_STOPPED_READER_REQUIRED"):
            await self.coordinator.inspect_stopped_boundary(original_position)
        self.assertEqual((await self.coordinator.inspect_stopped_boundary(self.position)).position, self.position)
        self.assertEqual((await self.coordinator.inspect_stopped_boundary(other)).position, other)

    async def test_actual_model_callback_uses_active_original_driver_not_global_last_adapter(self):
        _, step = await self.prepare_first_request()
        await self.start_other_run()
        before = len(self.requests)
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_ACTIVE_DRIVER_REQUIRED"):
            await self.coordinator.verify_prepared_step(self.identity, step)
        await self.next_segment()
        self.assertEqual(self.checked_steps, [step.model_step_id])
        self.assertEqual(len(self.requests), before + 1)
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT id,status FROM model_attempts WHERE model_step_id=?",
                                     (step.model_step_id,)).fetchone()
            self.assertEqual(row["status"], "completed")
            self.assertEqual(connection.execute("SELECT accepted_attempt_id FROM model_steps WHERE id=?",
                                               (step.model_step_id,)).fetchone()[0], row["id"])
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_ACTIVE_DRIVER_REQUIRED"):
            await self.coordinator.verify_prepared_step(self.identity, step)

    async def test_cancelled_reader_retains_lifecycle_and_blocks_dispatch_until_original_read_finishes(self):
        await self.open_graph()
        entered, release = asyncio.Event(), asyncio.Event()
        original = self.saver.aget_tuple

        async def delayed(config):
            entered.set()
            await release.wait()
            return await original(config)

        before = await self.facts()
        with patch.object(self.saver, "aget_tuple", side_effect=delayed):
            caller = asyncio.create_task(self.coordinator.inspect_stopped_boundary(self.position))
            try:
                await asyncio.wait_for(entered.wait(), 2)
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                state = self.coordinator._runs[self.identity]
                self.assertEqual(len(state.reads), 1)
                original_read = next(iter(state.reads))
                self.assertFalse(original_read.done())
                self.assertTrue(self.saver.driver_active(self.identity.graph_thread_id))
                with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                    with self.health.lifecycle.hold_ingress():
                        self.fail("An original checkpoint reader was lost")
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                    self.coordinator.capture_idle()
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_ACCESS_BUSY"):
                    await self.coordinator.advance(self.position, "while_reading")
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_ACCESS_BUSY"):
                    await self.coordinator.inspect_stopped_boundary(self.position)
                self.assertFalse(await self.coordinator.wait_quiescent(self.identity, timeout=0))
                waiter = asyncio.create_task(self.coordinator.drain_cleanup())
                await asyncio.sleep(0)
                waiter.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await waiter
                self.assertFalse(original_read.done())
            finally:
                release.set()
                await asyncio.gather(caller, return_exceptions=True)
                self.assertTrue(await self.coordinator.drain_cleanup())
        self.assertEqual(await self.facts(), before)
        self.assertTrue(await self.coordinator.wait_quiescent(self.identity, timeout=1))
        self.coordinator.capture_idle()
        with self.health.lifecycle.hold_ingress() as hold:
            with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_INGRESS_CLOSED"):
                await self.coordinator.inspect_stopped_boundary(self.position)
            hold.require_held()
        self.assertEqual((await self.coordinator.inspect_stopped_boundary(self.position)).position, self.position)

    async def test_stopped_read_rechecks_business_identity_after_actual_saver_await(self):
        await self.open_graph()
        entered, release = asyncio.Event(), asyncio.Event()
        original = self.saver.aget_tuple

        async def delayed(config):
            entered.set()
            await release.wait()
            return await original(config)

        with patch.object(self.saver, "aget_tuple", side_effect=delayed):
            caller = asyncio.create_task(self.coordinator.inspect_stopped_boundary(self.position))
            try:
                await asyncio.wait_for(entered.wait(), 2)
                with self.db.transaction() as tx:
                    tx.execute("UPDATE runs SET worker_id='other_worker' WHERE id=?", (self.identity.run_id,))
                    tx.commit()
                release.set()
                with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_EPOCH_CONFLICT"):
                    await caller
            finally:
                release.set()
                await asyncio.gather(caller, return_exceptions=True)
                await self.coordinator.drain_cleanup()
                with self.db.transaction() as tx:
                    tx.execute("UPDATE runs SET worker_id=? WHERE id=?",
                               (self.scheduler.worker_id, self.identity.run_id))
                    tx.commit()
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertEqual((await self.coordinator.inspect_stopped_boundary(self.position)).position, self.position)

    async def test_real_checkpoint_sql_fault_broadcasts_to_all_original_owners(self):
        await self.open_graph()
        other = GraphCoordinator(self.scheduler, self.driver_factory)

        async def missing_table(config):
            await self.saver.conn.execute("SELECT * FROM missing_owner_read_table")

        with patch.object(self.saver, "aget_tuple", side_effect=missing_table):
            with self.assertRaises(sqlite3.OperationalError):
                await self.coordinator.inspect_stopped_boundary(self.position)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assertTrue(other._closed)
        self.assertTrue(self.gateway._closed)
        self.assertTrue(self.tool_gateway._closed)
        self.assertFalse(self.requests)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM graph_segments").fetchone()[0], "settled")
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)

    async def test_unsupported_boundary_reader_fails_without_creating_another_driver(self):
        await self.open_graph()
        owned = self.coordinator._runs[self.identity].reader
        before = await self.facts()
        with patch.object(owned.driver, "inspect_stopped_boundary", None):
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_BOUNDARY_READER_REQUIRED"):
                await self.coordinator.inspect_stopped_boundary(self.position)
        self.assertIs(self.coordinator._runs[self.identity].reader, owned)
        self.assertEqual(await self.facts(), before)

    async def test_real_four_role_completion_verifies_original_candidate_after_strict_drain(self):
        await self.open_graph()
        for _ in range(60):
            if self.position.kind == "completion_candidate":
                break
            await self.next_segment()
        else:
            self.fail("Actual role workflow did not reach its completion candidate")
        facts = await self.coordinator.inspect_stopped_boundary(self.position)
        self.assertIsNotNone(facts.completion_candidate_ref)
        self.assertEqual(len(self.requests), 4)
        self.assertEqual(len(self.checked_steps), 4)
        before = await self.facts()
        await self.coordinator.verify_completion_candidate(self.position, facts.completion_candidate_ref)
        with self.assertRaises(GraphConflict):
            await self.coordinator.verify_completion_candidate(self.position, "foreign_candidate")
        self.coordinator.signal_stop(self.identity)
        self.assertTrue(await self.coordinator.drain_run(self.identity))
        await self.coordinator.verify_completion_candidate(self.position, facts.completion_candidate_ref)
        self.assertEqual(await self.facts(), before)
        self.assertEqual(self.service.get(self.identity.run_id)["status"], "running")


if __name__ == "__main__":
    unittest.main()
