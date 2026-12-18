"""Real source ledger through SDK and model adoption; HTTP responses are fixtures.

The graph wrapper and runtime composition are test adapters, not the production
Run factory. No paid request or model-generated task success is asserted here.
"""

import asyncio
from dataclasses import asdict
from hashlib import sha256
import unittest

import httpx

from contracts.validation import loads
from devflow.agent.decisions import DecisionBasis
from devflow.context.builder import DeterministicContextBuilder, canonical_bytes, freeze_tool_exposure
from devflow.context.meter import ByteEstimatePolicy, FrozenV2RequestMeter
from devflow.infrastructure.models import DeepSeekProvider, OpenAIProvider
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.runtime.inputs import InputService
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.context import CapacityPolicy
from devflow.runtime.sources import ContextSourceService, EMPTY_EVIDENCE_DIGEST
from tests.models.provider_fixtures import Schemas
from tests.models.test_gateway_integration import GatewayProviderChecks


class SourceGatewayChecks(GatewayProviderChecks):
    async def prepare_input(self):
        self.sources = ContextSourceService(self.db, self.store, self.store)
        with self.db.snapshot() as connection:
            self.trigger_id = connection.execute(
                "SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (self.run["id"],),
            ).fetchone()[0]
        acquired = self.sources.acquire(self.run["id"], self.trigger_id, kind="trigger", server_now=self.now)
        unit = self.sources.prepare_unit(acquired, unit_id="trigger", ordinal=0,
                                         mandatory=True, priority=100, server_now=self.now)
        cls = OpenAIProvider if self.provider_id == "openai" else DeepSeekProvider
        projector = cls(self.model, artifacts=self.artifacts, credentials=self.credentials, tool_schemas=Schemas(),
                        transport=OpenAISDKTransport(http_transport=httpx.MockTransport(self.http_handler)))
        profile_hash = sha256(canonical_bytes(self.profile)).hexdigest()
        self.meter = FrozenV2RequestMeter(
            projector, model_profile=self.profile, tools=(), max_output_tokens=100, streaming=False, artifacts={},
            policy=ByteEstimatePolicy(profile_hash, "source-integration.v1", 1, 1024, 32, 64),
        )
        try:
            self.context_prepared = DeterministicContextBuilder(self.meter).build(
                assembly_id="source-integration", context=self.context, model_profile=self.profile, role="actor",
                units=(unit,),
                sources=(acquired.source,),
                exposure=freeze_tool_exposure(role="actor", catalog=self.catalog, profile_sha256=profile_hash, entries=()),
                capacity=CapacityPolicy(10000, 9000, 100, 0), server_now=self.now,
            )
        finally:
            await projector.aclose()
        self.assertFalse(self.secret_reads)
        publication = self.sources.prepare_context(self.run["id"], self.context_prepared)
        with self.db.transaction() as tx:
            self.registered_context = self.sources.register_context(tx, self.identity, publication, server_now=self.now)
            tx.commit()
        self.basis = DecisionBasis(self.run["id"], self.identity.execution_epoch, 0, 0,
                                   self.context_prepared.source_guard, EMPTY_EVIDENCE_DIGEST)
        reference = asdict(self.registered_context.input_ref)
        self.step_request = {"context": self.context, "model_step_id": "model-step", "expected_step_version": 1,
                             "input_ref": reference, "input_hash": reference["sha256"], "model_profile": self.profile,
                             "max_output_tokens": 100, "timeout_seconds": 10, "tools": []}
        self.input_token_bound = self.context_prepared.measurement.input_tokens
        self.counter_version = self.context_prepared.measurement.counter_version

    def source_check(self, tx, basis, now):
        self.sources.source_check(tx, basis, now)

    def invalidate_trigger(self):
        with self.db.transaction() as tx:
            self.sources.invalidate(
                tx, run_id=self.run["id"], source_id=self.trigger_id, expected_validity_version=1,
                status="stale", reason="Source revoked during model work", actor="runtime", server_now=self.now,
            )
            tx.commit()

    async def test_actual_wire_matches_registered_measurement_and_restart(self):
        await self.complete(await self.before_request())
        outcome = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(outcome.kind, "accepted")
        self.assertEqual(len(self.http_calls), 1)
        self.assertEqual(len(self.http_calls[0].content), self.context_prepared.measurement.request_bytes)
        body = loads(self.http_calls[0].content)
        history = body["input"] if self.provider_id == "openai" else body["messages"]
        self.assertIn("Inspect workspace", canonical_bytes(history).decode())
        self.sources = ContextSourceService(self.db, self.store, self.store)
        self.gateway = self.make_gateway()
        self.assertEqual(await self.gateway.request_once(self.identity, self.prepared), outcome)
        self.assertEqual(len(self.http_calls), 1)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 27)

    async def test_source_revoked_before_dispatch_uses_no_request_or_credential(self):
        await self.before_request()
        self.invalidate_trigger()
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
            await self.gateway.request_once(self.identity, self.prepared)
        self.assertFalse(self.http_calls)
        self.assertFalse(self.secret_reads)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)

    async def assert_stale_inflight(self, invalidate):
        await self.before_request()
        self.http_release.clear()
        task = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        try:
            await asyncio.wait_for(self.http_entered.wait(), 10)
            invalidate()
        finally:
            self.http_release.set()
            outcome = await task
        self.assertEqual(outcome.kind, "stale")
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 27)
        self.assertTrue(await self.gateway.drain(timeout=5))
        self.assertEqual((len(self.http_calls), len(self.secret_reads)), (1, 1))
        with self.assertRaises(AdmissionDenied):
            self.gateway.decision_source(self.identity, outcome)
        with self.db.snapshot() as connection:
            step = connection.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()
            attempt = connection.execute("SELECT local_retirement_ref FROM model_attempts").fetchone()
            self.assertIsNone(step[0])
            self.assertIsNotNone(attempt[0])

    async def test_source_revoked_during_request_keeps_usage_but_rejects_adoption(self):
        await self.assert_stale_inflight(self.invalidate_trigger)

    async def test_real_guidance_during_request_keeps_usage_but_rejects_adoption(self):
        def guidance():
            response = InputService(self.scheduler, self.store).guidance(
                self.run["id"], {"kind": "guidance", "text": "Use the newly specified acceptance criterion"},
                idempotency_key="source-integration-guidance",
            )
            self.assertEqual(response["input"]["status"], "received")
        await self.assert_stale_inflight(guidance)


class OpenAISourceGatewayTests(SourceGatewayChecks, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekSourceGatewayTests(SourceGatewayChecks, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
