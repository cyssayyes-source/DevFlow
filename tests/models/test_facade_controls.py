"""Real root requests finish before pause and guidance permit further decisions."""

import asyncio
import unittest

import httpx

from contracts.validation import loads
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.runs.control import PauseCommand
from tests.models.streaming_fixtures import WireStream
from tests.models.test_owned_graph_stop import CountedTransport
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class BeforeTerminalStream(WireStream):
    def __init__(self, frames):
        super().__init__(frames, entered=asyncio.Event(), release=asyncio.Event())

    async def __aiter__(self):
        for index, frame in enumerate(self.frames):
            if index == 1:
                self.entered.set()
                await self.release.wait()
            async for part in WireStream([frame]):
                yield part


class FacadeControlContract(AgentRuntimeFixture):
    streaming = True

    def setUp(self):
        self.setup_agent()
        self.stream_created = asyncio.Event()
        self.wire = None

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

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

    async def start_request(self):
        _, prepared = await self.prepare_first_request()
        task = asyncio.create_task(self.next_segment())

        async def cleanup():
            if self.wire is not None:
                self.wire.release.set()
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 15)

        self.addAsyncCleanup(cleanup)
        await asyncio.wait_for(self.stream_created.wait(), 15)
        await asyncio.wait_for(self.wire.entered.wait(), 15)
        self.assertFalse(task.done())
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT status FROM model_attempts").fetchone()[0], "requesting")
            self.assertIsNone(db.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])
        return prepared, task

    def pause(self):
        command = PauseCommand(self.run["id"], 0, "stream-pause", "pause")
        receipt = self.scheduler.set_pause(command)
        self.assertEqual((receipt.pause_generation, receipt.pause_status), (1, "requested"))
        self.assertEqual(self.scheduler.set_pause(command), receipt)
        self.assertFalse(self.wire.closed)
        return receipt

    async def assert_boundary_blocked(self):
        with self.db.snapshot() as db:
            before = db.execute("SELECT count(*) FROM graph_segments").fetchone()[0]
        parked = self.position
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            await self.next_segment()
        self.assertEqual(self.position, parked)
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM graph_segments").fetchone()[0], before)
            self.assertEqual(db.execute("SELECT count(*) FROM graph_segments WHERE status<>'settled'").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM role_candidates").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM run_events WHERE type='run.paused'").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))

    def resume_intent(self):
        before = self.gateway.budget(self.run["id"])
        with self.assertRaisesRegex(AdmissionDenied, "PAUSE_GENERATION_CONFLICT"):
            self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "obsolete-continue", "continue"))
        command = PauseCommand(self.run["id"], 1, "stream-continue", "continue")
        receipt = self.scheduler.set_pause(command)
        self.assertEqual((receipt.pause_generation, receipt.pause_status), (2, "active"))
        self.assertEqual(self.scheduler.set_pause(command), receipt)
        self.assertEqual(self.gateway.budget(self.run["id"]), before)

    def original_result(self, prepared, *, adopted):
        with self.db.snapshot() as db:
            step = dict(db.execute("SELECT * FROM model_steps WHERE id=?", (prepared.model_step_id,)).fetchone())
            attempt = dict(db.execute("SELECT * FROM model_attempts WHERE model_step_id=?", (prepared.model_step_id,)).fetchone())
            self.assertEqual(db.execute("SELECT count(*) FROM model_usage_evidence").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT reserved_tokens FROM budget_accounts").fetchone()[0], 0)
        self.assertEqual(attempt["status"], "completed")
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertIsNone(attempt["retry_ref"])
        self.assertEqual(step["status"], "completed" if adopted else "superseded")
        self.assertEqual(step["accepted_attempt_id"], attempt["id"] if adopted else None)
        result = loads(attempt["result"])
        self.assertTrue(result["response_complete"])
        self.assertEqual(result["usage"]["measurement_quality"], "measured")
        self.assertIsNotNone(result["response_ref"])
        self.assertEqual(attempt["charged_tokens"], 20)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 20)
        self.assertTrue(self.wire.closed)
        self.assertEqual([transport.close_count for transport in self.transports], [1])
        return step, attempt

    async def reach(self, node, limit=12):
        for _ in range(limit):
            if self.position.next_nodes == (node,):
                return
            await self.next_segment()
        self.fail("Root did not reach " + node)

    async def test_pause_during_stream_preserves_adoption_and_original_checkpoint(self):
        prepared, task = await self.start_request()
        self.pause()
        self.wire.release.set()
        await asyncio.wait_for(task, 15)
        step, attempt = self.original_result(prepared, adopted=True)
        await self.assert_boundary_blocked()
        self.resume_intent()
        await self.reach("dispatch_decision")
        with self.db.snapshot() as db:
            self.assertEqual(dict(db.execute("SELECT * FROM model_steps").fetchone()), step)
            self.assertEqual(dict(db.execute("SELECT * FROM model_attempts").fetchone()), attempt)
            candidates = db.execute("SELECT model_step_id,attempt_id FROM role_candidates").fetchall()
            self.assertEqual([tuple(row) for row in candidates], [(prepared.model_step_id, attempt["id"])])
            self.assertEqual(db.execute("SELECT count(*) FROM run_events WHERE type='run.pause_requested'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM run_events WHERE type='run.continued'").fetchone()[0], 1)
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))

    async def test_guidance_while_pause_requested_preserves_old_response_and_replans_after_input(self):
        prepared, task = await self.start_request()
        self.pause()
        guidance = self.runtime.inputs.guidance(self.run["id"],
            {"kind": "guidance", "text": "Use the revised requirement from the stream barrier"},
            idempotency_key="inflight-guidance")
        self.assertEqual(guidance["input"]["status"], "received")
        self.wire.release.set()
        await asyncio.wait_for(task, 15)
        old_step, old_attempt = self.original_result(prepared, adopted=False)
        await self.assert_boundary_blocked()
        with self.db.snapshot() as db:
            self.assertEqual(tuple(db.execute("SELECT received_input_seq,applied_input_seq FROM runs").fetchone()), (1, 0))
        self.resume_intent()
        await self.reach("input_sync")
        self.assertEqual(len(self.requests), 1)
        batch = self.runtime.inputs.prepare_application(self.identity, self.position)
        self.assertIsNotNone(batch)
        self.position = await self.coordinator.apply_inputs(self.position, self.segment(), batch)
        await self.reach("prepare_role")
        await self.next_segment()
        self.assertTrue(any(task.node == "request_once" for task in self.position.tasks))
        self.assertEqual(len(self.requests), 1)
        with self.db.snapshot() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM model_steps ORDER BY rowid")]
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0], old_step)
            self.assertNotEqual(rows[1]["input_hash"], old_step["input_hash"])
            self.assertNotEqual(rows[1]["id"], prepared.model_step_id)
            request = loads(rows[1]["request"])
            self.assertEqual((request["context"]["based_input_seq"], request["context"]["context_revision"]), (1, 1))
            self.assertEqual(db.execute("SELECT count(*) FROM input_applications WHERE status='confirmed'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM run_input_entries WHERE status='applied'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM role_candidates").fetchone()[0], 0)
        bundle = loads(self.store.read_internal(ArtifactRef(**request["input_ref"]), run_id=self.run["id"]))
        matching = [item for item in bundle["messages"]
            if "Use the revised requirement from the stream barrier" in item["message"]["content"]]
        self.assertEqual(len(matching), 1)
        self.assertEqual(matching[0]["message"]["role"], "user")
        self.assertTrue(all(item["message"]["role"] in {"system", "user"} for item in bundle["messages"]))
        self.assertTrue(all(item["continuation_ref"] is None for item in bundle["messages"]))
        await self.next_segment()
        await self.reach("dispatch_decision")
        with self.db.snapshot() as db:
            self.assertEqual(dict(db.execute("SELECT * FROM model_steps WHERE id=?", (prepared.model_step_id,)).fetchone()), old_step)
            self.assertEqual(dict(db.execute("SELECT * FROM model_attempts WHERE id=?", (old_attempt["id"],)).fetchone()), old_attempt)
            candidates = db.execute("SELECT model_step_id,attempt_id FROM role_candidates").fetchall()
            self.assertEqual(len(candidates), 1)
            self.assertEqual(candidates[0]["model_step_id"], rows[1]["id"])
            self.assertNotEqual(candidates[0]["attempt_id"], old_attempt["id"])
            self.assertEqual(db.execute("SELECT count(*) FROM model_usage_evidence").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM graph_segments WHERE status<>'settled'").fetchone()[0], 0)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 40)
        self.assertEqual((len(self.requests), len(self.credential_reads)), (2, 2))
        self.assertEqual([transport.close_count for transport in self.transports], [1, 1])


class OpenAIFacadeControlTests(FacadeControlContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekFacadeControlTests(FacadeControlContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    thinking = True


if __name__ == "__main__":
    unittest.main()
