"""Original retained owner consumes a question's verified post-wait pause.

The SDK traffic is offline. This covers the two-request control boundary, not
the full question/actor/evaluator/reporter workflow or public execution.
"""

import asyncio
import os
import unittest

from devflow.application.runs.control import PauseCommand
from tests.models import test_retained_run_driver as retained
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


@unittest.skipUnless(os.name == "nt", "Uses the actual Windows workspace")
class QuestionControlDriverTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    setUp = retained.RetainedDriverContract.setUp
    run_service = retained.RetainedDriverContract.run_service
    rows = retained.RetainedDriverContract.rows
    facts = retained.RetainedDriverContract.facts
    driver_factory = retained.RetainedDriverContract.driver_factory
    drain_pump = retained.RetainedDriverContract.drain_pump
    checkpoints = retained.RetainedDriverContract.checkpoints
    asyncSetUp = retained.RetainedDriverContract.asyncSetUp
    http_transport = retained.RetainedDriverContract.http_transport
    release_original_io = retained.RetainedDriverContract.release_original_io
    until = retained.RetainedDriverContract.until
    cancel = retained.RetainedDriverContract.cancel
    assert_cancelled_once = retained.RetainedDriverContract.assert_cancelled_once

    def intents(self):
        with self.db.snapshot() as connection:
            return [dict(row) for row in connection.execute(
                "SELECT i.* FROM question_resume_intents i JOIN questions q ON q.id=i.question_id "
                "WHERE q.run_id=?", (self.run["id"],))]

    async def test_consumed_answer_pauses_after_wait_then_continues_original_owner(self):
        self.question_before_plan = True
        entered, release = asyncio.Event(), asyncio.Event()
        self.addCleanup(release.set)
        original_after = self.runtime.after_wait
        calls = []

        async def after_wait(identity, request, consumption, entry):
            calls.append((identity, request, consumption, entry))
            entered.set()
            await release.wait()
            return await original_after(identity, request, consumption, entry)

        self.runtime.after_wait = after_wait
        self.pump.start()
        await self.until(lambda: len(self.sent) == 1)
        self.releases[0].set()
        await self.until(lambda: self.pump.phase == "human_wait")
        original_loop, original_watch = self.pump._task, self.pump.supervisor._task
        wait = self.pump.position.waits[0]
        binding = wait.binding
        question = self.human.get(self.identity, binding)
        answer_request = {
            "question_revision": binding.revision,
            "expected_question_version": question["version"],
            "disposition": "submitted", "values": {"target": "Original target"},
        }
        answer = self.human.answer(self.identity, binding, answer_request,
                                   idempotency_key="question-control-answer")
        self.assertEqual(answer["input"]["status"], "received")
        intent = self.human.pending_intent(self.identity, binding)
        self.pump.notify()
        await asyncio.wait_for(entered.wait(), 90)
        settled = self.intents()
        self.assertEqual(len(settled), 1)
        self.assertEqual((settled[0]["id"], settled[0]["status"]), (intent.intent_id, "settled"))
        self.assertEqual(calls[0][2].intent_id, intent.intent_id)
        self.assertEqual(calls[0][3].binding, binding)
        confirmed = self.rows("questions")[0]
        self.assertEqual(confirmed["settled"], 1)
        self.assertEqual(confirmed["confirmed_segment_id"], settled[0]["dispatch_segment_id"])
        segment = next(row for row in self.rows("graph_segments")
                       if row["id"] == confirmed["confirmed_segment_id"])
        self.assertEqual((segment["operation"], segment["status"]), ("resume", "settled"))
        with self.db.snapshot() as connection:
            run = connection.execute("SELECT blocking_question_id,received_input_seq,applied_input_seq "
                                     "FROM runs WHERE id=?", (self.run["id"],)).fetchone()
        self.assertEqual(tuple(run), (None, 1, 0))
        self.assertEqual(self.rows("run_input_entries")[0]["status"], "received")
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0,
            idempotency_key="question-control-pause", action="pause"))
        self.pump.notify()
        release.set()
        await self.until(lambda: self.service.get(self.run["id"])["pause_status"] == "paused"
                         and self.pump._turn_task is None)
        position = self.pump.position
        self.assertEqual(position.next_nodes, ("input_sync",))
        self.assertEqual(position.waits, ())
        before = await self.checkpoints()
        segments = self.rows("graph_segments")
        facts = await self.coordinator.inspect_stopped_boundary(position)
        self.assertEqual((facts.control_status, facts.control_reason), ("verified", "paused"))
        self.assertEqual(facts.control_task.node, "control_boundary")
        raw = await self.saver.aget_tuple({"configurable": {
            "thread_id": self.identity.graph_thread_id, "checkpoint_ns": "",
            "checkpoint_id": position.checkpoint_id,
        }})
        self.assertEqual(raw.checkpoint["channel_values"]["control_reason"], "ready")
        self.assertEqual(raw.checkpoint["channel_values"]["wait_route"], "paused")
        self.pump.notify()
        await asyncio.sleep(0.15)
        self.assertEqual(await self.checkpoints(), before)
        self.assertEqual(self.rows("graph_segments"), segments)
        self.assertEqual(self.intents(), settled)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(calls), 1)
        original_attempt, original_step = self.rows("model_attempts")[0], self.rows("model_steps")[0]
        self.assertEqual(original_attempt["status"], "completed")
        self.assertEqual(original_step["accepted_attempt_id"], original_attempt["id"])
        self.scheduler.set_pause(PauseCommand(self.run["id"], 1,
            idempotency_key="question-control-continue", action="continue"))
        self.pump.notify()
        await self.until(lambda: len(self.sent) == 2)
        self.assertEqual([role for role, _ in self.sent], ["planner", "planner"])
        self.assertIs(self.pump._task, original_loop)
        self.assertIs(self.pump.supervisor._task, original_watch)
        self.assertEqual(self.intents(), settled)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.rows("model_attempts")[0], original_attempt)
        self.assertEqual(self.rows("model_steps")[0], original_step)
        self.assertNotEqual(self.rows("model_steps")[1]["id"], original_step["id"])
        entries = self.rows("run_input_entries")
        self.assertEqual(len(entries), 1)
        self.assertEqual((entries[0]["kind"], entries[0]["status"]), ("answer", "applied"))
        with self.db.snapshot() as connection:
            cursors = connection.execute("SELECT received_input_seq,applied_input_seq FROM runs WHERE id=?",
                                         (self.run["id"],)).fetchone()
        self.assertEqual(tuple(cursors), (1, 1))
        applications = self.rows("input_applications")
        self.assertEqual(len(applications), 1)
        self.assertEqual(applications[0]["status"], "confirmed")
        self.assertEqual(self.human.answer(self.identity, binding, answer_request,
            idempotency_key="question-control-answer"), answer)
        self.assertEqual(self.rows("run_input_entries"), entries)
        self.assertEqual(self.rows("input_applications"), applications)
        self.assertEqual(self.intents(), settled)
        version, receipt = self.cancel("question-control-cancel")
        await self.assert_cancelled_once(attempts=2)
        self.assertEqual(self.cancelled_requests, ["planner"])
        self.assertEqual(self.intents(), settled)
        self.assertEqual(self.rows("model_attempts")[0], original_attempt)
        self.assertIsNone(self.rows("model_steps")[1]["accepted_attempt_id"])
        self.assertEqual(self.pump.cancellation.request_cancel(self.identity,
            expected_run_version=version, idempotency_key="question-control-cancel"), receipt)


if __name__ == "__main__":
    unittest.main()
