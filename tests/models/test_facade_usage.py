"""Both streaming SDKs share actual facade accounting and partial-output rules."""

import asyncio
from dataclasses import asdict
import unittest

import httpx

from contracts.validation import loads
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.common.errors import IdempotencyConflict
from devflow.tools.validation import canonical_bytes
from tests.models.streaming_fixtures import WireStream, event
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class FacadeUsageContract(AgentRuntimeFixture):
    streaming = True

    def setUp(self):
        self.setup_agent()
        self.partial = False
        self.wires = []

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def response(self, spec, request):
        self.assertEqual(spec.document()["role"], "planner")
        self.requests.append(("planner", request))
        text = '{"kind":"plan_proposal","steps":[' if self.partial else canonical_bytes({
            "kind": "plan_proposal", "steps": [{"step_id": "explain", "ordinal": 1,
                "objective": "Explain requirement", "goal_ids": ["explain"], "depends_on": [],
                "required": True, "acceptance": [asdict(self.criterion)], "constraints": [], "capabilities": []}]}).decode()
        identity = {"id": "fixture_usage", "model": "offline"}
        if self.provider_id == "openai":
            status = "incomplete" if self.partial else "completed"
            final = {**identity, "status": status, "output": [{"type": "message", "role": "assistant",
                "status": status, "content": [{"type": "output_text", "text": text}]}]}
            if self.partial:
                final.update(incomplete_details={"reason": "max_output_tokens"},
                    usage={"input_tokens": 13, "output_tokens": 7})
            name = "response." + status
            frames = [event({"type": "response.created", "sequence_number": 0,
                "response": {**identity, "status": "in_progress", "output": []}}, "response.created"),
                event({"type": name, "sequence_number": 1, "response": final}, name)]
        else:
            base = {**identity, "object": "chat.completion.chunk"}
            frames = [event({**base, "choices": [{"index": 0, "delta": {"role": "assistant",
                "content": text, "reasoning_content": "fixture private reasoning"}, "finish_reason": None}]}),
                event({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "length" if self.partial else "stop"}]})]
            if self.partial:
                frames.append(event({**base, "choices": [], "usage": {"prompt_tokens": 13, "completion_tokens": 7}}))
            frames.append(event("[DONE]"))
        wire = WireStream(frames)
        self.wires.append(wire)
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=wire)

    def attempt(self, step):
        with self.db.snapshot() as db:
            model = dict(db.execute("SELECT * FROM model_steps WHERE id=?", (step.model_step_id,)).fetchone())
            attempt = dict(db.execute("SELECT * FROM model_attempts WHERE model_step_id=?", (step.model_step_id,)).fetchone())
        return model, attempt

    async def test_complete_without_usage_reuses_adoption_and_corrects_bill_by_idempotent_delta(self):
        _, step = await self.prepare_first_request()
        await self.next_segment()
        model, attempt = self.attempt(step)
        result = loads(attempt["result"])
        self.assertEqual((model["status"], attempt["status"], result["response_complete"]), ("completed", "completed", True))
        self.assertEqual(model["accepted_attempt_id"], attempt["id"])
        self.assertEqual(result["usage"]["measurement_quality"], "unknown")
        self.assertIsNone(result["usage"]["input_tokens"])
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual(attempt["charged_tokens"], attempt["reserved_tokens"])
        self.assertGreater(attempt["charged_tokens"], 20)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], attempt["reserved_tokens"])
        original_input = self.store.read_internal(ArtifactRef(**loads(model["request"])["input_ref"]), run_id=self.run["id"])
        self.rebuild_runtime()
        adopted = await self.gateway.request_once(self.identity, step)
        self.assertEqual((adopted.kind, adopted.attempt_id), ("accepted", attempt["id"]))
        usage = {"input_tokens": 13, "output_tokens": 7, "cached_input_tokens": 8, "measurement_quality": "measured"}
        self.gateway.record_usage(attempt["id"], "fixture_billing_2", revision=2, usage=usage)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 20)
        revised = self.attempt(step)
        self.rebuild_runtime()
        self.gateway.record_usage(attempt["id"], "fixture_billing_2", revision=2, usage=usage)
        self.assertEqual(self.attempt(step), revised)
        with self.assertRaises(IdempotencyConflict):
            self.gateway.record_usage(attempt["id"], "fixture_billing_2", revision=2, usage={**usage, "output_tokens": 8})
        self.assertEqual(self.attempt(step), revised)
        self.assertEqual(revised[1]["result"], attempt["result"])
        self.assertEqual(revised[1]["local_retirement_ref"], attempt["local_retirement_ref"])
        self.assertEqual(self.store.read_internal(ArtifactRef(**loads(model["request"])["input_ref"]), run_id=self.run["id"]), original_input)
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM model_usage_evidence").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT reserved_tokens FROM budget_accounts").fetchone()[0], 0)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(self.credential_reads), 1)
        self.assertTrue(self.wires[0].closed)

    async def test_partial_with_measured_usage_has_no_candidate_and_no_second_request_in_segment(self):
        self.partial = True
        _, step = await self.prepare_first_request()
        await self.next_segment()
        model, attempt = self.attempt(step)
        result = loads(attempt["result"])
        self.assertEqual(attempt["status"], "failed")
        self.assertIsNone(model["accepted_attempt_id"])
        self.assertFalse(result["response_complete"])
        self.assertIsNone(result["continuation_ref"])
        self.assertEqual(result["finish_reason"], "length")
        self.assertEqual(result["usage"]["measurement_quality"], "measured")
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual((attempt["charged_tokens"], self.gateway.budget(self.run["id"])["consumed"]["tokens"]), (20, 20))
        evidence = loads(self.store.read_internal(ArtifactRef(**result["response_ref"]), run_id=self.run["id"]))
        self.assertNotIn("message", evidence)
        self.assertTrue(self.wires[0].closed)
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))
        self.assertTrue(any(task.node == "retry_gate" for task in self.position.tasks))
        with self.db.snapshot() as db:
            for table in ("role_candidates", "agent_plans", "tool_calls", "agent_completion_candidates"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
            self.assertEqual(db.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT reserved_tokens FROM budget_accounts").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
        self.assertTrue(await self.coordinator.drain_cleanup())


class OpenAIFacadeUsageTests(FacadeUsageContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekFacadeUsageTests(FacadeUsageContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    thinking = True


if __name__ == "__main__":
    unittest.main()
