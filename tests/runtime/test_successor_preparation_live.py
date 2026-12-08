"""Original state10 preparation; adoption and successor dispatch stay closed."""

import asyncio
from dataclasses import asdict
import sqlite3
from threading import Event
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.logical_model import preparation
from devflow.agent.model_loop_limit import StoppedModelLoopReader
from devflow.agent.successor_run import compile_compaction_successor_run_graph
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.compaction_successor_steps import ActiveSuccessorPreparation
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.compaction_link import SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION
from devflow.runtime.ports.logical_model import ModelLoopLimit, PreparedLogicalModel
from tests.runtime import test_compaction_replacement as support
from tests.runtime import test_compaction_successor as successor_support


class SuccessorPreparationFixture(support._Fixture):
    graph_version = SUCCESSOR_GRAPH_VERSION
    state_schema_version = SUCCESSOR_STATE_VERSION
    history_padding = successor_support.CompactionSuccessorTests.history_padding
    prepare_useful = successor_support.CompactionSuccessorTests.prepare_useful

    def driver_factory(self, identity):
        if not hasattr(self, "successor_active"):
            self.successor_active = ActiveSuccessorPreparation(self.coordinator, self.runtime)
        graph = compile_compaction_successor_run_graph(self.runtime, self.saver,
            logical_runtime=self.runtime, retry_resolver=self, compaction_runtime=self.active,
            successor_runtime=self.successor_active, max_tool_calls=1)
        self.driver = DurableGraphAdapter(graph, self.saver, identity)
        self.addAsyncCleanup(self.stop_driver, self.driver)
        return self.driver

    async def pending(self, *, final_step=False):
        await self.prepare_useful(final_step=final_step)
        self.successor = await self.successors.register(self.position)
        await self.at_child("prepare_successor_step")
        self.preparation_position = self.position
        self.assertFalse(self.successor_rows())
        return self.successor

    def successor_rows(self):
        with self.db.snapshot() as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM model_steps WHERE request_id=?",
                (self.successor.request.request_id,))]

    def successor_receipt(self):
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                ("logical_step:" + self.identity.run_id, self.successor.request.request_id)).fetchone()
            return None if row is None else preparation(loads(row[0])["preparation"])


