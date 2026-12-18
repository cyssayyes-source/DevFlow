"""Actual RunGraph, production facade, offline SDK, waits and Windows reads."""

import asyncio
import os
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.role_instructions import role_instruction
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.finalization import RunFinalizer
from devflow.application.common.artifacts import ArtifactRef
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class AgentRuntimeIntegration(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_agent()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_full_graph_uses_persisted_roles_and_reaches_completion_candidate(self):
        await self.open_graph()
        for _ in range(35):
            if self.position.kind == "completion_candidate":
                break
            await self.next_segment()
        else:
            self.fail("Actual RunGraph did not reach its completion boundary")
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor", "evaluator", "reporter"])
        for role, request in self.requests:
            body = loads(request.content)
            self.assertEqual(body["input"][0]["role"], "system")
            self.assertEqual(body["input"][0]["content"], role_instruction(role).content.decode())
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 4)
            self.assertEqual(connection.execute("SELECT count(*) FROM agent_role_requests").fetchone()[0], 4)
            self.assertEqual(connection.execute("SELECT count(*) FROM agent_completion_candidates").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments WHERE status<>'settled'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT status FROM runs WHERE id=?", (self.run["id"],)).fetchone()[0], "running")
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (self.run["id"],)).fetchone()[0], 1)
        self.assertTrue(await self.coordinator.drain_cleanup())

    async def test_confirmed_input_refreshes_control_before_next_plan_selection(self):
        await self.open_graph()
        for _ in range(14):
            with self.db.snapshot() as connection:
                planned = connection.execute("SELECT count(*) FROM agent_plans").fetchone()[0] == 1
            if planned and self.position.next_nodes == ("input_sync",):
                break
            await self.next_segment()
        else:
            self.fail("Planner did not reach its actual input boundary")
        original = await self.runtime.plan_snapshot(self.identity)
        self.assertIsNotNone(original.plan)
        self.runtime.inputs.guidance(self.run["id"],
            {"kind": "guidance", "text": "Explain the revised requirement"}, idempotency_key="revised-goal")
        batch = self.runtime.inputs.prepare_application(self.identity, self.position)
        self.assertIsNotNone(batch)
        self.position = await self.coordinator.apply_inputs(self.position, self.segment(), batch)
        self.rebuild_runtime()
        current = await self.runtime.plan_snapshot(self.identity)
        self.assertIsNone(current.plan)
        self.assertEqual((current.current_basis.applied_input_seq, current.current_basis.context_revision), (1, 1))
        with self.db.snapshot() as connection:
            count = connection.execute("SELECT count(*) FROM generic_context_assemblies").fetchone()[0]
            self.assertEqual(connection.execute("SELECT count(*) FROM agent_plan_invalidations").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM input_applications WHERE status='confirmed'").fetchone()[0], 1)
        self.assertEqual(await self.runtime.plan_snapshot(self.identity), current)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM generic_context_assemblies").fetchone()[0], count)
        self.assertEqual([role for role, _ in self.requests], ["planner"])
        self.assertTrue(await self.coordinator.drain_cleanup())

    async def test_registered_question_enters_real_wait_and_answer_becomes_confirmed_input(self):
        self.question_before_plan = True
        await self.open_graph()
        for _ in range(16):
            if self.position.kind == "human_wait":
                break
            await self.next_segment()
        else:
            self.fail("Registered question did not reach its actual interrupt")
        binding = self.position.waits[0].binding
        question = self.human.get(self.identity, binding)
        self.assertEqual((binding.kind, question["status"], question["prompt"]),
            ("question", "pending", "Choose the target"))
        self.rebuild_runtime()
        receipt = self.human.answer(self.identity, binding, {"question_revision": binding.revision,
            "expected_question_version": question["version"], "disposition": "submitted",
            "values": {"target": "Selected requirement"}}, idempotency_key="runtime-answer")
        self.assertEqual(receipt["input"]["status"], "received")
        self.position = await self.coordinator.resume(self.position, self.segment(),
            self.human.pending_intent(self.identity, binding))
        self.assertIsNone(self.service.get(self.run["id"])["blocking_question_id"])
        for _ in range(6):
            if self.position.next_nodes == ("input_sync",):
                break
            await self.next_segment()
        self.assertEqual(self.position.next_nodes, ("input_sync",))
        batch = self.runtime.inputs.prepare_application(self.identity, self.position)
        self.position = await self.coordinator.apply_inputs(self.position, self.segment(), batch)
        snapshot = await self.runtime.plan_snapshot(self.identity)
        self.assertEqual((snapshot.current_basis.applied_input_seq, snapshot.current_basis.context_revision), (1, 1))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM question_candidate_sources").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM question_resume_intents WHERE status='settled'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_input_entries WHERE kind='answer' AND status='applied'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments WHERE status<>'settled'").fetchone()[0], 0)
        self.assertEqual([role for role, _ in self.requests], ["planner"])


