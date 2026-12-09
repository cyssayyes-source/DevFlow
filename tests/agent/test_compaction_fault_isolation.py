"""Positive retired-fault evidence cannot grant state12 accepted continuation."""

import unittest
from unittest.mock import AsyncMock, patch

from devflow.agent.compaction_fallback_documents import (
    CompactionFallbackDocumentError, encode_compaction_fallback_document,
)
from devflow.agent.fallback_run import continuation_route
from devflow.runtime.compaction_driver import CompactionRunBoundary
from devflow.runtime.compaction_failure import StoppedCompactionFailure
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.agent import RunGraphError
from devflow.runtime.ports.compaction_fallback import CompactionFallback
from tests.runtime import test_compaction_failure as fault_support
from tests.runtime import test_fallback_execution as support


class CompactionFaultIsolationTests(support.FallbackExecutionFixture, unittest.IsolatedAsyncioTestCase):
    response = fault_support.CompactionFailureTests.response

    async def test_original_fault_evidence_does_not_authorize_old_fallback_path(self):
        request = await self.prepare_summary()
        await self.to_summary_result()
        self.assertEqual(self.position.next_nodes, ("compaction_result",))
        inspector = StoppedCompactionFailure(self.coordinator, self.runtime)
        inspected = await inspector.inspect(self.position)
        self.assertEqual(inspected.proof.request, request)
        self.assertEqual(inspected.proof.outcome.kind, "fault")
        self.assertEqual(inspected.error_code, "MODEL_RESPONSE_INVALID")
        self.assertTrue(inspected.retirement_ref)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        original = self.immutable_rows()
        control = self.rows("runs", "workspace_claims", "graph_segments", "run_events")
        checkpoints = await self.checkpoint_rows()

        # A hash-shaped reference derived from read evidence is not a receipt.
        unregistered = CompactionFallback(inspected.proof, self.material.original.input_ref,
                                          "compaction_fallback_" + inspected.sha256)
        with self.assertRaises(CompactionFallbackDocumentError):
            encode_compaction_fallback_document(unregistered)
        snapshot = await self.driver.graph.aget_state(self.driver.config)
        loader = AsyncMock(side_effect=AssertionError("Loaded an accepted continuation for a fault"))
        with patch.object(self, "load_compaction_continuation", loader):
            with self.assertRaises(RunGraphError):
                await continuation_route(self, snapshot.values)
        loader.assert_not_awaited()

        boundary = CompactionRunBoundary(self.coordinator, self.runtime)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_RESULT_UNAVAILABLE"):
            await boundary.before_advance(self.position)
        self.assertEqual(await inspector.inspect(self.position), inspected)
        self.assertEqual(self.immutable_rows(), original)
        self.assertEqual(self.rows(*control), control)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.rows("compaction_ready", "compaction_fallbacks", "compaction_candidate_fallbacks",
                                   "compaction_successors", "compaction_adoptions"),
                         {name: [] for name in ("compaction_ready", "compaction_fallbacks",
                             "compaction_candidate_fallbacks", "compaction_successors", "compaction_adoptions")})
        self.assertEqual([role for role, _ in self.requests], ["compactor"])
        self.assertEqual([item.closes for item in self.transports], [1])
        self.assertTrue(control["workspace_claims"])
        self.assertEqual(self.health.snapshot().status, "healthy")


if __name__ == "__main__":
    unittest.main()