class SuccessorPreparationTests(SuccessorPreparationFixture, unittest.IsolatedAsyncioTestCase):
    async def test_original_active_preparation_counts_once_and_saved_link_remains_unsendable(self):
        successor = await self.pending()
        original = self.successor_active.prepare_successor_step
        repeated = []

        async def twice(identity, value):
            first = await original(identity, value)
            before = self.rows("model_steps", "model_attempts", "command_receipts", "artifacts", "run_events")
            rebuilt = ActiveSuccessorPreparation(self.coordinator, self.runtime)
            with patch.object(self.runtime, "_build", side_effect=AssertionError("Rebuilt pending input")), \
                    patch.object(self.store, "publish_raw", side_effect=AssertionError("Republished pending input")):
                second = await rebuilt.prepare_successor_step(identity, value)
            self.assertEqual(first, second)
            self.assertEqual(self.rows(*before), before)
            repeated.append(second)
            return second

        with patch.object(self.successor_active, "prepare_successor_step", side_effect=twice):
            await self.at_child("successor_adoption_gate")
        prepared = self.successor_receipt()
        self.assertIsInstance(prepared, PreparedLogicalModel)
        self.assertEqual(repeated, [prepared])
        self.assertEqual((prepared.ordinal, prepared.max_loops, prepared.request), (2, 2, successor.request))
        self.assertEqual((prepared.step.input_ref, prepared.step.input_sha256),
                         (successor.input_ref.artifact_id, successor.input_ref.sha256))
        proof = await self.driver.inspect_compaction_link(self.position)
        self.assertEqual((proof.link.successor, proof.link.preparation, proof.origin),
                         (successor, prepared, self.preparation_position))
        root = await self.driver.graph.aget_state(self.driver.config)
        self.assertEqual(root.values["model_request"], asdict(successor.compaction.original_request))
        with self.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM agent_role_requests WHERE id=?",
                (successor.request.request_id,)).fetchone())
            self.assertIsNone(connection.execute("SELECT 1 FROM generic_context_assemblies WHERE assembly_id=?",
                (successor.request.request_id,)).fetchone())
        before = self.rows("model_steps", "model_attempts", "command_receipts", "artifacts", "run_events")
        checkpoints = await self.checkpoint_rows()
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_SUCCESSOR_NOT_ADOPTED"):
            await self.gateway.request_once(self.identity, prepared.step)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_summary_in_last_slot_produces_original_typed_limit_without_step_or_link(self):
        successor = await self.pending(final_step=True)
        before = self.rows("model_steps", "model_attempts", "artifacts", "generic_context_assemblies")
        for _ in range(4):
            if self.position.next_nodes == ("successor_limit",):
                break
            await self.next_segment()
        self.assertEqual(self.position.next_nodes, ("successor_limit",))
        limited = self.successor_receipt()
        self.assertIsInstance(limited, ModelLoopLimit)
        self.assertEqual((limited.request, limited.consumed_loops, limited.max_loops), (successor.request, 2, 2))
        checked = await StoppedModelLoopReader(self.driver).inspect_model_loop_limit(self.position)
        self.assertEqual(checked.limit, limited)
        root = await self.driver.graph.aget_state(self.driver.config)
        self.assertIsNone(root.values["compaction_link"])
        self.assertEqual(self.rows(*before), before)
        self.assertFalse(self.successor_rows())
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_actual_sql_failure_rolls_back_original_step_count_and_receipt(self):
        successor = await self.pending()
        before = self.rows("model_steps", "model_attempts", "budget_accounts", "artifacts")
        original = SqliteUnitOfWork.store_receipt
        reached = []

        def broken(tx, *args, **kwargs):
            result = original(tx, *args, **kwargs)
            if args[:2] == ("logical_step:" + self.identity.run_id, successor.request.request_id):
                reached.append(tx.execute("SELECT count(*) FROM model_steps WHERE request_id=?",
                    (successor.request.request_id,)).fetchone()[0])
                tx.execute("SELECT * FROM missing_successor_preparation_commit")
            return result

        with patch.object(SqliteUnitOfWork, "store_receipt", side_effect=broken, autospec=True):
            with self.assertRaises(sqlite3.OperationalError):
                await self.next_segment()
        self.assertEqual(reached, [1])
        self.assertEqual(self.rows(*before), before)
        self.assertIsNone(self.successor_receipt())
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()

    async def test_changed_source_after_verification_cannot_count_successor(self):
        await self.pending()
        before = self.rows("model_steps", "model_attempts", "artifacts")
        original = self.successor_active.verifier.inspect
        reached = []

        def invalidate(*args, **kwargs):
            inspected = original(*args, **kwargs)
            with self.db.transaction() as tx:
                self.sources.invalidate(tx, run_id=self.identity.run_id, source_id="loop_trigger",
                    expected_validity_version=1, status="stale", reason="withdrawn", actor="runtime", server_now=self.now)
                tx.commit()
            reached.append(True)
            return inspected

        with patch.object(self.successor_active.verifier, "inspect", side_effect=invalidate):
            with self.assertRaises(AdmissionDenied):
                await self.next_segment()
        self.assertEqual(reached, [True])
        self.assertEqual(self.rows(*before), before)
        self.assertIsNone(self.successor_receipt())
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_cancelled_passive_call_keeps_original_preparation_worker_and_exact_result(self):
        await self.pending()
        entered, release = Event(), Event()
        original = self.gateway.register_successor_step

        def blocked(*args, **kwargs):
            entered.set()
            if not release.wait(30):
                raise AssertionError("Original successor preparation was not released")
            return original(*args, **kwargs)

        expected, segment_id = self.position, self.segment()
        with patch.object(self.gateway, "register_successor_step", side_effect=blocked):
            owner = asyncio.create_task(self.coordinator.advance(expected, segment_id))

            async def wait_original():
                return await asyncio.shield(owner)

            caller = asyncio.create_task(wait_original())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 20))
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                self.assertFalse(owner.done())
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                    self.coordinator.capture_idle()
                with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                    with self.health.lifecycle.hold_ingress():
                        self.fail("Preparation worker lost its lifecycle owner")
                self.assertIsNone(self.successor_receipt())
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_ACCESS_BUSY"):
                    await self.coordinator.advance(expected, segment_id)
                waiting = asyncio.create_task(wait_original())
                await asyncio.sleep(0)
                self.assertFalse(waiting.done())
                waiting.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await waiting
                self.assertFalse(owner.done())
            finally:
                release.set()
                await asyncio.gather(caller, return_exceptions=True)
                self.position = await asyncio.shield(owner)
        self.assertEqual(self.position.tasks[-1].node, "successor_adoption_gate")
        proof = await self.driver.inspect_compaction_link(self.position)
        self.assertEqual(proof.link.preparation, self.successor_receipt())
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()


if __name__ == "__main__":
    unittest.main()
