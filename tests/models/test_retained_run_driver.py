"""Both SDKs consume the retained Run owner through offline HTTP barriers.

These are original-owner pause and cancellation consumers, not public execution,
provider service validation, or a repeated four-role success matrix.
"""

import asyncio
import os
import unittest

from contracts.validation import loads
from devflow.application.runs.control import PauseCommand
from tests.integration import test_run_driver as driver_fixture
from tests.models.test_owned_graph_stop import CountedTransport
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class ClosingTransport(CountedTransport):
    def __init__(self, handler, *, delayed):
        super().__init__(handler)
        self.closing = asyncio.Event()
        self.release_close = asyncio.Event()
        if not delayed:
            self.release_close.set()

    async def aclose(self):
        self.closing.set()
        await self.release_close.wait()
        await super().aclose()


class RetainedDriverContract(AgentRuntimeFixture):
    setUp = driver_fixture.RunDriverTests.setUp
    run_service = driver_fixture.RunDriverTests.run_service
    rows = driver_fixture.RunDriverTests.rows
    facts = driver_fixture.RunDriverTests.facts
    driver_factory = driver_fixture.RunDriverTests.driver_factory
    drain_pump = driver_fixture.RunDriverTests.drain_pump
    checkpoints = driver_fixture.RunDriverTests.checkpoints

    async def asyncSetUp(self):
        await driver_fixture.RunDriverTests.asyncSetUp(self)
        # Clock/budget behavior has separate consumers; this suite checks ownership.
        self.active_ns = 0
        self.delayed_close = False
        self.sent = []
        self.releases = []
        self.cancelled_requests = []
        self.addCleanup(self.release_original_io)

    def release_original_io(self):
        for release in self.releases:
            release.set()
        for transport in self.transports:
            transport.release_close.set()

    def http_transport(self, spec):
        async def handle(request):
            role = spec.document()["role"]
            release = asyncio.Event()
            self.releases.append(release)
            self.sent.append((role, request))
            try:
                await release.wait()
            except asyncio.CancelledError:
                self.cancelled_requests.append(role)
                raise
            return AgentRuntimeFixture.response(self, spec, request)

        transport = ClosingTransport(handle, delayed=self.delayed_close)
        self.transports.append(transport)
        return transport

    async def until(self, predicate):
        async with asyncio.timeout(180):
            while not predicate():
                if self.pump._task.done():
                    self.fail(f"Original owner ended before the boundary: {self.pump._task.result()}")
                await asyncio.sleep(0.01)

    def assert_request_profile(self, request):
        body = loads(request.content)
        self.assertIs(body["stream"], False)
        self.assertEqual(body["model"], "offline")
        if self.provider_id == "openai":
            self.assertTrue(request.url.path.endswith("/responses"))
            self.assertEqual(body["max_output_tokens"], 1000)
            self.assertEqual(body["input"][0]["role"], "system")
        else:
            self.assertTrue(request.url.path.endswith("/chat/completions"))
            self.assertEqual(body["max_tokens"], 1000)
            self.assertEqual(body["messages"][0]["role"], "system")
            self.assertEqual(body["thinking"], {"type": "disabled"})

    def cancel(self, key):
        version = self.service.get(self.run["id"])["version"]
        accepted = self.pump.cancellation.request_cancel(self.identity,
            expected_run_version=version, idempotency_key=key)
        self.assertEqual(accepted["status"], "cancelling")
        self.pump.notify()
        return version, accepted

    async def assert_cancelled_once(self, *, attempts):
        outcome = await asyncio.wait_for(self.pump.wait(), 60)
        self.assertEqual(outcome.status, "cancelled", repr(outcome))
        rows = self.rows("model_attempts")
        self.assertEqual(len(rows), attempts)
        self.assertTrue(all(row["local_retirement_ref"] is not None for row in rows))
        cancelled = rows[-1]
        self.assertGreater(cancelled["reserved_tokens"], 0)
        self.assertEqual(cancelled["charged_tokens"], cancelled["reserved_tokens"])
        self.assertIsNone(cancelled["retry_ref"])
        self.assertFalse(loads(cancelled["result"])["response_complete"])
        self.assertIsNone(loads(cancelled["result"])["continuation_ref"])
        account = self.rows("budget_accounts")[0]
        self.assertEqual((account["reserved_tokens"], account["reserved_seconds"]), (0, 0))
        self.assertEqual(account["consumed_tokens"], sum(row["charged_tokens"] for row in rows))
        self.assertEqual([transport.close_count for transport in self.transports], [1] * attempts)
        self.assertEqual(len(self.credential_reads), attempts)
        self.assertEqual(self.rows("workspace_claims"), [])
        self.assertEqual(self.rows("tool_calls"), [])
        messages = [row for row in self.rows("messages") if row["usage_class"] == "run_result"]
        self.assertEqual(len(messages), 1)
        run = self.service.get(self.run["id"])
        self.assertEqual((run["status"], run["result_message_id"]), ("cancelled", messages[0]["id"]))
        finished = [row for row in self.rows("run_events") if row["type"] == "run.finished"]
        self.assertEqual(len(finished), 1)
        self.assertEqual(loads(finished[0]["payload"])["validation_status"], "not_run")
        await asyncio.wait_for(self.pump.supervisor.wait(), 10)
        before = self.facts()
        self.assertEqual(await self.pump.wait(), outcome)
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.service.get(self.legacy_run["id"])["status"], "running")

    async def test_pause_preserves_original_accepted_request_until_continue(self):
        self.pump.start()
        await self.until(lambda: len(self.sent) == 1)
        self.assert_request_profile(self.sent[0][1])
        original_loop, original_watch = self.pump._task, self.pump.supervisor._task
        requesting = self.rows("model_attempts")[0]
        prepared = self.rows("model_steps")[0]
        self.assertEqual(requesting["status"], "requesting")
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0,
            idempotency_key="retained-pause", action="pause"))
        self.pump.notify()
        waiter = asyncio.create_task(self.pump.wait())
        await asyncio.sleep(0)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        self.assertIs(self.pump._task, original_loop)
        self.assertIs(self.pump.supervisor._task, original_watch)
        self.assertFalse(original_loop.done())
        self.assertEqual(self.cancelled_requests, [])
        self.assertEqual(self.transports[0].close_count, 0)
        self.assertEqual(self.service.get(self.run["id"])["pause_status"], "requested")
        self.assertEqual(self.rows("model_attempts"), [requesting])
        self.releases[0].set()
        await self.until(lambda: self.service.get(self.run["id"])["pause_status"] == "paused"
                         and self.pump._turn_task is None)
        accepted = self.rows("model_attempts")[0]
        step = self.rows("model_steps")[0]
        self.assertEqual((accepted["id"], accepted["status"]), (requesting["id"], "completed"))
        self.assertIsNotNone(accepted["local_retirement_ref"])
        self.assertEqual(step["accepted_attempt_id"], accepted["id"])
        for field in ("id", "request", "request_hash", "basis", "input_hash", "counter_version"):
            self.assertEqual(step[field], prepared[field], field)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 20)
        self.assertEqual(self.transports[0].close_count, 1)
        self.assertEqual(len(self.rows("workspace_claims")), 1)
        saved = await self.checkpoints()
        position, segments = self.pump.position, self.rows("graph_segments")
        self.pump.notify()
        await asyncio.sleep(0.15)
        self.assertEqual(await self.checkpoints(), saved)
        self.assertEqual(self.pump.position, position)
        self.assertEqual(self.rows("graph_segments"), segments)
        self.assertEqual(self.rows("model_attempts"), [accepted])
        self.assertEqual(len(self.sent), 1)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 1,
            idempotency_key="retained-continue", action="continue"))
        self.pump.notify()
        await self.until(lambda: len(self.sent) == 2)
        self.assertEqual([role for role, _ in self.sent], ["planner", "actor"])
        self.assertEqual(self.rows("model_attempts")[0], accepted)
        self.assertEqual(self.rows("model_steps")[0], step)
        plans, candidates = self.rows("agent_plans"), self.rows("role_candidates")
        self.assertEqual((len(plans), len(candidates)), (1, 1))
        self.assertEqual(plans[0]["model_step_id"], prepared["id"])
        self.assertEqual(plans[0]["proposal_ref"], candidates[0]["candidate_ref"])
        self.assertEqual(candidates[0]["attempt_id"], accepted["id"])
        self.assertIs(self.pump._task, original_loop)
        self.assertIs(self.pump.supervisor._task, original_watch)
        version, receipt = self.cancel("retained-cancel-actor")
        await self.assert_cancelled_once(attempts=2)
        self.assertEqual(self.cancelled_requests, ["actor"])
        self.assertEqual(self.rows("model_attempts")[0], accepted)
        self.assertIsNone(self.rows("model_steps")[1]["accepted_attempt_id"])
        self.assertEqual(self.pump.cancellation.request_cancel(self.identity,
            expected_run_version=version, idempotency_key="retained-cancel-actor"), receipt)

    async def test_cancel_waits_for_original_transport_close_before_terminal(self):
        self.delayed_close = True
        self.pump.start()
        await self.until(lambda: len(self.sent) == 1)
        self.assert_request_profile(self.sent[0][1])
        attempt = self.rows("model_attempts")[0]
        original_loop, original_turn = self.pump._task, self.pump._turn_task
        version, receipt = self.cancel("retained-close-cancel")
        await asyncio.wait_for(self.transports[0].closing.wait(), 10)
        self.assertEqual(self.cancelled_requests, ["planner"])
        waiter = asyncio.create_task(self.pump.wait())
        await asyncio.sleep(0)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        self.assertIs(self.pump._task, original_loop)
        self.assertIs(self.pump._turn_task, original_turn)
        self.assertFalse(original_loop.done())
        self.assertFalse(original_turn.done())
        self.assertEqual(self.transports[0].close_count, 0)
        self.assertEqual(self.service.get(self.run["id"])["status"], "cancelling")
        self.assertEqual(len(self.rows("workspace_claims")), 1)
        self.assertFalse(any(row["type"] == "run.finished" for row in self.rows("run_events")))
        self.assertIsNone(self.rows("model_attempts")[0]["local_retirement_ref"])
        self.assertEqual(self.rows("model_attempts")[0]["id"], attempt["id"])
        self.transports[0].release_close.set()
        await self.assert_cancelled_once(attempts=1)
        self.assertIsNone(self.rows("model_steps")[0]["accepted_attempt_id"])
        self.assertEqual(self.pump.cancellation.request_cancel(self.identity,
            expected_run_version=version, idempotency_key="retained-close-cancel"), receipt)


@unittest.skipUnless(os.name == "nt", "Uses the actual Windows workspace")
class OpenAIRetainedDriverTests(RetainedDriverContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


@unittest.skipUnless(os.name == "nt", "Uses the actual Windows workspace")
class DeepSeekRetainedDriverTests(RetainedDriverContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"


if __name__ == "__main__":
    unittest.main()
