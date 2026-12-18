"""One original Run clock spans both SDKs, pause cleanup and resumed root work."""

import asyncio
from dataclasses import asdict
import unittest

import httpx

from contracts.validation import loads
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.active_time import RunActiveTime
from devflow.runtime.activity import RunActivityService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.pause import RunPauseService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from tests.models.test_facade_controls import BeforeTerminalStream, FacadeControlContract
from tests.models.test_owned_graph_stop import CountedTransport
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class FacadeActiveTimeContract:
    streaming = True
    asyncSetUp = FacadeControlContract.asyncSetUp
    start_request = FacadeControlContract.start_request
    pause = FacadeControlContract.pause
    original_result = FacadeControlContract.original_result
    reach = FacadeControlContract.reach

    def setUp(self):
        self.setup_agent()
        self.stream_created = asyncio.Event()
        self.wire = None
        self.elapsed_ns = 100_000_000_000
        self.timer = RunActiveTime(self.scheduler, monotonic_ns=lambda: self.elapsed_ns)
        self.timer.configure(self.identity)

    def http_transport(self, spec):
        transport = CountedTransport(lambda request: self.response(spec, request))
        self.transports.append(transport)
        return transport

    def wire_response(self, response):
        result = super().wire_response(response)
        if len(self.requests) == 1:
            self.wire = BeforeTerminalStream(result.stream.frames)
            self.stream_created.set()
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=self.wire)
        return result

    async def open_graph(self):
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "agent_checkpoints.sqlite3"))
        self.coordinator = GraphCoordinator(self.scheduler, self.driver_factory,
            human=self.human, inputs=self.runtime.inputs)
        self.activity = RunActivityService(self.scheduler, self.timer, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway)
        with self.db.snapshot() as connection:
            trigger = connection.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?",
                                         (self.identity.run_id,)).fetchone()[0]
        self.position = await self.coordinator.start(self.identity, self.segment(), {
            "identity": asdict(self.identity), "trigger_ref": trigger,
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
        return trigger

    def facts(self, timer=None):
        with self.db.transaction() as tx:
            return (timer or self.timer).snapshot(tx, self.identity)

    def budget_events(self):
        with self.db.snapshot() as connection:
            return [dict(row) for row in connection.execute(
                "SELECT * FROM run_events WHERE run_id=? AND type='budget.updated' ORDER BY seq",
                (self.identity.run_id,))]

    async def test_nested_sdk_pause_tail_and_resume_share_original_cumulative_time(self):
        self.assertIsNone(self.facts()["interval"])
        self.assertEqual(self.facts()["total_ns"], 0)
        prepared, operation = await self.start_request()
        self.elapsed_ns = 101_000_000_000
        self.pause()
        self.elapsed_ns = 105_000_000_000
        self.wire.release.set()
        await asyncio.wait_for(operation, 15)
        step, attempt = self.original_result(prepared, adopted=True)
        before = self.facts()
        self.assertEqual((before["total_ns"], before["interval"]["ordinal"], before["interval"]["status"]),
                         (5_000_000_000, 1, "open"))
        fresh = RunActiveTime(self.scheduler, monotonic_ns=lambda: 0)
        self.assertEqual(self.facts(fresh), before)
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_OWNER_LOST"):
            with self.db.transaction() as tx:
                fresh.checkpoint(tx, self.identity)
        self.assertEqual(self.facts(), before)

        self.elapsed_ns = 109_000_000_000
        service = RunPauseService(self.scheduler, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway)
        receipt = await service.confirm_pause(self.identity, expected_pause_generation=1)
        paused = self.facts()
        self.assertEqual((paused["total_ns"], paused["interval"]["status"], paused["interval"]["close_reason"]),
                         (9_000_000_000, "closed", "pause"))
        paused_events = self.budget_events()
        self.assertEqual(loads(paused_events[-1]["payload"])["consumed"]["active_seconds"], 9)
        self.elapsed_ns = 1_000_000_000_000
        self.assertEqual(await service.confirm_pause(self.identity, expected_pause_generation=1), receipt)
        self.assertEqual(self.activity.checkpoint(self.identity), paused)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 1, "managed-continue", "continue"))
        self.assertEqual(self.activity.checkpoint(self.identity), paused)
        self.assertEqual(self.budget_events(), paused_events)
        await self.reach("dispatch_decision")
        self.elapsed_ns += 3_000_000_000
        resumed = self.activity.checkpoint(self.identity)
        self.assertEqual((resumed["total_ns"], resumed["interval"]["ordinal"], resumed["interval"]["status"]),
                         (12_000_000_000, 2, "open"))
        resumed_events = self.budget_events()
        self.assertEqual(loads(resumed_events[-1]["payload"]), self.gateway.budget(self.identity.run_id))
        self.assertEqual(self.activity.checkpoint(self.identity), resumed)
        self.assertEqual(self.budget_events(), resumed_events)
        with self.db.snapshot() as connection:
            self.assertEqual(dict(connection.execute("SELECT * FROM model_steps WHERE id=?", (step["id"],)).fetchone()), step)
            self.assertEqual(dict(connection.execute("SELECT * FROM model_attempts WHERE id=?", (attempt["id"],)).fetchone()), attempt)
            account = connection.execute("SELECT active_seconds,reserved_seconds,consumed_tokens,reserved_tokens "
                "FROM budget_accounts WHERE run_id=?", (self.identity.run_id,)).fetchone()
            self.assertEqual(tuple(account), (12.0, 0.0, 20, 0))
            intervals = connection.execute("SELECT ordinal,high_water_ns-origin_ns,status FROM active_time_intervals "
                "WHERE run_id=? ORDER BY ordinal", (self.identity.run_id,)).fetchall()
            self.assertEqual([tuple(row) for row in intervals], [(1, 9_000_000_000, "closed"), (2, 3_000_000_000, "open")])
            self.assertEqual(connection.execute("SELECT count(*) FROM model_usage_evidence WHERE attempt_id=?",
                (attempt["id"],)).fetchone()[0], 1)
            self.assertEqual([tuple(row) for row in connection.execute(
                "SELECT model_step_id,attempt_id FROM role_candidates WHERE run_id=?", (self.identity.run_id,))],
                [(step["id"], attempt["id"])])
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?",
                (self.identity.run_id,)).fetchone()[0], 1)
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))
        self.assertEqual([transport.close_count for transport in self.transports], [1])


class OpenAIFacadeActiveTimeTests(FacadeActiveTimeContract, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekFacadeActiveTimeTests(FacadeActiveTimeContract, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    thinking = True


if __name__ == "__main__":
    unittest.main()
