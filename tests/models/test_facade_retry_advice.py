"""Real root reconstruction preserves bounded provider advice and original input."""

from dataclasses import replace
from datetime import datetime, timedelta
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.agent.graph_adapter import GraphConflict
from devflow.infrastructure.models.retry_advice import decode_retry_advice
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.application.common.artifacts import ArtifactRef
from tests.models.test_facade_retry import FacadeRetryContract
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class FacadeRetryAdviceContract:
    streaming = True
    setUp = FacadeRetryContract.setUp
    asyncSetUp = FacadeRetryContract.asyncSetUp
    http_transport = FacadeRetryContract.http_transport
    records = FacadeRetryContract.records
    reconstruct = FacadeRetryContract.reconstruct
    to_request_boundary = FacadeRetryContract.to_request_boundary
    assert_no_second_attempt = FacadeRetryContract.assert_no_second_attempt

    def rebuild_runtime(self):
        super().rebuild_runtime()
        self.gateway.clock = lambda: self.now

    def response(self, spec, request):
        if not self.requests:
            self.requests.append(("planner", request))
            return httpx.Response(429, json={"error": {"message": "Fixture rate limit"}},
                headers={"Retry-After": "12", "Date": "Tue, 01 Jan 2030 00:00:00 GMT"})
        return super().response(spec, request)

    async def original_retry_boundary(self, prepared, attempt):
        before = (self.records(), self.gateway.budget(self.identity.run_id),
            len(self.requests), len(self.credential_reads), len(self.transports))
        with patch.object(self.runtime, "model_retry_ready", side_effect=AssertionError("Inspection cannot check readiness")):
            facts = await self.driver.inspect_stopped_boundary(self.position)
            self.assertEqual(await self.driver.inspect_stopped_boundary(self.position), facts)
            with self.assertRaises(GraphConflict):
                await self.driver.inspect_stopped_boundary(replace(self.position,
                    identity=replace(self.identity, execution_epoch=self.identity.execution_epoch + 1)))
        self.assertEqual((self.records(), self.gateway.budget(self.identity.run_id),
            len(self.requests), len(self.credential_reads), len(self.transports)), before)
        self.assertEqual(facts.position, self.position)
        self.assertEqual(facts.control_status, "not_control")
        self.assertIsNone(facts.control_reason)
        self.assertIsNone(facts.completion_candidate_ref)
        retry = facts.model_retry
        self.assertIsNotNone(retry)
        self.assertEqual(retry.task, self.position.tasks[-1])
        self.assertEqual(retry.task.node, "retry_gate")
        self.assertTrue(retry.task.checkpoint_namespace)
        self.assertEqual(retry.step, prepared)
        self.assertEqual((retry.outcome.model_step_id, retry.outcome.attempt_id, retry.outcome.kind,
            retry.outcome.retry_ref, retry.outcome.error_code),
            (prepared.model_step_id, attempt["id"], "retry_wait", attempt["retry_ref"], "MODEL_RATE_LIMITED"))
        return facts

    async def test_original_advice_survives_rebuild_and_exact_due_retry(self):
        request, prepared = await self.prepare_first_request()
        original_init = OpenAISDKTransport.__init__

        def fixed_clock(transport, **kwargs):
            original_init(transport, **kwargs, clock=lambda: self.now)

        received = self.now
        with patch.object(OpenAISDKTransport, "__init__", fixed_clock):
            await self.next_segment()
        original_step, attempts = self.records()
        self.assertEqual(len(attempts), 1)
        first = attempts[0]
        due = datetime.fromisoformat(first["retry_at"].replace("Z", "+00:00"))
        self.assertEqual(due, received + timedelta(seconds=12))
        self.assertEqual((original_step["status"], first["status"]), ("retry_wait", "failed"))
        self.assertIsNotNone(first["local_retirement_ref"])
        result, original_request = loads(first["result"]), loads(first["request"])
        content = self.store.read_internal(ArtifactRef(**result["response_ref"]), run_id=self.identity.run_id)
        advice = decode_retry_advice(content, request=original_request, result=result)
        self.assertEqual((advice.received_at, advice.delay_seconds), (received, 12))
        self.assertEqual(first["charged_tokens"], first["reserved_tokens"])
        with self.db.snapshot() as connection:
            active_seconds = connection.execute("SELECT active_seconds FROM budget_accounts").fetchone()[0]
            self.assertGreaterEqual(active_seconds, 12)
            usage = [tuple(row) for row in connection.execute("SELECT * FROM model_usage_evidence")]
        original_boundary = await self.original_retry_boundary(prepared, first)
        await self.reconstruct(request, prepared)
        self.assertEqual(await self.original_retry_boundary(prepared, first), original_boundary)
        self.now = due - timedelta(microseconds=1)
        with patch.object(self.gateway, "_jitter", side_effect=AssertionError("must reuse original retry time")):
            await self.next_segment()
            self.assert_no_second_attempt(original_step, first)
        waiting = await self.original_retry_boundary(prepared, first)
        self.assertNotEqual(waiting.model_retry.task.checkpoint_id, original_boundary.model_retry.task.checkpoint_id)
        self.assertEqual(waiting.model_retry.outcome, original_boundary.model_retry.outcome)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT active_seconds FROM budget_accounts").fetchone()[0], active_seconds)
            self.assertEqual([tuple(row) for row in connection.execute("SELECT * FROM model_usage_evidence")], usage)
        self.now = due
        self.assertEqual(await self.original_retry_boundary(prepared, first), waiting)
        await self.to_request_boundary()
        self.assert_no_second_attempt(original_step, first)
        ready = await self.driver.inspect_stopped_boundary(self.position)
        self.assertIsNone(ready.model_retry)
        with self.assertRaises(GraphConflict):
            await self.driver.inspect_stopped_boundary(waiting.position)
        await self.next_segment()
        current, attempts = self.records()
        self.assertEqual(attempts[0], first)
        self.assertEqual(len(attempts), 2)
        second = attempts[1]
        self.assertEqual((current["accepted_attempt_id"], second["status"], second["attempt_no"]),
                         (second["id"], "completed", 2))
        self.assertIsNotNone(second["local_retirement_ref"])
        self.assertIsNone(second["retry_at"])
        self.assertEqual(loads(second["request"])["step"],
            {**original_request["step"], "expected_step_version": original_step["version"]})
        self.assertEqual(self.requests[0][1].content, self.requests[1][1].content)
        self.assertEqual(self.store.read_internal(ArtifactRef(**result["response_ref"]), run_id=self.identity.run_id), content)
        self.assertEqual(current["input_hash"], original_step["input_hash"])
        self.assertEqual(self.gateway.budget(self.identity.run_id)["consumed"]["tokens"], first["charged_tokens"] + second["charged_tokens"])
        self.assertEqual([transport.close_count for transport in self.transports], [1, 1])
        with self.db.snapshot() as connection:
            accepted_budget = tuple(connection.execute("SELECT * FROM budget_accounts WHERE run_id=?",
                (self.identity.run_id,)).fetchone())
            accepted_usage = [tuple(row) for row in connection.execute(
                "SELECT u.* FROM model_usage_evidence u JOIN model_attempts a ON a.id=u.attempt_id "
                "WHERE a.run_id=? ORDER BY u.rowid", (self.identity.run_id,))]
        await self.reconstruct(request, prepared)
        accepted = await self.gateway.request_once(self.identity, prepared)
        self.assertEqual((accepted.kind, accepted.attempt_id), ("accepted", second["id"]))
        self.assertEqual(self.records(), (current, attempts))
        self.assertEqual((len(self.requests), len(self.credential_reads)), (2, 2))
        with self.db.snapshot() as connection:
            self.assertEqual(tuple(connection.execute("SELECT * FROM budget_accounts WHERE run_id=?",
                (self.identity.run_id,)).fetchone()), accepted_budget)
            self.assertEqual([tuple(row) for row in connection.execute(
                "SELECT u.* FROM model_usage_evidence u JOIN model_attempts a ON a.id=u.attempt_id "
                "WHERE a.run_id=? ORDER BY u.rowid", (self.identity.run_id,))], accepted_usage)


class OpenAIFacadeRetryAdviceTests(FacadeRetryAdviceContract, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekFacadeRetryAdviceTests(FacadeRetryAdviceContract, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    thinking = True


if __name__ == "__main__":
    unittest.main()
