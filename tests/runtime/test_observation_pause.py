"""Pause after original tool completion must not lose observation accounting."""

import asyncio
import os
import unittest

from devflow.agent.decisions import record_loop_event
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from tests.runtime import test_tool_progress as progress_support


@unittest.skipUnless(os.name == "nt", "Actual Windows workspace required")
class ObservationPauseTests(unittest.IsolatedAsyncioTestCase):
    async def test_pause_after_group_result_preserves_original_observation(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        support = progress_support.ToolProgressTests("test_actual_sdk_read_result_count_and_replay_use_original_decision")
        support.addCleanup, support.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        support.enterAsyncContext = self.enterAsyncContext
        support.setUp()
        call = await support.setup_progress()
        f = support.fixture
        evidence = await support.complete(call)
        expected = await support.ledger.observation_progress(f.identity, support.group.group_ref, evidence)
        f.scheduler.set_pause(PauseCommand(f.run["id"], 0,
            idempotency_key="observation-pause", action="pause"))
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            await support.ledger.plan_snapshot(f.identity)
        with f.db.transaction() as tx, self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            f.scheduler.admit(tx, f.identity)
        progress = await support.ledger.observation_progress(f.identity, support.group.group_ref, evidence)
        self.assertEqual(progress, expected)
        previous, policy = await support.ledger.loop_snapshot(f.identity)
        update = record_loop_event(previous, support.event(progress), policy)
        await support.ledger.persist_loop_update(f.identity, previous, update)
        await support.ledger.persist_loop_update(f.identity, previous, update)
        with f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_loop_events").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?",
                                        (f.run["id"],)).fetchone()[0], 1)
        support.revoke()
        with self.assertRaises(AdmissionDenied):
            await support.ledger.observation_progress(f.identity, support.group.group_ref, evidence)
        self.assertEqual(len(f.http_calls), 2)


if __name__ == "__main__":
    unittest.main()
