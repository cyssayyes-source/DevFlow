"""Registered retry evidence changes only the original persisted backoff time."""

import asyncio
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
from datetime import timedelta
from email.utils import format_datetime
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.infrastructure.models.retry_advice import decode_retry_advice, encode_retry_advice
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.models.retry import RetryAfter
from devflow.runtime.scheduler import _stamp
from tests.runtime import test_models as model_fixtures
from tests.runtime.support import RuntimeFixture
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class AdviceProvider(model_fixtures.Provider):
    async def request(self, request):
        self.calls.append(deepcopy(request))
        self.entered.set()
        await self.release.wait()
        result = self.owner.gateway._fallback(request, self.owner.error_code)
        result.update(status="failed", finish_reason="error", usage=deepcopy(self.owner.usage))
        content = self.owner.legacy_content
        if self.owner.advice_seconds is not None:
            content = encode_retry_advice(RetryAfter(self.owner.http_status, self.owner.received_at,
                self.owner.advice_seconds), request=request, result=result)
        if content is not None:
            if self.owner.mutate_content is not None:
                content = self.owner.mutate_content(content)
            result["response_ref"] = self.owner.publish(content)
        if self.owner.mutate_result is not None:
            self.owner.mutate_result(request, result)
        self.owner.results.append(result)
        return result

    async def aclose(self):
        await super().aclose()
        self.owner.now += timedelta(seconds=self.owner.cleanup_seconds)


class RetryAdviceGatewayTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    make_gateway = model_fixtures.ModelGatewayTests.make_gateway
    prepare = model_fixtures.ModelGatewayTests.prepare
    publish = model_fixtures.ModelGatewayTests.publish
    wait_provider = model_fixtures.ModelGatewayTests.wait_provider

    def setUp(self):
        model_fixtures.ModelGatewayTests.setUp(self)
        self.received_at = self.now
        self.advice_seconds = 12
        self.cleanup_seconds = 0
        self.http_status = 429
        self.error_code = "MODEL_RATE_LIMITED"
        self.legacy_content = None
        self.mutate_content = self.mutate_result = None
        self.results = []

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def factory(self, request):
        provider = AdviceProvider(self)
        if self.release_immediately:
            provider.release.set()
        self.providers.append(provider)
        return provider

    def attempt(self, outcome):
        with self.db.snapshot() as connection:
            return dict(connection.execute("SELECT * FROM model_attempts WHERE id=?", (outcome.attempt_id,)).fetchone())

    async def assert_retry(self, seconds):
        settled = self.now + timedelta(seconds=self.cleanup_seconds)
        outcome = await self.gateway.request_once(self.identity, self.prepared)
        attempt = self.attempt(outcome)
        self.assertEqual((outcome.kind, outcome.error_code), ("retry_wait", self.error_code))
        self.assertEqual(attempt["retry_at"], _stamp(settled + timedelta(seconds=seconds)))
        self.assertIsNotNone(attempt["retry_ref"])
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual((attempt["status"], attempt["charged_tokens"]), ("failed", 27))
        self.assertEqual(loads(attempt["result"]), self.results[-1])
        budget = self.gateway.budget(self.run["id"])
        self.assertEqual(budget["reserved"]["tokens"], 0)
        with self.db.snapshot() as connection:
            active = connection.execute("SELECT active_seconds FROM budget_accounts").fetchone()[0]
        self.assertGreaterEqual(active, seconds)
        self.assertLess(active, seconds + 2)
        return outcome, attempt

    async def test_long_hint_is_persisted_once_and_rebuild_does_not_recompute(self):
        outcome, original = await self.assert_retry(12)
        self.now += timedelta(seconds=2)
        self.gateway = self.make_gateway()
        with patch.object(self.gateway, "_jitter", side_effect=AssertionError("original jitter is durable")):
            self.assertEqual(await self.gateway.request_once(self.identity, self.prepared), outcome)
            self.assertFalse(self.gateway.retry_ready(self.identity, self.prepared, outcome))
        self.assertEqual(self.attempt(outcome), original)
        self.assertEqual(len(self.providers), 1)
        self.now += timedelta(seconds=10)
        self.assertTrue(self.gateway.retry_ready(self.identity, self.prepared, outcome))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 1)

    async def test_zero_hint_keeps_existing_jitter_minimum(self):
        self.advice_seconds = 0
        await self.assert_retry(0.5)

    async def test_cleanup_elapsed_is_subtracted_from_hint(self):
        self.cleanup_seconds = 10
        await self.assert_retry(2)

    async def test_expired_hint_keeps_jitter_without_charging_elapsed_twice(self):
        self.cleanup_seconds = 20
        await self.assert_retry(0.5)

    async def test_no_hint_keeps_the_original_rate_error_and_jitter(self):
        self.advice_seconds = None
        _, attempt = await self.assert_retry(0.5)
        self.assertIsNone(attempt["response_ref"])

    async def test_legacy_error_or_partial_evidence_does_not_become_invalid_advice(self):
        self.advice_seconds = None
        for index, content in enumerate((b"legacy HTTP failure", b'{"error":{"message":"bounded legacy body"}}',
                b'{"codec":"openai.responses.v1.evidence.2","response":{},"transport":{},"delay_seconds":60}')):
            with self.subTest(content=content):
                if index:
                    self.prepared = self.prepare("legacy_" + str(index))
                self.legacy_content = content
                outcome = await self.gateway.request_once(self.identity, self.prepared)
                attempt = self.attempt(outcome)
                self.assertEqual((outcome.kind, attempt["error_code"]), ("retry_wait", "MODEL_RATE_LIMITED"))
                self.assertEqual(attempt["retry_at"], _stamp(self.now + timedelta(seconds=0.5)))
                self.assertEqual(attempt["response_ref"], self.results[-1]["response_ref"]["artifact_id"])

    async def test_wrong_original_binding_and_noncanonical_advice_cannot_schedule_retry(self):
        mutations = (
            lambda data: model_fixtures.encoded({**loads(data), "attempt_id": "other_attempt"}),
            lambda data: model_fixtures.encoded({**loads(data), "request_sha256": "0" * 64}),
            lambda data: model_fixtures.encoded({**loads(data), "delay_seconds": 61}),
            lambda data: data + b" ",
            lambda data: model_fixtures.encoded({**loads(data), "extra": "x" * 4096}),
        )
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index):
                if index:
                    self.prepared = self.prepare("invalid_" + str(index))
                self.mutate_content = mutate
                outcome = await self.gateway.request_once(self.identity, self.prepared)
                attempt = self.attempt(outcome)
                self.assertEqual((outcome.kind, outcome.error_code), ("fault", "MODEL_RESULT_INVALID"))
                self.assertIsNone(attempt["retry_at"])
                self.assertIsNone(attempt["retry_ref"])
                self.assertIsNotNone(attempt["local_retirement_ref"])
                self.assertEqual(attempt["charged_tokens"], 150)

    async def test_hash_size_unregistered_and_foreign_artifacts_are_rejected(self):
        other = self.new_run("third")
        def foreign(request, result):
            record = self.store.publish_raw(other["id"], b"foreign")
            with self.db.transaction() as tx:
                SqliteArtifactRegistry(self.db).register(tx, record, kind="model", created_at=self.now.isoformat())
                tx.commit()
            result["response_ref"] = asdict(record.reference)
        def unregistered(request, result):
            result["response_ref"] = asdict(self.store.publish_raw(self.run["id"], b"unregistered").reference)
        mutations = (lambda request, result: result["response_ref"].update(sha256="0" * 64),
            lambda request, result: result["response_ref"].update(size_bytes=result["response_ref"]["size_bytes"] + 1),
            unregistered, foreign)
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index):
                if index:
                    self.prepared = self.prepare("reference_" + str(index))
                self.mutate_result = mutate
                outcome = await self.gateway.request_once(self.identity, self.prepared)
                attempt = self.attempt(outcome)
                self.assertEqual(outcome.error_code, "MODEL_RESULT_INVALID")
                self.assertIsNone(attempt["retry_at"])
                self.assertEqual(attempt["charged_tokens"], 150)

    async def test_response_reads_are_outside_business_transaction(self):
        transaction, read, active, reads = self.db.transaction, self.store.read_internal, [], []
        @contextmanager
        def tracked():
            with transaction() as tx:
                active.append(tx)
                try:
                    yield tx
                finally:
                    active.remove(tx)
        def observed(reference, *, run_id):
            self.assertEqual(active, [])
            reads.append(reference)
            return read(reference, run_id=run_id)
        with patch.object(self.db, "transaction", tracked), patch.object(self.store, "read_internal", observed):
            await self.assert_retry(12)
        self.assertEqual(len(reads), 1)

    async def test_provider_mutation_after_verification_cannot_replace_response_binding(self):
        verify = self.gateway._verify_result
        reference = self.publish(b"other registered response")
        def mutate_original(request, result):
            fact = verify(request, result)
            self.results[-1]["response_ref"] = reference
            return fact
        with patch.object(self.gateway, "_verify_result", side_effect=mutate_original):
            outcome = await self.gateway.request_once(self.identity, self.prepared)
        attempt = self.attempt(outcome)
        self.assertEqual(outcome.kind, "retry_wait")
        self.assertNotEqual(attempt["response_ref"], reference["artifact_id"])
        self.assertEqual(attempt["retry_at"], _stamp(self.now + timedelta(seconds=12)))

    async def test_source_revoked_at_close_retains_usage_and_original_advice_without_retry(self):
        original = AdviceProvider.aclose
        async def revoked(provider):
            await original(provider)
            self.sources_valid = False
        with patch.object(AdviceProvider, "aclose", new=revoked):
            outcome = await self.gateway.request_once(self.identity, self.prepared)
        attempt = self.attempt(outcome)
        self.assertEqual(outcome.kind, "stale")
        self.assertEqual((attempt["status"], attempt["charged_tokens"]), ("failed", 27))
        self.assertEqual(attempt["response_ref"], self.results[-1]["response_ref"]["artifact_id"])
        self.assertIsNone(attempt["retry_at"])

    async def test_local_stop_at_close_keeps_advice_but_does_not_schedule_retry(self):
        original = AdviceProvider.aclose
        async def stopped(provider):
            await original(provider)
            self.gateway.signal_stop(self.identity)
        with patch.object(AdviceProvider, "aclose", new=stopped):
            outcome = await self.gateway.request_once(self.identity, self.prepared)
        attempt = self.attempt(outcome)
        self.assertEqual(outcome.kind, "stale")
        self.assertEqual(attempt["charged_tokens"], 27)
        self.assertEqual(attempt["response_ref"], self.results[-1]["response_ref"]["artifact_id"])
        self.assertIsNone(attempt["retry_at"])

    async def test_late_cleanup_keeps_unknown_and_never_reopens_retry(self):
        self.release_immediately = False
        task = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        provider = await self.wait_provider()
        provider.close_release.clear()
        provider.release.set()
        try:
            outcome = await task
            self.assertEqual(outcome.error_code, "MODEL_RETIREMENT_UNVERIFIED")
            self.assertIsNone(self.attempt(outcome)["local_retirement_ref"])
        finally:
            provider.close_release.set()
            await asyncio.gather(task, return_exceptions=True)
        self.assertTrue(await self.gateway.drain(timeout=5))
        attempt = self.attempt(outcome)
        self.assertEqual((attempt["status"], attempt["charged_tokens"]), ("unknown", 27))
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual(attempt["response_ref"], self.results[-1]["response_ref"]["artifact_id"])
        self.assertIsNone(attempt["retry_at"])
        self.assertEqual(len(self.providers), 1)

    async def test_pause_and_attempt_limit_still_gate_an_eligible_retry(self):
        outcome, _ = await self.assert_retry(12)
        self.now += timedelta(seconds=12)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause", "pause"))
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            self.gateway.retry_ready(self.identity, self.prepared, outcome)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            await self.gateway.request_once(self.identity, self.prepared)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 1, "continue", "continue"))
        self.received_at = self.now
        second = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(second.kind, "retry_wait")
        self.now += timedelta(seconds=12)
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_BUDGET_EXHAUSTED"):
            await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(len(self.providers), 2)


