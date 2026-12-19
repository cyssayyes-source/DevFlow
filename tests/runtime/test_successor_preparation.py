"""Successor preparation remains explicit and never grants ordinary dispatch."""

import asyncio
import unittest
from unittest.mock import patch

from devflow.runtime.compaction_successor_context import SuccessorContextVerifier
from devflow.runtime.compaction_successor_steps import ActiveSuccessorPreparation, SuccessorStepPreparation
from devflow.runtime.models import _ROLE_SCHEMAS
from devflow.application.common.errors import AdmissionDenied
from tests.runtime import test_compaction_replacement as support
from tests.runtime import test_compaction_successor as successor_support


class PendingSuccessorCompatibilityTests(support._Fixture, unittest.IsolatedAsyncioTestCase):
    history_padding = successor_support.CompactionSuccessorTests.history_padding
    prepare_useful = successor_support.CompactionSuccessorTests.prepare_useful

    async def test_original_graph_and_generic_gateway_cannot_prepare_a_pending_successor(self):
        await self.prepare_useful()
        successor = await self.successors.register(self.position)
        verifier = SuccessorContextVerifier(self.coordinator, self.runtime)
        inspected = await asyncio.to_thread(verifier.inspect, self.identity, successor.request)
        before = self.rows("model_steps", "model_attempts", "command_receipts", "artifacts", "run_events",
                           "compaction_successors", "generic_context_assemblies", "agent_role_requests")
        checkpoints = await self.checkpoint_rows()
        active = ActiveSuccessorPreparation(self.coordinator, self.runtime)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_CONTINUATION_REQUIRED"):
            await active.load_compaction_successor(self.identity, successor.compaction)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_SUCCESSOR_GRAPH_REQUIRED"):
            await active.prepare_successor_step(self.identity, successor)
        # Historical proof plus a constructed value is deliberately not a live preparation capability.
        preparation = SuccessorStepPreparation(verifier, inspected, self.position, "not_an_active_segment")
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("Published pending context")):
            with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_SUCCESSOR_GRAPH_REQUIRED"):
                await asyncio.to_thread(self.gateway.register_successor_step, self.identity, preparation)
            with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_SUCCESSOR_PREPARATION_REQUIRED"):
                await asyncio.to_thread(self.gateway.register_logical_step,
                    self.identity, successor.request, preparation.request(),
                    expected_output_schema=_ROLE_SCHEMAS[successor.request.role], basis=inspected.record.basis,
                    input_token_bound=successor.measurement.input_tokens,
                    counter_version=successor.measurement.counter_version)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()


if __name__ == "__main__":
    unittest.main()
