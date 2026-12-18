"""Cancellation must reconcile exact saved graph receipts before disposition."""

import asyncio
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.graph_documents import decode_graph_document
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.cancellation import RunCancellationService
from devflow.application.runs.graph import AppliedInputs, GraphPosition
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class CancellationReceiptTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_agent()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()
        self.cancellation = RunCancellationService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway,
            projection_policy=ApprovalRedactionPolicy("cancel_receipt_test_v1", 1))

    async def cancel(self):
        intent = self.cancellation.request_cancel(self.identity,
            expected_run_version=self.service.get(self.run["id"])["version"], idempotency_key="original_cancel")
        with patch.object(self.coordinator, "advance", side_effect=AssertionError("no new graph step")), \
                patch.object(self.coordinator, "resume", side_effect=AssertionError("no new resume")), \
                patch.object(self.coordinator, "apply_inputs", side_effect=AssertionError("no new input write")):
            return await self.cancellation.settle_cancel(self.identity, command_id=intent["command_id"])

    async def test_saved_input_application_is_confirmed_before_terminal_disposition(self):
        self.runtime.inputs.guidance(self.run["id"], {"kind": "guidance", "text": "Persist the exact new constraint"},
            idempotency_key="saved_guidance")
        batch = self.runtime.inputs.prepare_application(self.identity, self.position)
        self.assertIsNotNone(batch)
        segment_id = self.segment()
        with patch.object(self.runtime.inputs, "confirm_application", side_effect=RuntimeError("lost confirmation")):
            with self.assertRaisesRegex(RuntimeError, "lost confirmation"):
                await self.coordinator.apply_inputs(self.position, segment_id, batch)
        saved = await self.driver.inspect()
        with self.db.snapshot() as connection:
            segment = dict(connection.execute("SELECT * FROM graph_segments WHERE id=?", (segment_id,)).fetchone())
            self.assertEqual(segment["status"], "settled")
            self.assertEqual(decode_graph_document(segment["position"].encode(), expected_type=GraphPosition), saved)
            original = dict(connection.execute("SELECT * FROM input_applications WHERE id=?", (batch.batch_id,)).fetchone())
            self.assertEqual((original["status"], original["dispatch_segment_id"]), ("prepared", segment_id))
        snapshot = await self.driver.graph.aget_state(self.driver.config)
        self.assertEqual(snapshot.values["input_cursor"], {"applied_input_seq": batch.to_seq, "context_revision": batch.context_revision})
        result = await self.cancel()
        with self.db.snapshot() as connection:
            application = dict(connection.execute("SELECT * FROM input_applications WHERE id=?", (batch.batch_id,)).fetchone())
            self.assertEqual(application["status"], "confirmed")
            evidence = decode_graph_document(application["evidence"].encode(), expected_type=AppliedInputs)
            self.assertEqual(evidence.position, saved)
            self.assertEqual(evidence.batch, batch)
            self.assertEqual(application["dispatch_segment_id"], segment_id)
            self.assertEqual(connection.execute("SELECT status FROM run_input_entries").fetchone()[0], "applied")
            run = connection.execute("SELECT * FROM runs WHERE id=?", (self.run["id"],)).fetchone()
            self.assertEqual((run["applied_input_seq"], run["context_revision"]), (batch.to_seq, batch.context_revision))
            self.assertEqual(run["result_message_id"], result["result_message_id"])
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='input.applied'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='input.not_applied'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
        self.assertEqual(await self.driver.inspect(), saved)
        self.assertEqual(self.requests, [])

    async def test_saved_question_consumption_is_confirmed_without_repeating_resume(self):
        self.question_before_plan = True
        for _ in range(16):
            if self.position.kind == "human_wait":
                break
            await self.next_segment()
        else:
            self.fail("Question did not enter its real wait")
        binding = self.position.waits[0].binding
        question = self.human.get(self.identity, binding)
        self.human.answer(self.identity, binding, {"question_revision": binding.revision,
            "expected_question_version": question["version"], "disposition": "submitted",
            "values": {"target": "Keep this exact answer"}}, idempotency_key="saved_answer")
        intent = self.human.pending_intent(self.identity, binding)
        self.assertIsNotNone(intent)
        segment_id = self.segment()
        with patch.object(self.human, "confirm_wait", side_effect=RuntimeError("lost wait confirmation")):
            with self.assertRaisesRegex(RuntimeError, "lost wait confirmation"):
                await self.coordinator.resume(self.position, segment_id, intent)
        saved = await self.driver.inspect()
        evidence = await self.driver.inspect_wait(binding)
        self.assertEqual((evidence.status, evidence.intent_id), ("consumed", intent.intent_id))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM graph_segments WHERE id=?", (segment_id,)).fetchone()[0], "settled")
            self.assertEqual(connection.execute("SELECT settled FROM questions WHERE id=?", (binding.wait_id,)).fetchone()[0], 0)
        await self.cancel()
        with self.db.snapshot() as connection:
            question = connection.execute("SELECT * FROM questions WHERE id=?", (binding.wait_id,)).fetchone()
            self.assertEqual((question["status"], question["settled"]), ("answered", 1))
            original_intent = connection.execute("SELECT * FROM question_resume_intents WHERE id=?", (intent.intent_id,)).fetchone()
            self.assertEqual(original_intent["status"], "settled")
            self.assertEqual(original_intent["dispatch_segment_id"], segment_id)
            entry = connection.execute("SELECT * FROM run_input_entries WHERE id=?", (question["answer_input_id"],)).fetchone()
            self.assertEqual(entry["status"], "not_applied")
            self.assertIn("Keep this exact answer", entry["payload"])
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
        self.assertEqual(await self.driver.inspect(), saved)
        self.assertEqual(len(self.requests), 1)


if __name__ == "__main__":
    unittest.main()
