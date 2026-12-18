"""Pause after fallback publication preserves the original stopped graph decision."""

import unittest
from unittest.mock import patch

from devflow.application.runs.control import PauseCommand
from tests.runtime import test_state12_run_driver as support


class FallbackPublicationPauseTests(support._FallbackPumpFixture, unittest.IsolatedAsyncioTestCase):
    async def test_published_fallback_survives_pause_before_graph_continuation(self):
        register = self.boundary.fallback.register
        advance = self.coordinator.advance
        publications = []
        published_checkpoints = []

        async def publish_then_pause(position):
            decision = await register(position)
            publications.append(decision)
            if len(publications) == 1:
                published_checkpoints.append(await self.checkpoint_rows())
                self.scheduler.set_pause(PauseCommand(
                    self.identity.run_id, 0, "pause_published_fallback", "pause"))
            return decision

        async def pause_after_candidate(*args, **kwargs):
            position = await advance(*args, **kwargs)
            if self.rows("agent_decisions")["agent_decisions"]:
                self.scheduler.set_pause(PauseCommand(
                    self.identity.run_id, 2, "pause_resumed_fallback", "pause"))
            return position

        with patch.object(self.boundary.fallback, "register", side_effect=publish_then_pause), \
                patch.object(self.coordinator, "advance", side_effect=pause_after_candidate):
            self.start_pump()
            original_task = self.pump._task
            await self.until(lambda: self.pump.phase == "paused"
                             and self.run_row()["pause_status"] == "paused")
            origin = self.pump.position
            self.assertEqual(origin.next_nodes, ("compaction_ready",))
            self.assertEqual(await self.checkpoint_rows(), published_checkpoints[0])
            self.assertEqual(len(publications), 1)
            original = self.rows("compaction_fallbacks")
            self.assertEqual(len(original["compaction_fallbacks"]), 1)
            self.assertEqual([role for role, _ in self.requests], ["compactor"])
            self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
            self.assertEqual(len(self.rows("model_steps")["model_steps"]), 1)
            self.assertTrue(self.rows("workspace_claims")["workspace_claims"])

            self.scheduler.set_pause(PauseCommand(
                self.identity.run_id, 1, "continue_published_fallback", "continue"))
            self.pump.notify()
            await self.until(lambda: self.pump.phase == "paused"
                             and self.run_row()["pause_status"] == "paused"
                             and self.run_row()["pause_generation"] == 3)

        self.assertIs(self.pump._task, original_task)
        self.assertEqual(len(publications), 2)
        self.assertEqual(publications[1], publications[0])
        self.assertEqual(self.rows("compaction_fallbacks"), original)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual([role for role, _ in self.requests], ["compactor", "planner"])
        self.assertEqual([item.closes for item in self.transports], [1, 1])
        with self.db.snapshot() as connection:
            step = connection.execute(
                "SELECT request_id,input_artifact_id FROM model_steps WHERE run_id=? AND role='planner'",
                (self.identity.run_id,)).fetchone()
        fallback = publications[0]
        self.assertEqual(tuple(step), (fallback.result.request.original_request.request_id,
                                      fallback.original_input_ref.artifact_id))
        self.assertEqual(self.rows("compaction_successors", "compaction_adoptions"),
                         {"compaction_successors": [], "compaction_adoptions": []})
        await self.cancel_original()


if __name__ == "__main__":
    unittest.main()
