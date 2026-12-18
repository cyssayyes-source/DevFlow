"""Original compactor limit proofs through the retained failure settlement."""

import asyncio
from dataclasses import asdict
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.graph_documents import encode_graph_document
from devflow.agent.model_loop_limit import StoppedModelLoopReader
from devflow.runtime.failure import RunFailureService
from devflow.agent.state.logical_model import ModelLoopLimit
from devflow.application.common.errors import StorageError
from tests.runtime import test_logical_preparation as logical_support
from tests.runtime.test_successor_execution import SuccessorExecutionFixture
from tests.runtime.test_successor_preparation_live import SuccessorPreparationFixture


class _LimitFixture:
    async def begin_compaction_limit(self):
        _, request = await self.register_request()
        for identifier in ("original_limit_one", "original_limit_two"):
            prior = logical_support.LogicalPreparationTests.role_request(self, identifier)
            await self.runtime.prepare_logical_model_step(self.identity, prior)
        original = self.rows("model_steps", "model_attempts", "artifacts", "generic_context_assemblies")
        for _ in range(5):
            if self.position.next_nodes == ("compaction_limit",):
                break
            await self.next_segment()
        self.assertEqual(self.position.next_nodes, ("compaction_limit",))
        self.assertEqual(self.rows(*original), original)
        self.assertEqual((self.requests, self.transports, self.credential_reads), ([], [], []))
        limit = self.logical_receipt(request)
        self.assertIsInstance(limit, ModelLoopLimit)
        self.assertEqual((limit.request, limit.consumed_loops, limit.max_loops),
                         (request.summary_request, 2, 2))
        self.coordinator._loop_limit_reader = StoppedModelLoopReader
        self.failure = RunFailureService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway, projection_policy=self.display.policy)
        return limit

    def assert_retained(self):
        with self.db.snapshot() as connection:
            run = connection.execute("SELECT result_message_id FROM runs WHERE id=?",
                                     (self.identity.run_id,)).fetchone()
            self.assertIsNone(run[0])
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?",
                (self.identity.run_id,)).fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE run_id=? AND type='run.finished'",
                (self.identity.run_id,)).fetchone()[0], 0)


class CompactionLoopFailureTests(_LimitFixture, SuccessorExecutionFixture, unittest.IsolatedAsyncioTestCase):
    async def test_original_compactor_limit_retains_cancelled_waiter_and_settles_once(self):
        limit = await self.begin_compaction_limit()
        proof = await self.coordinator.inspect_model_loop_limit(self.position)
        self.assertEqual((proof.position, proof.task, proof.limit),
                         (self.position, self.position.tasks[0], limit))
        checkpoints = await self.checkpoint_rows()
        originals = self.rows("model_steps", "model_attempts", "compaction_model_requests", "graph_segments")
        intent = await self.failure.request_loop_failure(self.position)
        self.assertEqual(intent["origin"]["limit"], asdict(limit))
        self.assertEqual(intent["origin"]["position"], loads(encode_graph_document(self.position)))
        self.assertEqual(set(intent["origin"]), {"error_code", "segment_id", "position", "limit"})
        self.assert_retained()
        entered, release = asyncio.Event(), asyncio.Event()
        original_drain = self.coordinator.drain_for_termination

        async def delayed(*args):
            entered.set()
            await release.wait()
            return await original_drain(*args)

        with patch.object(self.coordinator, "drain_for_termination", side_effect=delayed):
            waiter = asyncio.create_task(self.failure.settle_failure(self.identity, timeout=20))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                owner = self.failure._settlements[self.identity]
                waiter.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await waiter
                self.assertFalse(owner.done())
                self.assert_retained()
            finally:
                release.set()
                result = await self.failure.settle_failure(self.identity, timeout=20)
                await asyncio.gather(waiter, return_exceptions=True)
        self.assertEqual(result["status"], "failed")
        with self.db.snapshot() as connection:
            self.assertEqual(tuple(connection.execute("SELECT status,stop_reason FROM runs WHERE id=?",
                (self.identity.run_id,)).fetchone()), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
            events = connection.execute("SELECT payload FROM run_events WHERE run_id=? AND type='run.finished'",
                (self.identity.run_id,)).fetchall()
            self.assertEqual(len(events), 1)
            self.assertEqual(loads(events[0][0])["validation_status"], "not_run")
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?",
                (self.identity.run_id,)).fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM messages WHERE run_id=? AND usage_class='run_result'",
                (self.identity.run_id,)).fetchone()[0], 1)
        settled = self.rows("runs", "command_receipts", "artifacts", "run_events", "messages", "budget_accounts")
        with patch.object(self.coordinator, "inspect_model_loop_limit", side_effect=AssertionError("Repeated live proof")), \
                patch.object(self.coordinator, "inspect_compaction_result", side_effect=AssertionError("Repeated summary read")):
            self.assertEqual(await self.failure.request_loop_failure(self.position), intent)
            self.assertEqual(await self.failure.settle_failure(self.identity), result)
        self.assertEqual(self.rows(*settled), settled)
        self.assertEqual(self.rows(*originals), originals)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual((self.requests, self.transports, self.credential_reads), ([], [], []))
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_corrupt_original_limit_receipt_faults_without_terminal_or_claim_release(self):
        limit = await self.begin_compaction_limit()
        checkpoints = await self.checkpoint_rows()
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope=? AND idempotency_key=?",
                ("logical_step:" + self.identity.run_id, limit.request.request_id))
            tx.commit()
        with self.assertRaisesRegex(StorageError, "LOGICAL_MODEL_RECEIPT_CORRUPT"):
            await self.failure.request_loop_failure(self.position)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed and self.gateway._closed and self.tool_gateway._closed)
        with self.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM command_receipts WHERE scope=?",
                ("failure:" + self.identity.run_id,)).fetchone())
        self.assert_retained()
        self.assertEqual(await self.checkpoint_rows(), checkpoints)


class PriorCompactionGateTests(_LimitFixture, SuccessorPreparationFixture, unittest.IsolatedAsyncioTestCase):
    async def test_state10_compactor_gate_does_not_gain_state11_failure_authority(self):
        limit = await self.begin_compaction_limit()
        before = self.rows("runs", "command_receipts", "run_events", "workspace_claims")
        with self.assertRaises(ValueError):
            await self.failure.request_loop_failure(self.position)
        with self.db.transaction() as tx:
            segment = tx.execute("SELECT id FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                (self.identity.run_id,)).fetchone()
            origin = {"error_code": "MODEL_LOOP_LIMIT_REACHED", "segment_id": segment[0],
                      "position": loads(encode_graph_document(self.position)), "limit": asdict(limit)}
            with self.assertRaisesRegex(StorageError, "MODEL_LOOP_LIMIT_ORIGIN_CORRUPT"):
                self.failure._loop_origin(tx, self.identity, origin)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertNotIn(self.identity, self.gateway._stopped)
        self.assert_retained()


if __name__ == "__main__":
    unittest.main()
