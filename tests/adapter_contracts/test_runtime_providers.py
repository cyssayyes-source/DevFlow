"""Identical Gateway assertions for both actual SDK adapters with offline HTTP."""

import asyncio
import unittest

import httpx

from contracts.validation import loads
from tests.models.test_owned_graph_stop import CountedTransport
from tests.models.test_response_json import ambiguous_response
from tests.models.streaming_fixtures import WireStream
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class RuntimeProviderJSONContract(AgentRuntimeFixture):
    def setUp(self):
        self.setup_agent()
        self.damage = "completion"
        self.wires = []

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def http_transport(self, spec):
        transport = CountedTransport(lambda request: self.response(spec, request))
        self.transports.append(transport)
        return transport

    def response(self, spec, request):
        response = super().response(spec, request)
        document = loads(response.content)
        if self.provider_id == "deepseek" and self.damage == "completion":
            body = response.content.replace(b'"finish_reason":"stop"',
                b'"finish_reason":"length","finish_reason":"stop"', 1)
            self.assertNotEqual(body, response.content)
        else:
            body = ambiguous_response(document, self.provider_id, self.damage)
        wire = WireStream([body[:10], body[10:]])
        self.wires.append(wire)
        return httpx.Response(200, headers={"Content-Type": "application/json"}, stream=wire)

    async def assert_ambiguous_attempt_rejected(self):
        _, prepared = await self.prepare_first_request()
        origin, segment = self.position, self.segment()
        self.position = await self.coordinator.advance(origin, segment)
        with self.db.snapshot() as db:
            attempt = dict(db.execute("SELECT * FROM model_attempts").fetchone())
            step = dict(db.execute("SELECT * FROM model_steps").fetchone())
            self.assertEqual(db.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 1)
            for table in ("role_candidates", "agent_plans", "tool_calls", "agent_completion_candidates"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
            self.assertEqual(db.execute("SELECT count(*) FROM model_usage_evidence").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT reserved_tokens FROM budget_accounts").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)
        result = loads(attempt["result"])
        self.assertEqual((attempt["status"], attempt["error_code"]), ("failed", "MODEL_RESPONSE_INVALID"))
        self.assertEqual(step["status"], "failed")
        self.assertIsNone(step["accepted_attempt_id"])
        self.assertFalse(result["response_complete"])
        self.assertIsNone(result["response_ref"])
        self.assertIsNone(result["continuation_ref"])
        self.assertEqual(result["usage"]["measurement_quality"], "unknown")
        self.assertEqual(attempt["charged_tokens"], attempt["reserved_tokens"])
        self.assertGreater(attempt["charged_tokens"], 20)
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertIsNone(attempt["retry_ref"])
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], attempt["charged_tokens"])
        self.assertEqual(await self.coordinator.advance(origin, segment), self.position)
        self.rebuild_runtime()
        replay = await self.gateway.request_once(self.identity, prepared)
        self.assertEqual((replay.kind, replay.attempt_id), ("fault", None))
        with self.db.snapshot() as db:
            self.assertEqual(dict(db.execute("SELECT * FROM model_attempts").fetchone()), attempt)
            self.assertEqual(dict(db.execute("SELECT * FROM model_steps").fetchone()), step)
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))
        self.assertEqual([transport.close_count for transport in self.transports], [1])
        self.assertTrue(self.wires[0].closed)

    async def test_ambiguous_completion_cannot_create_a_plan(self):
        await self.assert_ambiguous_attempt_rejected()

    async def test_ambiguous_usage_cannot_lower_the_original_reserved_charge(self):
        self.damage = "usage"
        await self.assert_ambiguous_attempt_rejected()


class OpenAIRuntimeProviderJSONTests(RuntimeProviderJSONContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekRuntimeProviderJSONTests(RuntimeProviderJSONContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    thinking = True


if __name__ == "__main__":
    unittest.main()
