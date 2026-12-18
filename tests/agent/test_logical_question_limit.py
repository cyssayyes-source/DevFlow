"""Consume a last-slot question before the next logical preparation is limited.

Actual graph/Human/input/RunDriver services and an offline ChatModel are used.
Initial Run creation and startup profile selection retain A's explicit fixture.
"""

import asyncio
import unittest
from unittest.mock import patch

from contracts.model_attempt_v1 import validate_attempt_result
from contracts.validation import loads
from devflow.agent.graph_documents import decode_graph_document
from devflow.application.runs.control import PauseCommand
from devflow.application.runs.graph import AppliedInputs, GraphPosition, ResumeIntent
from devflow.agent.state.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_logical_preparation as preparation_support
from tests.runtime import test_loop_run_driver as support


setUpModule = support.setUpModule


class LogicalQuestionLimitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.h = support.LoopRunDriverTests()
        self.h.addCleanup, self.h.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        insert = preparation_support.insert_loop_run

        def one_slot(*args, **kwargs):
            return insert(*args, **(kwargs | {"max_loops": 1}))

        with patch.object(preparation_support, "insert_loop_run", one_slot):
            self.h.setUp()
        self.f = self.h.f
        self.f.question_before_plan = True
        self.polls = 0

    async def asyncSetUp(self):
        self.h.cleanup = self.cleanup
        await self.h.asyncSetUp()
        f = self.f
        f.scheduler.clock = lambda: f.now
        f.gateway.clock = lambda: f.now
        original = self.h.pump._state

        def observe_state():
            value = original()
            self.polls += 1
            return value

        self.h.pump._state = observe_state

    async def cleanup(self):
        try:
            if self.h.pump._task is not None:
                self.assertTrue(await self.h.pump.stop_and_drain(timeout=60))
        finally:
            try:
                self.assertTrue(await self.f.gateway.drain(timeout=5))
            finally:
                try:
                    self.assertTrue(await self.f.coordinator.drain_cleanup())
                finally:
                    results = await asyncio.gather(*(driver.stop_and_drain(timeout=5)
                        for driver in self.f.drivers), return_exceptions=True)
                    for result in results:
                        if isinstance(result, BaseException):
                            raise result
                        self.assertTrue(result.driver_stopped and result.writers_stopped)
                    self.f.drivers.clear()

    async def until(self, predicate):
        async with asyncio.timeout(120):
            while not predicate():
                if self.h.pump._task.done():
                    self.fail(f"Driver stopped before the expected boundary: {self.h.pump._task.result()}")
                await asyncio.sleep(0.01)

    def run_row(self):
        with self.f.db.snapshot() as db:
            return dict(db.execute("SELECT * FROM runs WHERE id=?", (self.f.identity.run_id,)).fetchone())

    def model_facts(self):
        f = self.f
        return tuple(f.rows(name) for name in (
            "model_steps", "model_attempts", "model_retirements", "model_usage_evidence", "role_candidates"))

    async def test_answer_while_paused_consumes_original_wait_before_limit(self):
        f = self.f
        with patch.object(f.runtime, "loop_snapshot", side_effect=AssertionError("Old loop gate")), \
                patch.object(f.runtime, "question_comparison_digest", side_effect=AssertionError("Old question limit")):
            self.h.start()
            await self.until(lambda: self.h.pump.phase == "human_wait")
            original_loop, original_watch = self.h.pump._task, self.h.pump.supervisor._task
            position = self.h.pump.position
            self.assertEqual(position.kind, "human_wait")
            self.assertEqual(len(position.waits), 1)
            target = position.waits[0]
            binding = target.binding
            self.assertEqual(binding.kind, "question")
            self.assertTrue(target.checkpoint_namespace)
            self.assertEqual(self.run_row()["status"], "waiting_input")
            self.assertIsNone(self.run_row()["stop_reason"])
            self.assertEqual(len(f.rows("workspace_claims")), 1)
            self.assertEqual([role for role, _ in f.requests], ["planner"])
            self.assertEqual(len(f.credential_reads), 1)
            self.assertEqual([row["kind"] for row in f.rows("role_candidates")], ["ask_question"])
            attempt = f.rows("model_attempts")[0]
            request, result = loads(attempt["request"]), loads(attempt["result"])
            validate_attempt_result(result, request=request)
            self.assertEqual((result["status"], result["response_complete"]), ("completed", True))
            self.assertTrue(attempt["local_retirement_ref"])
            prepared, = f.preparations()
            self.assertIsInstance(prepared, PreparedLogicalModel)
            self.assertEqual((prepared.ordinal, prepared.max_loops), (1, 1))
            original_model = self.model_facts()

            f.scheduler.set_pause(PauseCommand(f.identity.run_id, 0, "last_question_pause", "pause"))
            self.h.pump.notify()
            await self.until(lambda: self.run_row()["pause_status"] == "paused")
            self.assertEqual(self.h.pump.position, position)
            question = f.human.get(f.identity, binding)
            answer_request = {"question_revision": binding.revision,
                "expected_question_version": question["version"], "disposition": "submitted",
                "values": {"target": "Original requested target"}}
            answer = f.human.answer(f.identity, binding, answer_request, idempotency_key="last_question_answer")
            intent = f.human.pending_intent(f.identity, binding)
            self.assertEqual(intent.target, target)
            self.assertEqual(answer["input"]["status"], "received")
            intents = f.rows("question_resume_intents")
            self.assertEqual(len(intents), 1)
            self.assertEqual((intents[0]["id"], intents[0]["status"]), (intent.intent_id, "pending"))
            parked = await f.checkpoint_rows()
            facts = (f.rows("run_input_entries"), f.rows("question_resume_intents"),
                     f.rows("command_receipts"), f.rows("run_events"), f.accounting())
            before_polls = self.polls
            self.h.pump.notify()
            await self.until(lambda: self.polls > before_polls)
            self.assertEqual(self.h.pump.position, position)
            self.assertEqual(await f.checkpoint_rows(), parked)
            self.assertEqual(f.human.pending_intent(f.identity, binding), intent)
            self.assertEqual(f.human.answer(f.identity, binding, answer_request,
                                           idempotency_key="last_question_answer"), answer)
            self.assertEqual((f.rows("run_input_entries"), f.rows("question_resume_intents"),
                f.rows("command_receipts"), f.rows("run_events"), f.accounting()), facts)
            self.assertEqual(self.model_facts(), original_model)
            self.assertEqual((self.run_row()["received_input_seq"], self.run_row()["applied_input_seq"]), (1, 0))
            self.assertEqual(f.rows("input_applications"), [])
            self.assertFalse(any(row["operation"] == "resume" for row in f.rows("graph_segments")))
            self.assertFalse(self.h.pump._task.done())

            with patch.object(f.runtime, "_build", side_effect=AssertionError("Exhausted loop rebuilt context")), \
                    patch.object(f.gateway, "request_once", side_effect=AssertionError("Exhausted loop sent a request")):
                f.scheduler.set_pause(PauseCommand(f.identity.run_id, 1, "last_question_continue", "continue"))
                self.h.pump.notify()
                outcome = await asyncio.wait_for(self.h.pump.wait(), 180)

        self.assertEqual((outcome.status, outcome.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
        self.assertEqual(outcome.position.next_nodes, ("loop_limit_gate",))
        self.assertIs(self.h.pump._task, original_loop)
        self.assertIs(self.h.pump.supervisor._task, original_watch)
        await asyncio.wait_for(self.h.pump.supervisor.wait(), 5)
        self.assertEqual(self.model_facts(), original_model)
        self.assertEqual((len(f.requests), len(f.credential_reads), len(f.transports)), (1, 1, 1))
        prepared_after, limit = f.preparations()
        self.assertEqual(prepared_after, prepared)
        self.assertIsInstance(limit, ModelLoopLimit)
        self.assertEqual((limit.consumed_loops, limit.max_loops, limit.request.role), (1, 1, "planner"))
        self.assertNotEqual(limit.request.request_id, prepared.request.request_id)
        final_intent, = f.rows("question_resume_intents")
        self.assertEqual(final_intent["status"], "settled")
        for name in ("id", "question_id", "kind", "target", "payload", "created_at"):
            self.assertEqual(final_intent[name], intents[0][name])
        entry, = f.rows("run_input_entries")
        self.assertEqual((entry["id"], entry["kind"], entry["status"]), (answer["input"]["id"], "answer", "applied"))
        application, = f.rows("input_applications")
        self.assertEqual(application["status"], "confirmed")
        evidence = decode_graph_document(application["evidence"].encode(), expected_type=AppliedInputs,
                                         expected_identity=f.identity)
        self.assertEqual(evidence.batch.input_ids, (entry["id"],))
        self.assertEqual(evidence.batch.to_seq, 1)
        segments = f.rows("graph_segments")
        resumes = [row for row in segments if row["operation"] == "resume"]
        self.assertEqual(len(resumes), 1)
        self.assertEqual(resumes[0]["id"], final_intent["dispatch_segment_id"])
        resumed = loads(resumes[0]["request"])
        self.assertEqual(decode_graph_document(canonical_bytes(resumed["expected"]), expected_type=GraphPosition,
                                              expected_identity=f.identity), position)
        self.assertEqual(decode_graph_document(canonical_bytes(resumed["intent"]), expected_type=ResumeIntent), intent)
        applications = [row for row in segments if row["operation"] == "apply_inputs"]
        self.assertEqual(len(applications), 1)
        self.assertEqual(applications[0]["id"], application["dispatch_segment_id"])
        applied_request = loads(applications[0]["request"])
        self.assertEqual(applied_request["batch"], loads(application["batch"]))
        self.assertEqual(applied_request["expected"], loads(application["origin"]))
        self.assertEqual(decode_graph_document(applications[0]["position"].encode(),
            expected_type=GraphPosition, expected_identity=f.identity), evidence.position)
        self.assertTrue(all(row["status"] == "settled" for row in segments))
        run = self.run_row()
        self.assertEqual((run["received_input_seq"], run["applied_input_seq"], run["context_revision"]), (1, 1, 1))
        self.assertIsNone(run["blocking_question_id"])
        self.assertIsNone(run["cancel_requested_at"])
        self.assertEqual(f.rows("workspace_claims"), [])
        messages = [row for row in f.rows("messages") if row["usage_class"] == "run_result"]
        self.assertEqual(len(messages), 1)
        self.assertEqual(run["result_message_id"], messages[0]["id"])
        events = [loads(row["payload"]) for row in f.rows("run_events") if row["type"] == "run.finished"]
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0]["status"], events[0]["validation_status"]), ("failed", "not_run"))
        self.assertEqual((f.accounting()["consumed"]["logical_steps"], f.accounting()["consumed"]["model_attempts"],
                          f.accounting()["consumed"]["tokens"]), (1, 1, 20))
        self.assertEqual(f.accounting()["reserved"], {"tokens": 0, "active_seconds": 0})
        final = f.rows("command_receipts"), f.rows("run_events"), f.rows("run_input_entries"), await f.checkpoint_rows()
        self.assertEqual(await self.h.pump.wait(), outcome)
        self.assertEqual(f.human.answer(f.identity, binding, answer_request,
                                       idempotency_key="last_question_answer"), answer)
        self.assertEqual((f.rows("command_receipts"), f.rows("run_events"), f.rows("run_input_entries"),
                          await f.checkpoint_rows()), final)


if __name__ == "__main__":
    unittest.main()
