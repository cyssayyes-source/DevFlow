"""Both real SDK adapters consume the retained automatic Run budget supervisor."""

import asyncio
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.failure import RunFailureService
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.supervision import RunSupervisor
from tests.integration.test_graph_retirement import checkpoint_counts
from tests.models.test_facade_active_failure import FacadeActiveFailureContract
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class FacadeSupervisionContract:
    streaming = True
    setUp = FacadeActiveFailureContract.setUp
    asyncSetUp = FacadeActiveFailureContract.asyncSetUp
    http_transport = FacadeActiveFailureContract.http_transport
    response = FacadeActiveFailureContract.response
    start_stream = FacadeActiveFailureContract.start_stream
    open_graph = FacadeActiveFailureContract.open_graph
    facts = FacadeActiveFailureContract.facts
    persisted = FacadeActiveFailureContract.persisted

    async def wait_for_total(self, supervisor, total):
        async with asyncio.timeout(10):
            while self.facts()["total_ns"] != total:
                if supervisor._task.done():
                    await supervisor.wait()
                    self.fail("Supervisor stopped before the expected periodic measurement")
                await asyncio.sleep(0.01)

    def failure_intent(self):
        with self.db.snapshot() as connection:
            return loads(connection.execute(
                "SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                ("failure:" + self.identity.run_id, self.identity.run_id)).fetchone()[0])

    async def test_background_exhaustion_and_periodic_cleanup_accounting_survive_wait_cancellation(self):
        step, operation = await self.start_stream()
        original = self.persisted()["model_attempts"][0]
        initial = self.facts()
        limit, epoch = initial["limit_ns"], initial["interval"]["origin_ns"]
        failure = RunFailureService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway,
            projection_policy=ApprovalRedactionPolicy("b_supervision_v1", 1))
        supervisor = RunSupervisor(self.activity, failure, self.identity,
            flush_interval=0.02, drain_timeout=0.03)
        supervisor.start()

        async def cleanup():
            self.gateway.signal_stop(self.identity)
            self.coordinator.signal_stop(self.identity)
            self.wire.close_release.set()
            self.wire.release.set()
            self.assertTrue(await supervisor.stop_and_drain())

        self.addAsyncCleanup(cleanup)
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_SUPERVISOR_CONFLICT"):
            RunSupervisor(self.activity, failure, self.identity).start()

        self.elapsed_ns = epoch + limit - 1
        await self.wait_for_total(supervisor, limit - 1)
        self.assertFalse(operation.done())
        self.assertFalse(self.wire.closing.is_set())
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(supervisor.wait(), 0.03)
        self.assertFalse(supervisor._task.done())
        self.assertNotIn(self.identity, self.gateway._stopped)

        self.elapsed_ns = epoch + limit
        await asyncio.wait_for(self.wire.closing.wait(), 10)
        intent = self.failure_intent()
        self.assertEqual(intent["origin"]["total_ns"], limit)
        self.assertEqual(intent["origin"]["interval_id"], initial["interval"]["id"])
        self.elapsed_ns += 5_000_000_000
        await self.wait_for_total(supervisor, limit + 5_000_000_000)
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(supervisor.wait(), 0.03)
        self.assertFalse(supervisor._task.done())
        self.assertFalse(self.wire.closed)
        retained = self.persisted()
        self.assertEqual(len(retained["workspace_claims"]), 1)
        self.assertIsNone(retained["model_attempts"][0]["local_retirement_ref"])
        self.assertFalse(any(row["type"] == "run.finished" for row in retained["run_events"]))
        self.assertEqual(self.failure_intent(), intent)

        self.wire.close_release.set()
        await asyncio.wait_for(supervisor.wait(), 15)
        await operation
        self.assertNotIn(self.identity, self.activity._watchers)
        final = self.persisted()
        self.assertEqual(self.facts()["total_ns"], limit + 5_000_000_000)
        self.assertEqual(self.facts()["interval"]["close_reason"], "terminal")
        self.assertEqual(len(final["active_time_intervals"]), 1)
        self.assertEqual((len(final["model_attempts"]), len(final["model_usage_evidence"]),
                          len(final["model_retirements"])), (1, 1, 1))
        attempt = final["model_attempts"][0]
        self.assertEqual((attempt["id"], attempt["request"], attempt["model_step_id"]),
                         (original["id"], original["request"], step.model_step_id))
        self.assertEqual(attempt["charged_tokens"], original["reserved_tokens"])
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertIsNone(attempt["retry_at"])
        self.assertIsNone(attempt["retry_ref"])
        outcome = loads(attempt["result"])
        self.assertEqual(outcome["error_code"], "MODEL_CANCELLED")
        self.assertFalse(outcome["response_complete"])
        self.assertIsNone(outcome["continuation_ref"])
        self.assertEqual((final["role_candidates"], final["workspace_claims"]), ([], []))
        account = final["budget_accounts"][0]
        self.assertEqual((account["consumed_tokens"], account["reserved_tokens"], account["reserved_seconds"],
                          account["active_seconds"]),
                         (original["reserved_tokens"], 0, 0, (limit + 5_000_000_000) / 1_000_000_000))
        finished = [loads(row["payload"]) for row in final["run_events"] if row["type"] == "run.finished"]
        self.assertEqual(len(finished), 1)
        self.assertEqual((finished[0]["status"], finished[0]["validation_status"]), ("failed", "not_run"))
        formal = [row for row in final["messages"] if row["usage_class"] == "run_result" and row["status"] == "final"]
        self.assertEqual([row["id"] for row in formal], [finished[0]["result_message_id"]])
        with self.db.snapshot() as connection:
            run = connection.execute("SELECT * FROM runs WHERE id=?", (self.identity.run_id,)).fetchone()
            self.assertEqual((run["stop_reason"], run["cancel_requested_at"]), ("RUN_ACTIVE_TIME_EXCEEDED", None))
            self.assertIsNone(connection.execute("SELECT accepted_attempt_id FROM model_steps WHERE id=?",
                                                 (step.model_step_id,)).fetchone()[0])
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))
        self.assertEqual([transport.close_count for transport in self.transports], [1])
        self.assertEqual(self.failure_intent(), intent)
        position, counts = await self.driver.inspect(), await checkpoint_counts(self.saver)
        with patch.object(self.timer, "_clock", side_effect=AssertionError("Completed supervisor must not measure")), \
                patch.object(self.scheduler, "clock", side_effect=AssertionError("Completed supervisor must not redate")):
            await supervisor.wait()
            self.assertTrue(await supervisor.stop_and_drain())
        self.assertEqual(self.persisted(), final)
        self.assertEqual(await self.driver.inspect(), position)
        self.assertEqual(await checkpoint_counts(self.saver), counts)


class OpenAIFacadeSupervisionTests(FacadeSupervisionContract, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekFacadeSupervisionTests(FacadeSupervisionContract, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    thinking = True


if __name__ == "__main__":
    unittest.main()
