"""Both SDKs confirm pause only after original cleanup and reuse their response."""

import asyncio
from dataclasses import asdict
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.runtime.pause import RunPauseService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from tests.integration.test_graph_retirement import checkpoint_counts
from tests.models.test_facade_controls import BeforeTerminalStream, FacadeControlContract
from tests.models.test_owned_graph_stop import CountedTransport
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class PausedCloseTransport(CountedTransport):
    def __init__(self, handler):
        super().__init__(handler)
        self.closing = asyncio.Event()
        self.release_close = asyncio.Event()

    async def aclose(self):
        self.closing.set()
        await self.release_close.wait()
        await super().aclose()


class FacadePauseContract:
    streaming = True
    setUp = FacadeControlContract.setUp
    asyncSetUp = FacadeControlContract.asyncSetUp
    start_request = FacadeControlContract.start_request
    pause = FacadeControlContract.pause
    original_result = FacadeControlContract.original_result
    reach = FacadeControlContract.reach

    def http_transport(self, spec):
        transport = PausedCloseTransport(lambda request: self.response(spec, request))
        self.addCleanup(transport.release_close.set)
        self.transports.append(transport)
        return transport

    def wire_response(self, response):
        result = super().wire_response(response)
        if len(self.requests) == 1:
            self.wire = BeforeTerminalStream(result.stream.frames)
            self.stream_created.set()
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=self.wire)
        return result

    def pause_service(self):
        return RunPauseService(self.scheduler, coordinator=self.coordinator,
                               models=self.gateway, tools=self.tool_gateway)

    def execution_records(self):
        with self.db.snapshot() as connection:
            records = {table: [dict(row) for row in connection.execute(
                "SELECT * FROM " + table + " WHERE run_id=? ORDER BY rowid", (self.identity.run_id,))]
                for table in ("model_steps", "model_attempts", "budget_accounts", "pause_confirmations")}
            records["usage"] = [dict(row) for row in connection.execute(
                "SELECT u.* FROM model_usage_evidence u JOIN model_attempts a ON a.id=u.attempt_id "
                "WHERE a.run_id=? ORDER BY u.rowid", (self.identity.run_id,))]
        return records

    async def test_confirmed_generation_waits_for_cleanup_then_continues_original_result(self):
        prepared, operation = await self.start_request()
        transport = self.transports[0]
        self.pause()
        service = self.pause_service()
        entered = asyncio.Event()
        original_wait = self.gateway.wait_quiescent

        async def observed_wait(*args, **kwargs):
            entered.set()
            return await original_wait(*args, **kwargs)

        with patch.object(self.gateway, "wait_quiescent", new=observed_wait):
            waiter = asyncio.create_task(service.confirm_pause(
                self.identity, expected_pause_generation=1, timeout=10))
            try:
                await asyncio.wait_for(entered.wait(), 5)
            finally:
                waiter.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await waiter
        self.assertFalse(operation.done())
        self.assertFalse(self.wire.closed)
        self.assertFalse(transport.closing.is_set())
        self.assertEqual(self.execution_records()["pause_confirmations"], [])

        self.scheduler.set_pause(PauseCommand(self.run["id"], 1, "continue-first", "continue"))
        self.scheduler.set_pause(PauseCommand(self.run["id"], 2, "pause-again", "pause"))
        with self.assertRaisesRegex(AdmissionDenied, "PAUSE_GENERATION_CONFLICT"):
            await service.confirm_pause(self.identity, expected_pause_generation=1)
        self.wire.release.set()
        await asyncio.wait_for(transport.closing.wait(), 10)
        with self.assertRaisesRegex(AdmissionDenied, "PAUSE_QUIESCENCE_UNVERIFIED"):
            await service.confirm_pause(self.identity, expected_pause_generation=3, timeout=0.01)
        self.assertFalse(operation.done())
        during = self.execution_records()
        self.assertEqual(during["pause_confirmations"], [])
        self.assertIsNone(during["model_steps"][0]["accepted_attempt_id"])
        self.assertIsNone(during["model_attempts"][0]["local_retirement_ref"])
        self.assertEqual(during["usage"], [])
        self.assertEqual(self.service.get(self.run["id"])["pause_status"], "requested")
        transport.release_close.set()
        await asyncio.wait_for(operation, 15)
        step, attempt = self.original_result(prepared, adopted=True)
        parked, counts = self.position, await checkpoint_counts(self.saver)
        before = self.execution_records()

        confirmation = await service.confirm_pause(self.identity, expected_pause_generation=3)
        self.assertEqual((confirmation["pause_generation"], confirmation["pause_status"]), (3, "paused"))
        confirmed = self.execution_records()
        self.assertEqual({key: value for key, value in confirmed.items() if key != "pause_confirmations"},
                         {key: value for key, value in before.items() if key != "pause_confirmations"})
        self.assertEqual(len(confirmed["pause_confirmations"]), 1)
        proof = loads(confirmed["pause_confirmations"][0]["evidence"])
        self.assertEqual(proof["identity"], asdict(self.identity))
        self.assertEqual([item["id"] for item in proof["models"]["attempts"]], [attempt["id"]])
        self.assertEqual(proof["tools"]["calls"], [])
        self.assertEqual(await self.pause_service().confirm_pause(
            self.identity, expected_pause_generation=3), confirmation)
        self.assertEqual(self.execution_records(), confirmed)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            await self.next_segment()
        self.assertEqual(self.position, parked)
        self.assertEqual(await checkpoint_counts(self.saver), counts)

        command = PauseCommand(self.run["id"], 3, "continue-confirmed", "continue")
        receipt = self.scheduler.set_pause(command)
        self.assertEqual((receipt.pause_generation, receipt.pause_status), (4, "active"))
        self.assertEqual(self.scheduler.set_pause(command), receipt)
        with self.assertRaisesRegex(AdmissionDenied, "PAUSE_GENERATION_CONFLICT"):
            await service.confirm_pause(self.identity, expected_pause_generation=3)
        await self.reach("dispatch_decision")
        self.assertEqual(self.execution_records(), confirmed)
        with self.db.snapshot() as connection:
            candidates = connection.execute("SELECT model_step_id,attempt_id FROM role_candidates WHERE run_id=?",
                                            (self.identity.run_id,)).fetchall()
            self.assertEqual([tuple(row) for row in candidates], [(step["id"], attempt["id"])])
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE run_id=? AND type='run.paused'",
                                               (self.identity.run_id,)).fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE run_id=? AND type='run.finished'",
                                               (self.identity.run_id,)).fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?",
                                               (self.identity.run_id,)).fetchone()[0], 1)
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))
        self.assertEqual([item.close_count for item in self.transports], [1])


class OpenAIFacadePauseTests(FacadePauseContract, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekFacadePauseTests(FacadePauseContract, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    thinking = True


if __name__ == "__main__":
    unittest.main()
