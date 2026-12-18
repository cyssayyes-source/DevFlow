"""Persisted retry admission through both SDKs and the actual nested root graph."""

import asyncio
from datetime import datetime, timedelta
import unittest

import httpx

from contracts.validation import loads
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from tests.models.test_owned_graph_stop import CountedTransport
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class FacadeRetryContract(AgentRuntimeFixture):
    streaming = True

    def setUp(self):
        self.setup_agent()
        self.always_limited = False

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def rebuild_runtime(self):
        super().rebuild_runtime()
        self.gateway.clock = lambda: self.now

    def http_transport(self, spec):
        transport = CountedTransport(lambda request: self.response(spec, request))
        self.transports.append(transport)
        return transport

    def response(self, spec, request):
        self.assertEqual(spec.document()["role"], "planner")
        if not self.requests or self.always_limited:
            self.requests.append(("planner", request))
            return httpx.Response(429, json={"error": {
                "message": "Fixture rate limit", "type": "rate_limit_error", "code": "rate_limit"}})
        return super().response(spec, request)

    def records(self):
        with self.db.snapshot() as db:
            step = dict(db.execute("SELECT * FROM model_steps").fetchone())
            attempts = [dict(row) for row in db.execute("SELECT * FROM model_attempts ORDER BY attempt_no")]
        return step, attempts

    async def rate_limited(self):
        request, prepared = await self.prepare_first_request()
        await self.next_segment()
        step, attempts = self.records()
        self.assertEqual(len(attempts), 1)
        first = attempts[0]
        self.assertEqual((step["status"], first["status"], first["error_code"]),
            ("retry_wait", "failed", "MODEL_RATE_LIMITED"))
        self.assertIsNotNone(first["local_retirement_ref"])
        self.assertIsNotNone(first["retry_ref"])
        self.assertEqual(first["charged_tokens"], first["reserved_tokens"])
        self.assertIsNone(step["accepted_attempt_id"])
        self.assertTrue(any(task.node == "retry_gate" for task in self.position.tasks))
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))
        self.assertEqual([transport.close_count for transport in self.transports], [1])
        return request, prepared, step, first

    async def reconstruct(self, request, prepared):
        parked = self.position
        self.assertTrue(await self.gateway.drain(timeout=5))
        self.assertTrue(await self.coordinator.drain_cleanup())
        self.assertTrue((await self.driver.stop_and_drain(timeout=5)).writers_stopped)
        self.rebuild_runtime()
        self.assertEqual(await self.runtime.prepare_model_step(self.identity, request), prepared)
        self.coordinator = GraphCoordinator(self.scheduler, self.driver_factory,
            human=self.human, inputs=self.runtime.inputs)
        inspection = self.driver_factory(self.identity)
        self.assertEqual(await inspection.inspect(), parked)
        self.assertTrue((await inspection.stop_and_drain(timeout=5)).writers_stopped)

    async def to_request_boundary(self):
        for _ in range(4):
            if self.position.tasks[-1].node == "request_once":
                return
            await self.next_segment()
        self.fail("Due retry did not reach its original request_once checkpoint")

    def assert_no_second_attempt(self, original_step, first):
        self.assertEqual(self.records(), (original_step, [first]))
        self.assertEqual((len(self.requests), len(self.credential_reads), len(self.transports)), (1, 1, 1))
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], first["charged_tokens"])
        with self.db.snapshot() as db:
            for table in ("role_candidates", "agent_plans", "tool_calls"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
            self.assertEqual(db.execute("SELECT reserved_tokens FROM budget_accounts").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)

    async def test_retry_rebuild_keeps_input_and_charges_both_original_attempts(self):
        request, prepared, original_step, first = await self.rate_limited()
        input_ref = ArtifactRef(**loads(original_step["request"])["input_ref"])
        original_input = self.store.read_internal(input_ref, run_id=self.run["id"])
        due = datetime.fromisoformat(first["retry_at"].replace("Z", "+00:00"))
        self.now = due - timedelta(microseconds=1)
        for _ in range(2):
            await self.next_segment()
            self.assert_no_second_attempt(original_step, first)
        await self.reconstruct(request, prepared)
        await self.next_segment()
        self.assert_no_second_attempt(original_step, first)
        self.now = due
        await self.to_request_boundary()
        self.assert_no_second_attempt(original_step, first)
        await self.next_segment()
        current, attempts = self.records()
        self.assertEqual(len(attempts), 2)
        second = attempts[1]
        self.assertEqual(attempts[0], first)
        self.assertEqual((current["status"], current["accepted_attempt_id"], second["status"]),
            ("completed", second["id"], "completed"))
        self.assertEqual(second["attempt_no"], 2)
        self.assertIsNotNone(second["local_retirement_ref"])
        self.assertIsNone(second["retry_ref"])
        first_request, second_request = loads(first["request"]), loads(second["request"])
        self.assertEqual(second_request["step"], {**first_request["step"],
            "expected_step_version": original_step["version"]})
        for key in ("attempt_id", "request_id", "budget_reservation_id"):
            self.assertNotEqual(first_request[key], second_request[key])
        self.assertEqual(current["request"], original_step["request"])
        self.assertEqual(current["input_hash"], original_step["input_hash"])
        self.assertEqual(self.store.read_internal(input_ref, run_id=self.run["id"]), original_input)
        self.assertEqual(self.requests[0][1].content, self.requests[1][1].content)
        self.assertEqual(second["charged_tokens"], 20)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], first["charged_tokens"] + 20)
        self.assertEqual([transport.close_count for transport in self.transports], [1, 1])
        await self.reconstruct(request, prepared)
        adopted = await self.gateway.request_once(self.identity, prepared)
        self.assertEqual((adopted.kind, adopted.attempt_id), ("accepted", second["id"]))
        self.assertEqual(self.records(), (current, attempts))
        for _ in range(4):
            if self.position.next_nodes == ("dispatch_decision",):
                break
            await self.next_segment()
        self.assertEqual(self.position.next_nodes, ("dispatch_decision",))
        self.assertEqual((len(self.requests), len(self.credential_reads)), (2, 2))
        with self.db.snapshot() as db:
            candidates = db.execute("SELECT model_step_id,attempt_id,kind FROM role_candidates").fetchall()
            self.assertEqual([tuple(row) for row in candidates],
                [(prepared.model_step_id, second["id"], "plan_proposal")])
            self.assertEqual(db.execute("SELECT count(*) FROM model_usage_evidence").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT reserved_tokens FROM budget_accounts").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM graph_segments WHERE status<>'settled'").fetchone()[0], 0)

    async def test_instruction_withdrawn_during_backoff_blocks_retry_after_rebuild(self):
        request, prepared, original_step, first = await self.rate_limited()
        with self.db.transaction() as tx:
            reference = tx.execute("SELECT instruction_ref FROM agent_role_configurations WHERE role='planner'").fetchone()[0]
            self.sources.invalidate(tx, run_id=self.run["id"], source_id=reference,
                expected_validity_version=1, status="stale", reason="Instruction withdrawn during retry wait",
                actor="runtime", server_now=self.now)
            tx.commit()
        await self.reconstruct(request, prepared)
        self.now = datetime.fromisoformat(first["retry_at"].replace("Z", "+00:00"))
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
            await self.next_segment()
        self.assert_no_second_attempt(original_step, first)

    async def test_guidance_between_retry_gate_and_request_requires_fresh_admission(self):
        request, prepared, original_step, first = await self.rate_limited()
        self.now = datetime.fromisoformat(first["retry_at"].replace("Z", "+00:00"))
        await self.to_request_boundary()
        receipt = self.runtime.inputs.guidance(self.run["id"],
            {"kind": "guidance", "text": "Revise the original requirement before retry"},
            idempotency_key="retry-guidance")
        self.assertEqual(receipt["input"]["status"], "received")
        await self.reconstruct(request, prepared)
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_CONTEXT_SUPERSEDED"):
            await self.next_segment()
        self.assert_no_second_attempt(original_step, first)
        with self.db.snapshot() as db:
            self.assertEqual(tuple(db.execute("SELECT received_input_seq,applied_input_seq FROM runs").fetchone()), (1, 0))

    async def test_repeated_rate_limit_cannot_reset_attempt_limit_on_rebuild(self):
        self.always_limited = True
        request, prepared, _, first = await self.rate_limited()
        self.now = datetime.fromisoformat(first["retry_at"].replace("Z", "+00:00"))
        await self.to_request_boundary()
        await self.next_segment()
        current, attempts = self.records()
        self.assertEqual(len(attempts), 2)
        self.assertEqual(current["status"], "retry_wait")
        self.assertEqual(attempts[0], first)
        self.assertTrue(all(item["local_retirement_ref"] is not None for item in attempts))
        await self.reconstruct(request, prepared)
        self.now = datetime.fromisoformat(attempts[1]["retry_at"].replace("Z", "+00:00"))
        await self.to_request_boundary()
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_BUDGET_EXHAUSTED"):
            await self.next_segment()
        self.assertEqual(self.records(), (current, attempts))
        self.assertEqual((len(self.requests), len(self.credential_reads)), (2, 2))
        self.assertEqual([transport.close_count for transport in self.transports], [1, 1])
        budget = self.gateway.budget(self.run["id"])
        self.assertEqual(budget["consumed"]["tokens"], sum(item["reserved_tokens"] for item in attempts))
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT reserved_tokens FROM budget_accounts").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM model_usage_evidence").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)


class OpenAIFacadeRetryTests(FacadeRetryContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekFacadeRetryTests(FacadeRetryContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    thinking = True


if __name__ == "__main__":
    unittest.main()