@unittest.skipUnless(os.name == "nt", "Actual Windows workspace required")
class AgentRuntimeReadIntegration(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    native_read = True

    def setUp(self):
        self.setup_agent()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_real_read_observation_reaches_next_model_and_completion_candidate(self):
        await self.open_graph()
        for _ in range(48):
            if self.position.kind == "completion_candidate":
                break
            await self.next_segment()
        else:
            self.fail("Actual RunGraph read continuation did not complete")
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor", "actor", "evaluator", "reporter"])
        continued = loads(self.requests[2][1].content)
        outputs = [item for item in continued["input"] if item.get("type") == "function_call_output"]
        self.assertEqual(len(outputs), 1)
        self.assertEqual(outputs[0]["call_id"], "original_native_call")
        self.assertIn("verified second", outputs[0]["output"])
        with self.db.snapshot() as connection:
            call = connection.execute("SELECT * FROM tool_calls").fetchone()
            observation = connection.execute("SELECT * FROM tool_observations WHERE call_id=?", (call["id"],)).fetchone()
            self.assertEqual(call["status"], "succeeded")
            self.assertEqual(observation["adopted"], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM agent_loop_events WHERE json_extract(event,'$.value.kind')='observation'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_group_results").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 5)
            self.assertEqual(connection.execute("SELECT count(*) FROM agent_completion_candidates").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments WHERE status<>'settled'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT status FROM runs WHERE id=?", (self.run["id"],)).fetchone()[0], "running")
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (self.run["id"],)).fetchone()[0], 1)
        record = self.tool_gateway.result(self.identity, call["id"])
        data = loads(self.store.read_internal(ArtifactRef(**record.result["data_ref"]), run_id=self.run["id"]))
        self.assertEqual(data["data"]["lines"], ["first", "verified second"])
        self.assertTrue(await self.coordinator.drain_cleanup())
        with self.db.snapshot() as connection:
            segment_id = connection.execute("SELECT id FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                (self.run["id"],)).fetchone()[0]
            candidate_id = connection.execute("SELECT id FROM agent_completion_candidates WHERE run_id=?", (self.run["id"],)).fetchone()[0]
        finalizer = RunFinalizer(self.scheduler, self.runtime.ledger, self.store,
            verify_completion=self.driver.verify_completion_candidate,
            projection_policy=ApprovalRedactionPolicy("runtime_result_v1", 1, known_secrets=("Requirement",)))
        outcome = await finalizer.complete(self.identity, segment_id=segment_id, candidate_id=candidate_id)
        with self.db.snapshot() as connection:
            self.assertEqual(tuple(connection.execute("SELECT status,result_message_id FROM runs WHERE id=?",
                (self.run["id"],)).fetchone()), ("succeeded", outcome["result_message_id"]))
            message = connection.execute("SELECT * FROM messages WHERE id=?", (outcome["result_message_id"],)).fetchone()
            self.assertEqual((message["role"], message["status"], message["usage_class"]), ("assistant", "final", "run_result"))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (self.run["id"],)).fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM messages WHERE run_id=? AND usage_class='run_result'", (self.run["id"],)).fetchone()[0], 1)
            finished = loads(connection.execute("SELECT payload FROM run_events WHERE run_id=? AND type='run.finished'",
                (self.run["id"],)).fetchone()[0])
            self.assertEqual((finished["status"], finished["validation_status"], finished["result_message_id"]),
                ("succeeded", "not_run", outcome["result_message_id"]))
            counts = tuple(connection.execute("SELECT (SELECT count(*) FROM messages),(SELECT count(*) FROM run_events),"
                "(SELECT count(*) FROM model_attempts),(SELECT count(*) FROM tool_calls),(SELECT count(*) FROM artifacts)").fetchone())
        self.assertEqual(self.store.read_projection(message["content_ref"], run_id=self.run["id"]), b"[redacted] explained.")
        with patch.object(finalizer, "_verify", side_effect=AssertionError("receipt must avoid graph access")):
            self.assertEqual(await finalizer.complete(self.identity, segment_id=segment_id, candidate_id=candidate_id), outcome)
        with self.db.snapshot() as connection:
            self.assertEqual(tuple(connection.execute("SELECT (SELECT count(*) FROM messages),(SELECT count(*) FROM run_events),"
                "(SELECT count(*) FROM model_attempts),(SELECT count(*) FROM tool_calls),(SELECT count(*) FROM artifacts)").fetchone()), counts)
        self.assertEqual(len(self.requests), 5)


if __name__ == "__main__":
    unittest.main()
