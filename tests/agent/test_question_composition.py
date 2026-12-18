"""Content comparison through actual question waits and confirmed input changes."""

import asyncio
from dataclasses import replace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from devflow.agent.decisions import record_loop_event
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.runs import RunService
from devflow.tools.validation import canonical_bytes
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class QuestionCompositionTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        configure, prepare = AgentRuntimeService.configure, RunService.prepare

        def configure_questions(runtime, identity, **kwargs):
            kwargs["loop_policy"] = replace(kwargs["loop_policy"], max_repeated_questions=2)
            return configure(runtime, identity, **kwargs)

        def prepare_version(service, *args, **kwargs):
            kwargs["graph_version"] = "b-question-comparison-v1"
            return prepare(service, *args, **kwargs)

        with patch.object(AgentRuntimeService, "configure", configure_questions), patch.object(RunService, "prepare", prepare_version):
            self.setup_agent()
        self.prompt = "Choose the target"
        self.max_length = 40

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def response(self, spec, request):
        role = spec.document()["role"]
        self.assertEqual(role, "planner")
        self.requests.append((role, request))
        payload = {"kind": "ask_question", "prompt": self.prompt, "response_schema": {
            "type": "object", "additionalProperties": False, "required": ["target"], "properties": {
                "target": {"type": "string", "title": "Target", "minLength": 1, "maxLength": self.max_length}}},
            "allow_skip": True}
        return httpx.Response(200, json={"status": "completed", "output": [{"type": "message", "role": "assistant",
            "status": "completed", "content": [{"type": "output_text", "text": canonical_bytes(payload).decode()}]}],
            "usage": {"input_tokens": 13, "output_tokens": 7}})

    async def to_wait(self):
        for _ in range(18):
            if self.position.kind == "human_wait":
                return self.position.waits[0].binding
            await self.next_segment()
        self.fail("Question did not reach its original human interrupt")

    async def answer_apply(self, binding, number):
        question = self.human.get(self.identity, binding)
        self.human.answer(self.identity, binding, {"question_revision": binding.revision,
            "expected_question_version": question["version"], "disposition": "submitted",
            "values": {"target": "Selected target " + str(number)}}, idempotency_key="answer_" + str(number))
        self.position = await self.coordinator.resume(self.position, self.segment(),
            self.human.pending_intent(self.identity, binding))
        for _ in range(6):
            if self.position.next_nodes == ("input_sync",):
                break
            await self.next_segment()
        self.assertEqual(self.position.next_nodes, ("input_sync",))
        batch = self.runtime.inputs.prepare_application(self.identity, self.position)
        self.assertIsNotNone(batch)
        self.position = await self.coordinator.apply_inputs(self.position, self.segment(), batch)

    async def test_repeated_content_across_answered_questions_survives_rebuild_and_blocks_third_request(self):
        await self.exercise_questions(changed=False)

    async def test_changed_content_and_schema_allow_third_request_preparation(self):
        await self.exercise_questions(changed=True)

    async def exercise_questions(self, *, changed):
        await self.open_graph()
        first = await self.to_wait()
        first_question = self.human.get(self.identity, first)
        await self.answer_apply(first, 1)
        if changed:
            self.prompt, self.max_length = "Choose the revised target", 50
        second = await self.to_wait()
        second_question = self.human.get(self.identity, second)
        self.assertNotEqual(first_question["question_key"], second_question["question_key"])
        self.assertEqual(len(self.requests), 2)
        loop, policy = await self.runtime.loop_snapshot(self.identity)
        self.assertEqual(policy.max_repeated_questions, 2)
        self.assertEqual([event.kind for event in loop.events], ["question", "question"])
        self.assertNotEqual(loop.events[0].event_id, loop.events[1].event_id)
        self.assertEqual(loop.events[0].action_digest == loop.events[1].action_digest, not changed)
        self.assertNotEqual(loop.events[0].preconditions_digest, loop.events[1].preconditions_digest)
        self.assertEqual(loop.events[1].event_id.rsplit(":", 1)[1], "question")
        parked = self.position
        self.assertTrue((await self.driver.stop_and_drain(timeout=5)).writers_stopped)
        self.rebuild_runtime()
        self.assertEqual((await self.runtime.loop_snapshot(self.identity))[0], loop)
        inspection = self.driver_factory(self.identity)
        self.assertEqual(await inspection.inspect(), parked)
        self.assertTrue((await inspection.stop_and_drain(timeout=5)).writers_stopped)
        await self.runtime.persist_loop_update(self.identity, loop, record_loop_event(loop, loop.events[-1], policy))
        self.assertEqual((await self.runtime.loop_snapshot(self.identity))[0], loop)
        await self.answer_apply(second, 2)
        target = "request_once" if changed else "control_boundary"
        for _ in range(14):
            values = (await self.driver.graph.aget_state(self.driver.config)).values
            if (changed and any(task.node == target for task in self.position.tasks)
                    or not changed and self.position.next_nodes == ("input_sync",)
                    and values.get("route") == "control" and values.get("control_reason") == "LOOP_LIMIT_REACHED"):
                break
            await self.next_segment()
        else:
            self.fail("Expected question limit or next prepared request boundary")
        self.assertEqual(len(self.requests), 2)
        self.assertEqual((await self.runtime.loop_snapshot(self.identity))[0], loop)
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM model_steps").fetchone()[0], 3 if changed else 2)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_loop_events").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM questions WHERE status='answered' AND settled=1").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM run_input_entries WHERE kind='answer' AND status='applied'").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM input_applications WHERE status='confirmed'").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM graph_segments WHERE status<>'settled'").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
        if not changed:
            values = (await self.driver.graph.aget_state(self.driver.config)).values
            self.assertEqual(values["control_reason"], "LOOP_LIMIT_REACHED")
            self.assertIn("repeated_questions", values["loop_limits"])
        self.assertTrue(await self.coordinator.drain_cleanup())

    async def test_forged_comparison_cannot_commit_counter_or_publish_question(self):
        await self.open_graph()
        for _ in range(12):
            if self.position.next_nodes == ("dispatch_decision",):
                break
            await self.next_segment()
        self.assertEqual(self.position.next_nodes, ("dispatch_decision",))
        with patch.object(self.runtime, "question_comparison_digest", new=AsyncMock(return_value="0" * 64)):
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_LOOP_EVENT_CONFLICT"):
                await self.next_segment()
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_loop_events").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM question_proposals").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM questions").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
        self.assertEqual(len(self.requests), 1)
        self.assertTrue(await self.coordinator.drain_cleanup())


if __name__ == "__main__":
    unittest.main()
