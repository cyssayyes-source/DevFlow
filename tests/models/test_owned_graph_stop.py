"""Both actual SDKs retire from the original active root graph, without paid I/O.

This exercises same-process owner retirement, not a terminal cancellation service
or proof that an old process stopped. HTTP frames and close barriers are fixtures.
"""

import asyncio
import unittest

import httpx
from langgraph.types import StateSnapshot

from contracts.validation import loads
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from tests.models.streaming_fixtures import WireStream, event
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class ClosingStream(WireStream):
    def __init__(self, frames):
        super().__init__(frames, entered=asyncio.Event(), release=asyncio.Event())
        self.closing = asyncio.Event()
        self.close_release = asyncio.Event()
        self.close_release.set()

    async def aclose(self):
        self.closing.set()
        await self.close_release.wait()
        await super().aclose()


class CountedTransport(httpx.MockTransport):
    def __init__(self, handler):
        super().__init__(handler)
        self.close_count = 0

    async def aclose(self):
        self.close_count += 1
        await super().aclose()


class OwnedGraphStopContract(AgentRuntimeFixture):
    streaming = True

    def setUp(self):
        self.setup_agent()
        self.delay_close = False
        self.wire = None

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def http_transport(self, spec):
        transport = CountedTransport(lambda request: self.response(spec, request))
        self.transports.append(transport)
        return transport

    def response(self, spec, request):
        self.assertEqual(spec.document()["role"], "planner")
        self.requests.append(("planner", request))
        identity = {"id": "owned_stream", "model": "offline"}
        if self.provider_id == "openai":
            frames = [event({"type": "response.created", "sequence_number": 0,
                "response": {**identity, "status": "in_progress", "output": []}}, "response.created"),
                event({"type": "response.output_text.delta", "sequence_number": 1,
                    "delta": '{"kind":"plan_proposal"'}, "response.output_text.delta")]
        else:
            frames = [event({**identity, "object": "chat.completion.chunk", "choices": [{"index": 0,
                "delta": {"role": "assistant", "content": '{"kind":"plan_proposal"',
                    "reasoning_content": "private partial reasoning"}, "finish_reason": None}]})]
        self.wire = ClosingStream(frames)
        if self.delay_close:
            self.wire.close_release.clear()
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=self.wire)

    async def start_stream(self):
        _, step = await self.prepare_first_request()
        task = asyncio.create_task(self.next_segment())

        async def cleanup():
            self.gateway.signal_stop(self.identity)
            self.coordinator.signal_stop(self.identity)
            if self.wire is not None:
                self.wire.close_release.set()
                self.wire.release.set()
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 15)
            self.assertTrue(await self.gateway.drain_run(self.identity))

        self.addAsyncCleanup(cleanup)
        async with asyncio.timeout(15):
            while self.wire is None:
                if task.done():
                    task.result()
                    self.fail("Graph returned before the original stream was entered")
                await asyncio.sleep(0.01)
            await self.wire.entered.wait()
        self.assertFalse(task.done())
        self.assertFalse(self.wire.closed)
        self.assertFalse(await self.gateway.drain_run(self.identity, timeout=0))
        return step, task

    def signal_stop(self):
        self.gateway.signal_stop(self.identity)
        self.tool_gateway.signal_stop(self.identity)
        self.coordinator.signal_stop(self.identity)

    def assert_retired(self, step, *, status):
        with self.db.transaction() as tx:
            graph = self.coordinator.retirement_check(tx, self.identity)
            model = self.gateway.retirement_check(tx, self.identity)
            tools = self.tool_gateway.retirement_check(tx, self.identity)
            row = dict(tx.execute("SELECT * FROM model_attempts WHERE model_step_id=?", (step.model_step_id,)).fetchone())
            self.assertEqual(row["status"], status)
            self.assertIsNotNone(row["local_retirement_ref"])
            self.assertIsNone(row["retry_ref"])
            self.assertIsNone(row["retry_at"])
            self.assertEqual(row["charged_tokens"], row["reserved_tokens"])
            self.assertGreater(row["charged_tokens"], 0)
            self.assertEqual(len(model["attempts"]), 1)
            self.assertEqual(model["attempts"][0]["id"], row["id"])
            self.assertEqual((model["attempts"][0]["request_task_done"], model["attempts"][0]["provider_closed"]), (1, 1))
            self.assertEqual(tools["calls"], [])
            self.assertEqual(len(graph["segments"]), tx.execute("SELECT count(*) FROM graph_segments").fetchone()[0])
            self.assertGreaterEqual(graph["stopped_drivers"], len(graph["segments"]))
            self.assertEqual(tx.execute("SELECT count(*) FROM graph_segments WHERE status<>'settled'").fetchone()[0], 0)
            self.assertIsNone(tx.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])
            for table in ("role_candidates", "agent_plans", "tool_calls", "agent_completion_candidates"):
                self.assertEqual(tx.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
            self.assertEqual(tx.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 1)
            self.assertEqual(tx.execute("SELECT count(*) FROM model_retirements").fetchone()[0], 1)
            self.assertEqual(tx.execute("SELECT reserved_tokens FROM budget_accounts").fetchone()[0], 0)
            self.assertEqual(tx.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(tx.execute("SELECT status FROM runs WHERE id=?", (self.run["id"],)).fetchone()[0], "running")
            self.assertEqual(tx.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)
        result = loads(row["result"])
        self.assertFalse(result["response_complete"])
        self.assertIsNone(result["continuation_ref"])
        self.assertEqual(result["error_code"], "MODEL_CANCELLED")
        self.assertEqual(result["usage"]["measurement_quality"], "unknown")
        evidence = loads(self.store.read_internal(ArtifactRef(**result["response_ref"]), run_id=self.run["id"]))
        self.assertNotIn("message", evidence)
        self.assertFalse(evidence["transport"]["terminal_seen"])
        self.assertEqual(evidence["transport"]["error_code"], "MODEL_CANCELLED")
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))
        self.assertTrue(self.wire.closed)
        self.assertEqual(self.transports[0].close_count, 1)
        return row, graph, model

    async def test_stop_retires_actual_stream_and_checkpoint_without_adoption_or_retry(self):
        step, task = await self.start_stream()
        self.signal_stop()
        self.assertTrue(await self.gateway.drain_run(self.identity))
        self.assertTrue(await self.coordinator.drain_run(self.identity))
        self.assertTrue(await self.tool_gateway.drain_run(self.identity))
        position = await task
        self.assertFalse(any(item.node == "retry_gate" for item in position.tasks))
        self.assertEqual(await self.driver.inspect(), position)
        original = self.assert_retired(step, status="cancelled")
        snapshots = [await self.driver.graph.aget_state(self.driver.config, subgraphs=True)]
        outcomes = []
        while snapshots:
            snapshot = snapshots.pop()
            outcome = snapshot.values.get("model_outcome")
            if outcome is not None and outcome["model_step_id"] == step.model_step_id:
                outcomes.append(outcome)
            snapshots.extend(item.state for item in snapshot.tasks if isinstance(item.state, StateSnapshot))
        self.assertTrue(outcomes)
        for outcome in outcomes:
            self.assertEqual((outcome["kind"], outcome["attempt_id"], outcome["retry_ref"]),
                ("stale", original[0]["id"], None))
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_DISPATCH_STOPPED"):
            await self.coordinator.advance(position, "blocked_after_stop")
        self.assertTrue(await self.gateway.drain_run(self.identity))
        self.assertTrue(await self.coordinator.drain_run(self.identity))
        self.assertEqual(self.assert_retired(step, status="cancelled"), original)

    async def test_late_stream_close_retains_original_cleanup_after_timeout_and_cancelled_waiter(self):
        self.delay_close = True
        step, task = await self.start_stream()
        self.signal_stop()
        await asyncio.wait_for(self.wire.closing.wait(), 5)
        self.assertFalse(await self.gateway.drain_run(self.identity, timeout=0.01))
        self.assertFalse(await self.coordinator.drain_run(self.identity, timeout=0.01))
        for owner in (self.gateway, self.coordinator):
            waiter = asyncio.create_task(owner.drain_run(self.identity, timeout=10))
            await asyncio.sleep(0)
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
        self.assertFalse(task.cancelled())
        await asyncio.wait_for(asyncio.shield(task), 15)
        with self.db.transaction() as tx:
            row = tx.execute("SELECT status,local_retirement_ref FROM model_attempts").fetchone()
            self.assertEqual(tuple(row), ("unknown", None))
            with self.assertRaisesRegex(AdmissionDenied, "MODEL_RETIREMENT_UNVERIFIED"):
                self.gateway.retirement_check(tx, self.identity)
            self.assertEqual(tx.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
        self.assertFalse(self.wire.closed)
        self.wire.close_release.set()
        self.assertTrue(await self.gateway.drain_run(self.identity))
        self.assertTrue(await self.coordinator.drain_run(self.identity))
        self.assertTrue(await self.tool_gateway.drain_run(self.identity))
        original = self.assert_retired(step, status="unknown")
        fresh = GraphCoordinator(self.scheduler, lambda identity: self.fail("Fresh coordinator must not create a driver"))
        fresh.signal_stop(self.identity)
        self.assertFalse(await fresh.drain_run(self.identity))
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_RETIREMENT_UNVERIFIED"):
                fresh.retirement_check(tx, self.identity)
        self.assertEqual(self.assert_retired(step, status="unknown"), original)

    async def test_stop_at_original_unsent_checkpoint_creates_no_attempt_or_transport(self):
        _, step = await self.prepare_first_request()
        position = self.position
        self.signal_stop()
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_DISPATCH_STOPPED"):
            await self.next_segment()
        self.assertTrue(await self.gateway.drain_run(self.identity))
        self.assertTrue(await self.coordinator.drain_run(self.identity))
        self.assertTrue(await self.tool_gateway.drain_run(self.identity))
        self.assertEqual(await self.driver.inspect(), position)
        with self.db.transaction() as tx:
            self.assertEqual(self.gateway.retirement_check(tx, self.identity)["attempts"], [])
            self.assertGreater(len(self.coordinator.retirement_check(tx, self.identity)["segments"]), 0)
            self.assertEqual(tx.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)
            self.assertEqual(tx.execute("SELECT count(*) FROM model_steps WHERE id=?", (step.model_step_id,)).fetchone()[0], 1)
            self.assertEqual(tx.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))


class OpenAIOwnedGraphStopTests(OwnedGraphStopContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekOwnedGraphStopTests(OwnedGraphStopContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    thinking = True


if __name__ == "__main__":
    unittest.main()
