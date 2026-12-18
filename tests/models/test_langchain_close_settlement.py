"""Actual Gateway accounting after stopping a received ChatModel response."""

import asyncio
import unittest

from contracts.validation import loads
from devflow.application.common.artifacts import ArtifactRef
from tests.models.test_langchain_failure_composition import _FailureFixture
from tests.models.test_owned_graph_stop import CountedTransport


class _HeldClientTransport(CountedTransport):
    def __init__(self, handler, entered, release):
        super().__init__(handler)
        self.entered, self.release = entered, release

    async def aclose(self):
        self.entered.set()
        await self.release.wait()
        await super().aclose()


class _ClientFixture(_FailureFixture):
    def http_transport_factory(self, spec):
        self.assertEqual(spec, self.spec)
        transport = _HeldClientTransport(self.http_handler, self.close_entered, self.close_release)
        self.http_transports.append(transport)
        return transport


class LangChainCloseSettlementTests(unittest.IsolatedAsyncioTestCase):
    async def check_settlement(self, provider_id):
        fixture = _ClientFixture(self, provider_id, length_limited=True)
        await fixture.asyncSetUp()
        position = await fixture.ready_request()
        waiter = asyncio.create_task(fixture.driver.advance(position))
        try:
            await asyncio.wait_for(fixture.close_entered.wait(), 15)
            self.assertTrue(fixture.actor_wire.closed)
            original = fixture.records()
            attempt = original["model_attempts"][0]
            self.assertIsNone(attempt["local_retirement_ref"])
            self.assertEqual(original["model_usage_evidence"], [])
            self.assertGreater(original["budget_accounts"][0]["reserved_tokens"], 20)
            fixture.gateway.signal_stop(fixture.identity)
            await asyncio.sleep(0)
            fixture.gateway.signal_stop(fixture.identity)
            await asyncio.sleep(0)
            self.assertFalse(waiter.done())
            self.assertFalse(await fixture.gateway.drain(timeout=0))
            self.assertEqual(fixture.records(), original)
        finally:
            fixture.close_release.set()
            await asyncio.gather(waiter, return_exceptions=True)
            if fixture.driver._active is not None:
                await asyncio.shield(fixture.driver._active)
        await waiter
        self.assertTrue((await fixture.driver.stop_and_drain(timeout=5)).writers_stopped)
        self.assertTrue(await fixture.gateway.drain(timeout=5))
        saved = fixture.records()
        self.assertEqual(len(saved["model_attempts"]), 1)
        settled = saved["model_attempts"][0]
        self.assertEqual((settled["id"], settled["status"], settled["charged_tokens"]),
                         (attempt["id"], "cancelled", 20))
        self.assertIsNotNone(settled["local_retirement_ref"])
        self.assertIsNone(settled["retry_ref"])
        self.assertIsNone(settled["retry_at"])
        self.assertIsNone(saved["model_steps"][0]["accepted_attempt_id"])
        result = loads(settled["result"])
        self.assertEqual(result["usage"]["measurement_quality"], "measured")
        self.assertEqual(result["error_code"], "MODEL_CANCELLED")
        self.assertFalse(result["response_complete"])
        self.assertIsNone(result["continuation_ref"])
        evidence = loads(fixture.store.read_internal(ArtifactRef(**result["response_ref"]), run_id=fixture.run["id"]))
        raw = fixture.store.read_internal(ArtifactRef(**evidence["transport"]["raw_ref"]), run_id=fixture.run["id"])
        self.assertEqual(raw, b"".join(fixture.actor_wire.frames))
        self.assertEqual((len(saved["model_usage_evidence"]), len(saved["model_retirements"])), (1, 1))
        account = saved["budget_accounts"][0]
        self.assertEqual((account["consumed_tokens"], account["reserved_tokens"], account["reserved_seconds"]), (20, 0, 0))
        self.assertEqual(len(saved["workspace_claims"]), 1)
        for table in ("role_candidates", "role_tool_groups", "role_tool_mappings", "tool_calls"):
            self.assertEqual(saved[table], [], table)
        self.assertFalse(any(row["type"] == "run.finished" for row in saved["run_events"]))
        fixture.gateway.signal_stop(fixture.identity)
        self.assertTrue(await fixture.gateway.drain(timeout=5))
        self.assertEqual(fixture.records(), saved)
        self.assertEqual((len(fixture.http_calls), len(fixture.secret_reads)), (1, 1))
        self.assertEqual([transport.close_count for transport in fixture.http_transports], [1])
        fixture.read_file.assert_not_called()

    async def test_openai_original_client_closes_before_measured_cancelled_settlement(self):
        await self.check_settlement("openai")

    async def test_deepseek_original_client_closes_before_measured_cancelled_settlement(self):
        await self.check_settlement("deepseek")
