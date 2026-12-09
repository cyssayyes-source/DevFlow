"""Actual fallback receipt survives a node failure before its graph output."""

import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.graph_adapter import GraphConflict
from devflow.agent.logical_model import preparation
from devflow.runtime.compaction_fallback_steps import ActiveFallbackPreparation
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.compaction_fallback import CompactionFallback
from devflow.runtime.ports.logical_model import PreparedLogicalModel
from tests.runtime import test_compaction_continuation as support


class _AfterPreparationCommit(RuntimeError):
    pass


class FallbackPreparationCommitWindowTests(support._Fixture, unittest.IsolatedAsyncioTestCase):
    async def prepare_fallback_step(self, identity, fallback):
        return await self.fallback_steps.prepare_fallback_step(identity, fallback)

    async def test_real_receipt_without_graph_output_cannot_authorize_send_or_resume(self):
        decision = await self.decide()
        await self.at_child("prepare_fallback_step")
        origin = self.position
        binding = CompactionFallback(decision.result, decision.original_input_ref, decision.decision_ref)
        self.fallback_steps = ActiveFallbackPreparation(self.coordinator, self.runtime)
        original = self.prepare_fallback_step
        preserved = self.rows("model_attempts", "model_retirements", "artifacts", "compaction_fallbacks",
                              "compaction_successors", "compaction_adoptions", "role_candidates")
        committed = []

        async def lose_node_output(identity, fallback):
            result = await original(identity, fallback)
            self.assertIsInstance(result, PreparedLogicalModel)
            committed.append(result)
            raise _AfterPreparationCommit("Original preparation committed before node output")

        with patch.object(self, "prepare_fallback_step", side_effect=lose_node_output):
            with self.assertRaises(_AfterPreparationCommit):
                await self.next_segment()
        self.assertEqual(len(committed), 1)
        result = committed[0]
        self.assertEqual((result.ordinal, result.max_loops), (2, 2))
        self.assertEqual(result.request, binding.result.request.original_request)
        self.assertEqual((result.step.input_ref, result.step.input_sha256),
                         (binding.original_input_ref.artifact_id, binding.original_input_ref.sha256))
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual(self.rows(*preserved), preserved)

        with self.db.snapshot() as connection:
            receipt = connection.execute(
                "SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                ("logical_step:" + self.identity.run_id, result.request.request_id)).fetchone()
            self.assertIsNotNone(receipt)
            self.assertEqual(preparation(loads(receipt[0])["preparation"]), result)
            self.assertEqual(connection.execute("SELECT count(*) FROM model_steps WHERE run_id=?",
                                               (self.identity.run_id,)).fetchone()[0], 2)
            failed = connection.execute("SELECT status FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                                        (self.identity.run_id,)).fetchone()
            self.assertEqual(failed[0], "unknown")
            self.assertIsNotNone(connection.execute("SELECT 1 FROM workspace_claims WHERE run_id=?",
                                                   (self.identity.run_id,)).fetchone())

        snapshot = await self.driver.graph.aget_state(self.driver.config, subgraphs=True)
        child = snapshot.tasks[0].state
        self.assertEqual(child.next, ("prepare_fallback_step",))
        self.assertEqual(child.config["configurable"]["checkpoint_id"], origin.tasks[-1].checkpoint_id)
        self.assertNotIn("prepared_fallback", child.values)
        self.assertNotIn("model_step", child.values)
        self.assertTrue(child.tasks[0].error)
        self.assertEqual(self.health.snapshot().status, "healthy")

        facts = self.immutable_rows()
        checkpoints = await self.checkpoint_rows()
        with self.assertRaises(GraphConflict):
            await self.driver.verify_fallback_preparation(self.identity, binding)
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_ACTIVE_DRIVER_REQUIRED"):
            await self.fallback_steps.prepare_fallback_step(self.identity, binding)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_FALLBACK_DISPATCH_NOT_ENABLED"):
            await self.gateway.request_once(self.identity, result.step)
        self.coordinator.stop_all()
        self.assertTrue(await self.coordinator.drain_for_termination(self.identity, timeout=5))
        self.assertTrue(await self.coordinator.drain_for_termination(self.identity, timeout=5))
        self.assertFalse(await self.coordinator.drain_run(self.identity, timeout=5))
        self.assertEqual(self.immutable_rows(), facts)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assert_original_send()


if __name__ == "__main__":
    unittest.main()