class SDKAdviceFixture(AgentRuntimeFixture):
    def setUp(self):
        self.setup_agent()
        self.headers = {"Retry-After": "12"}
        self.http_status = 429
        self.cleanup_seconds = 0

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        _, self.prepared = await self.prepare_first_request()
        self.gateway.clock = lambda: self.now
        self.gateway._jitter = lambda: 0

    def http_transport(self, spec):
        owner = self
        class CleanupTransport(httpx.MockTransport):
            async def aclose(inner):
                owner.now += timedelta(seconds=owner.cleanup_seconds)
                await super().aclose()
        transport = CleanupTransport(lambda request: self.response(spec, request))
        self.transports.append(transport)
        return transport

    def response(self, spec, request):
        self.requests.append((spec.document()["role"], request))
        return httpx.Response(self.http_status, headers=self.headers, json={"error": {"message": "offline rate limit"}})

    async def request(self):
        original = OpenAISDKTransport.__init__
        request_once = self.gateway.request_once
        outcomes = []
        def configured(transport, **kwargs):
            original(transport, **kwargs, clock=lambda: self.now)
        async def observed(*args, **kwargs):
            outcome = await request_once(*args, **kwargs)
            outcomes.append(outcome)
            return outcome
        with patch.object(OpenAISDKTransport, "__init__", configured), \
                patch.object(self.gateway, "request_once", side_effect=observed):
            await self.next_segment()
        self.assertEqual(len(outcomes), 1)
        return outcomes[0]

    async def test_actual_sdk_date_advice_accounts_for_cleanup_and_keeps_registered_evidence(self):
        received = self.now
        self.http_status = 503
        self.headers = {"Retry-After": format_datetime(received.replace(microsecond=0) + timedelta(seconds=12), usegmt=True),
            "Date": "Tue, 01 Jan 2030 00:00:00 GMT"}
        self.cleanup_seconds = 10
        outcome = await self.request()
        self.assertEqual((outcome.kind, outcome.error_code), ("retry_wait", "MODEL_SERVICE_ERROR"))
        with self.db.snapshot() as connection:
            attempt = connection.execute("SELECT * FROM model_attempts").fetchone()
            result, request = loads(attempt["result"]), loads(attempt["request"])
            self.assertEqual(attempt["retry_at"], _stamp(received + timedelta(seconds=12)))
            self.assertEqual(attempt["charged_tokens"], attempt["reserved_tokens"])
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 1)
            self.assertIsNotNone(attempt["local_retirement_ref"])
        record = SqliteArtifactRegistry(self.db).get_artifact(result["response_ref"]["artifact_id"])
        advice = decode_retry_advice(self.store.read_internal(record.reference, run_id=self.run["id"]), request=request, result=result)
        self.assertEqual(advice, RetryAfter(503, received, 12))
        self.assertEqual(len(self.requests), 1)

    async def test_actual_sdk_invalid_or_missing_hint_retains_rate_error(self):
        self.headers = {"Retry-After": "61"}
        settled = self.now
        outcome = await self.request()
        self.assertEqual((outcome.kind, outcome.error_code), ("retry_wait", "MODEL_RATE_LIMITED"))
        with self.db.snapshot() as connection:
            attempt = connection.execute("SELECT * FROM model_attempts").fetchone()
            self.assertIsNone(attempt["response_ref"])
            self.assertEqual(attempt["retry_at"], _stamp(settled + timedelta(seconds=0.5)))
        self.assertEqual(len(self.requests), 1)


class OpenAIRetryAdviceSDKTests(SDKAdviceFixture, unittest.IsolatedAsyncioTestCase):
    pass


class DeepSeekRetryAdviceSDKTests(SDKAdviceFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    streaming = True


if __name__ == "__main__":
    unittest.main()
