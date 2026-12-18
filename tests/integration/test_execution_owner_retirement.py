"""Local shutdown preserves unknown graph history and its original stop proof."""

import asyncio
from dataclasses import replace
import os
import unittest
from unittest.mock import patch

from devflow.application.common.errors import AdmissionDenied
from tests.integration import test_execution_owner


@unittest.skipUnless(os.name == "nt", "Uses the original registered Windows execution owner")
class ExecutionOwnerRetirementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = test_execution_owner.ExecutionOwnerTests()
        self.f.addCleanup = self.addCleanup
        self.f.addAsyncCleanup = self.addAsyncCleanup
        self.f.enterAsyncContext = self.enterAsyncContext
        await self.f.asyncSetUp()

    async def refuse_original_node(self):
        f = self.f
        owner = f.build()
        with patch.object(owner.runtime, "require_confirmed_inputs",
                          side_effect=AdmissionDenied("TEST_ORIGINAL_NODE_REFUSED")):
            driver = owner.start(f.run["id"])
            outcome = await asyncio.wait_for(driver.wait(), 30)
        self.assertEqual(outcome.status, "refused")
        state = owner.coordinator._runs[driver.identity]
        self.assertEqual(len(state.drivers), 1)
        segments = f.rows("graph_segments")
        self.assertEqual([segment["status"] for segment in segments], ["settled", "unknown"])
        self.assertEqual(f.http_requests, [])
        self.assertEqual(f.credential_reads, [])
        return owner, driver, state, segments

    async def test_stopped_unknown_graph_is_locally_drained_but_never_capture_or_replay_ready(self):
        f = self.f
        owner, driver, state, segments = await self.refuse_original_node()
        self.assertTrue(await owner.stop_and_drain(timeout=5))
        self.assertTrue(state.terminal_drained)
        self.assertFalse(state.drained)
        self.assertEqual(len(state.drivers), 1)
        self.assertIs(owner.get(f.run["id"]), driver)
        self.assertEqual(f.rows("graph_segments"), segments)
        self.assertEqual(len(f.rows("workspace_claims")), 1)
        self.assertEqual(f.runs.get(f.run["id"])["status"], "recovering")
        self.assertFalse(any(row["type"] == "run.finished" for row in f.rows("run_events")))
        self.assertEqual(f.rows("graph_terminal_retirements"), [])
        with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
            owner.coordinator.capture_idle()
        with f.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_RETIREMENT_UNVERIFIED"):
                owner.coordinator.retirement_check(tx, driver.identity)
        before = f.durable()
        self.assertTrue(await owner.stop_and_drain(timeout=5))
        self.assertEqual(f.durable(), before)
        self.assertEqual(f.http_requests, [])

    async def test_original_writer_proof_is_required_and_failed_drain_can_retry(self):
        f = self.f
        owner, driver, state, segments = await self.refuse_original_node()
        owned = next(iter(state.drivers.values()))
        original = owned.driver.stop_and_drain
        async def writers_unverified(*args, **kwargs):
            proof = await original(*args, **kwargs)
            return replace(proof, writers_stopped=False)
        with patch.object(owned.driver, "stop_and_drain", side_effect=writers_unverified):
            self.assertFalse(await owner.stop_and_drain(timeout=0.1))
        self.assertFalse(state.terminal_drained)
        self.assertIs(owner.get(f.run["id"]), driver)
        self.assertEqual(f.rows("graph_segments"), segments)
        self.assertEqual(len(f.rows("workspace_claims")), 1)
        self.assertTrue(await owner.stop_and_drain(timeout=5))
        self.assertEqual(f.rows("graph_segments"), segments)
        self.assertEqual(f.http_requests, [])
