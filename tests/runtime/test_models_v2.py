"""Generic ModelGateway on actual context/catalog/artifact and Provider adapters."""

import asyncio
from copy import deepcopy
from dataclasses import asdict
from datetime import timedelta
import threading
import sqlite3
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import ContractError, loads
from devflow.agent.role_output import role_output_schema
from devflow.context.builder import canonical_bytes
from devflow.context.meter import ByteEstimatePolicy
from devflow.context.meter_v2 import GenericRequestMeter
from devflow.infrastructure.models.generic_providers import GenericOpenAIProvider
from devflow.infrastructure.models.runtime_bindings import RunModelArtifacts
from devflow.infrastructure.models.sdk_transport import ProviderTransportError
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.models import ModelGateway, ModelProtocol
from devflow.runtime.model_dispatch import GenericModelDispatch, measure_dispatch
from devflow.application.common.errors import AdmissionDenied
from devflow.application.models.ports import ModelBinding
from devflow.application.common.errors import IdempotencyConflict
from tests.models.provider_fixtures import Credentials, FixtureTransport, RESPONSES
from tests.runtime.support import RuntimeFixture
from tests.runtime import test_sources_v2 as source_fixtures
from tests.runtime.test_attempt_dispatch import ObservedHttp


class GenericGatewayTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    create_run = source_fixtures.GenericSourceTests.create_run
    expose = source_fixtures.GenericSourceTests.expose
    build = source_fixtures.GenericSourceTests.build
    register_context = source_fixtures.GenericSourceTests.register
    basis_for = source_fixtures.GenericSourceTests.basis
    request_for = source_fixtures.GenericSourceTests.request
    revoke = source_fixtures.GenericSourceTests.revoke

    def setUp(self):
        source_fixtures.GenericSourceTests.setUp(self)
        self.prepared_context = self.build()
        self.registered = self.register_context(self.prepared_context)
        self.basis = self.basis_for(self.prepared_context)
        self.request = self.request_for(self.prepared_context, self.registered)
        self.providers, self.transports, self.created = [], [], {}
        self.block = False
        self.error = None
        self.usage_missing = False
        self.corrupt = None
        self.reject_provider = False
        self.tool_checks = 0
        self.gateway = self.make_gateway()
        self.step = self.register()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def make_gateway(self, **changes):
        async def checkpoint(identity, step):
            self.assertEqual(identity, self.identity)
            self.assertEqual(step.model_step_id, self.request["model_step_id"])

        def tools(tx, request, config):
            self.tool_checks += 1
            self.sources.tool_check(tx, request, config)

        options = dict(protocol=ModelProtocol.GENERIC_V2, source_check=self.sources.source_check,
            tool_check=tools, provider_check=self.provider_check, checkpoint_check=checkpoint,
            clock=lambda: self.now, jitter=lambda: 0)
        options.update(changes)
        factory = options.pop("provider_factory", self.factory)
        return ModelGateway(self.db, self.scheduler, self.store, factory, **options)

    def register(self, request=None, **changes):
        options = dict(role="actor", expected_output_schema=role_output_schema("actor"), basis=self.basis,
            input_token_bound=self.prepared_context.measurement.input_tokens,
            counter_version=self.prepared_context.measurement.counter_version)
        options.update(changes)
        return self.gateway.register_step(self.identity, "generic_request", request or self.request, **options)

    def factory(self, request):
        async def registered(record):
            with self.db.transaction() as tx:
                SqliteArtifactRegistry(self.db).register(tx, record, kind="model", created_at=self.now.isoformat())
                tx.commit()

        artifacts = RunModelArtifacts(self.run["id"], reader=self.store, writer=self.store, register=registered)
        transport = FixtureTransport("openai")
        transport.response["output"][1]["name"] = "read_workspace"
        transport.error = self.error
        if self.usage_missing:
            transport.response.pop("usage")
        if self.block:
            transport.release = asyncio.Event()
        provider = GenericOpenAIProvider(ModelBinding(self.binding.endpoint, self.binding.credential_ref, self.profile),
            artifacts=artifacts, credentials=Credentials(),
            tool_artifacts=self.sources.load_tool_material(self.run["id"], self.registered.exposure_ref), transport=transport)
        self.providers.append(provider)
        self.transports.append(transport)
        self.created[id(provider)] = canonical_bytes(request)
        original = provider.request

        async def request_once(value):
            # The physical request has no open business write transaction.
            with self.db.transaction() as tx:
                tx.execute("SELECT 1")
                tx.commit()
            result = await original(value)
            if self.corrupt == "result":
                result.pop("contract_version")
            elif self.corrupt == "output":
                content = await artifacts.read(result["response_ref"])
                output = loads(content)
                output.pop("contract_version")
                result["response_ref"] = await artifacts.write(canonical_bytes(output), classification="restricted_raw")
            return result

        provider.request = request_once
        return provider

    def provider_check(self, request, provider):
        if self.reject_provider or self.created.get(id(provider)) != canonical_bytes(request):
            raise AdmissionDenied("MODEL_DISPATCH_SPEC_MISMATCH")
        bundle = loads(self.store.read_internal(self.registered.input_ref, run_id=self.run["id"]))
        meter = GenericRequestMeter(provider, model_profile=self.profile, role="actor", tool_catalog=self.catalog,
            tool_exposure_ref=asdict(self.registered.exposure_ref), tool_exposure_digest=self.registered.exposure_ref.sha256,
            max_output_tokens=request["step"]["max_output_tokens"], thinking=False, streaming=False,
            artifacts={}, policy=ByteEstimatePolicy(self.prepared_context.measurement.profile_sha256,
                "generic-test", 1, 1024, 32, 64))
        if meter.measure(bundle, self.prepared_context.exposure) != self.prepared_context.measurement:
            raise AdmissionDenied("MODEL_DISPATCH_SPEC_MISMATCH")

    async def wait_transport(self):
        for _ in range(200):
            if self.transports:
                await asyncio.wait_for(self.transports[-1].entered.wait(), timeout=5)
                return self.transports[-1]
            await asyncio.sleep(0.001)
        self.fail("Transport did not start")

    async def test_generic_adapter_success_restart_reuse_and_original_tool_identity(self):
        outcome = await self.gateway.request_once(self.identity, self.step)
        self.assertEqual(outcome.kind, "accepted")
        self.assertTrue(self.transports[0].closed)
        self.assertEqual(len(self.transports[0].calls), 1)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 120)
        self.gateway = self.make_gateway()
        self.assertEqual(await self.gateway.request_once(self.identity, self.step), outcome)
        self.assertEqual(len(self.providers), 1)
        role, schema, source = self.gateway.decision_source(self.identity, outcome)
        self.assertEqual((role, schema, source.attempt_id), ("actor", role_output_schema("actor"), outcome.attempt_id))
        with self.db.snapshot() as db:
            attempt = db.execute("SELECT request,result FROM model_attempts").fetchone()
        request, result = loads(attempt["request"]), loads(attempt["result"])
        self.assertEqual(request["contract_version"], "model.v2")
        output = loads(self.store.read_internal(self.artifact_ref(result["response_ref"]), run_id=self.run["id"]))
        self.assertEqual(output["message"]["message"]["tool_calls"][0]["invocation"]["tool"], self.tool)

    @staticmethod
    def artifact_ref(value):
        from devflow.application.common.artifacts import ArtifactRef
        return ArtifactRef(**value)

    async def test_old_gateway_cannot_reuse_decision_or_correct_generic_usage(self):
        outcome = await self.gateway.request_once(self.identity, self.step)
        old = self.make_gateway(protocol=ModelProtocol.FROZEN_V2)
        for method in (lambda: old.decision_source(self.identity, outcome),
                       lambda: old.record_usage(outcome.attempt_id, "wrong_protocol", revision=2,
                           usage={"input_tokens": 1, "output_tokens": 1, "cached_input_tokens": 0, "measurement_quality": "measured"})):
            with self.assertRaisesRegex(AdmissionDenied, "MODEL_PROTOCOL_MISMATCH"):
                method()
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_PROTOCOL_MISMATCH"):
            await old.request_once(self.identity, self.step)

    async def test_missing_usage_is_conservative_and_releases_only_retired_hold(self):
        self.usage_missing = True
        outcome = await self.gateway.request_once(self.identity, self.step)
        self.assertEqual(outcome.kind, "accepted")
        budget = self.gateway.budget(self.run["id"])
        self.assertEqual(budget["consumed"]["tokens"], self.prepared_context.measurement.input_tokens + 100)
        self.assertEqual(budget["reserved"]["tokens"], 0)

    async def test_mixed_provider_result_and_output_are_never_adopted(self):
        self.corrupt = "result"
        result = await self.gateway.request_once(self.identity, self.step)
        self.assertEqual(result.kind, "fault")
        with self.db.snapshot() as db:
            row = db.execute("SELECT result FROM model_attempts").fetchone()
        self.assertEqual(loads(row["result"])["contract_version"], "model.v2")
        self.assertEqual(loads(row["result"])["error_code"], "MODEL_RESULT_INVALID")

    async def test_mixed_output_artifact_rejects_adoption(self):
        self.corrupt = "output"
        self.assertEqual((await self.gateway.request_once(self.identity, self.step)).kind, "fault")

    async def test_tool_revocation_after_reservation_charges_without_adopting(self):
        self.block = True
        task = asyncio.create_task(self.gateway.request_once(self.identity, self.step))
        transport = await self.wait_transport()
        self.revoke()
        transport.release.set()
        self.assertEqual((await task).kind, "stale")
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 120)

    async def test_provider_spec_rejection_never_sends_and_settles_zero(self):
        self.reject_provider = True
        result = await self.gateway.request_once(self.identity, self.step)
        self.assertEqual(result.kind, "fault")
        self.assertEqual(self.transports[0].calls, [])
        self.assertTrue(self.transports[0].closed)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 0)

    async def test_generic_retry_preserves_scope_and_backoff(self):
        self.error = ProviderTransportError("MODEL_RATE_LIMITED")
        first = await self.gateway.request_once(self.identity, self.step)
        self.assertEqual(first.kind, "retry_wait")
        self.assertFalse(self.gateway.retry_ready(self.identity, self.step, first))
        self.now += timedelta(seconds=1)
        self.error = None
        second = await self.gateway.request_once(self.identity, self.step)
        self.assertEqual(second.kind, "accepted")
        with self.db.snapshot() as db:
            requests = [loads(row[0]) for row in db.execute("SELECT request FROM model_attempts ORDER BY attempt_no")]
        self.assertEqual([request["contract_version"] for request in requests], ["model.v2"] * 2)
        self.assertEqual(requests[0]["step"]["tool_exposure_ref"], requests[1]["step"]["tool_exposure_ref"])

    async def test_generic_requires_both_trusted_checks_even_for_empty_exposure(self):
        for changes in ({"tool_check": None}, {"provider_check": None}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.make_gateway(**changes)
        empty = self.expose(tools=())
        prepared = self.build(empty, assembly_id="empty_context")
        registered = self.register_context(prepared)
        request = self.request_for(prepared, registered)
        with self.db.transaction() as tx:
            before = self.tool_checks
            self.gateway._check_tools(tx, request, self.service.configuration(self.run["id"]))
            self.assertEqual(self.tool_checks, before + 1)

    async def test_protocol_role_exposure_and_catalog_substitution_reject(self):
        for field, value in (("contract_version", "modules.v2"), ("role", "reporter"),
                             ("tool_exposure_digest", "a" * 64)):
            request = {**deepcopy(self.request), field: value}
            with self.subTest(field=field), self.assertRaises((AdmissionDenied, ContractError)):
                self.register(request)
        request = deepcopy(self.request)
        request["tool_catalog"]["version"] += 1
        with self.assertRaises((AdmissionDenied, ContractError, IdempotencyConflict)):
            self.register(request)

    async def test_cancelled_generic_attempt_retains_scope_and_drains_provider(self):
        self.block = True
        task = asyncio.create_task(self.gateway.request_once(self.identity, self.step))
        transport = await self.wait_transport()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(await self.gateway.drain())
        self.assertTrue(transport.closed)
        with self.db.snapshot() as db:
            row = db.execute("SELECT result,local_retirement_ref FROM model_attempts").fetchone()
        result = loads(row["result"])
        self.assertEqual(result["contract_version"], "model.v2")
        self.assertEqual(result["tool_exposure_ref"], self.request["tool_exposure_ref"])
        self.assertEqual(result["status"], "cancelled")
        self.assertIsNotNone(row["local_retirement_ref"])
        self.assertEqual(self.gateway.budget(self.run["id"])["reserved"]["tokens"], 0)

    async def test_generic_gateway_rejects_legacy_stored_step_before_source_callback(self):
        bundle = loads(self.prepared_context.input_bytes)
        for key in ("contract_version", "role", "tool_catalog", "tool_exposure_ref", "tool_exposure_digest"):
            bundle.pop(key)
        record = self.store.publish_raw(self.run["id"], canonical_bytes(bundle))
        with self.db.transaction() as tx:
            SqliteArtifactRegistry(self.db).register(tx, record, kind="model", created_at=self.now.isoformat())
            tx.commit()
        request = {key: deepcopy(value) for key, value in self.request.items()
                   if key not in ("contract_version", "role", "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")}
        request.update(model_step_id="legacy_step", input_ref=asdict(record.reference), input_hash=record.reference.sha256, tools=[])
        # Source authority is intentionally irrelevant to this isolated protocol boundary.
        old = self.make_gateway(protocol=ModelProtocol.FROZEN_V2, source_check=lambda tx, basis, now: None)
        step = old.register_step(self.identity, "legacy_request", request, role="actor",
            expected_output_schema=role_output_schema("actor"), basis=self.basis, input_token_bound=100, counter_version="test")
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_PROTOCOL_MISMATCH"):
            await self.gateway.request_once(self.identity, step)
        with self.db.transaction() as tx:
            row = tx.execute("SELECT * FROM model_steps WHERE id='legacy_step'").fetchone()
            with self.assertRaisesRegex(AdmissionDenied, "MODEL_PROTOCOL_MISMATCH"):
                self.gateway._current(tx, self.identity, row, starting=False)
        self.assertEqual(self.providers, [])

    async def test_actual_paired_dispatch_sdk_transport_and_registered_spec(self):
        calls = []

        async def registered(record):
            with self.db.transaction() as tx:
                SqliteArtifactRegistry(self.db).register(tx, record, kind="model", created_at=self.now.isoformat())
                tx.commit()

        def artifacts(spec):
            self.assertEqual(spec.content, self.dispatches[self.prepared_context.assembly_sha256].content)
            return RunModelArtifacts(self.run["id"], reader=self.store, writer=self.store, register=registered)

        async def reply(request):
            calls.append(loads(request.content))
            body = deepcopy(RESPONSES["openai"])
            body["output"][1]["name"] = "read_workspace"
            return httpx.Response(200, json=body)

        dispatch = GenericModelDispatch(self.sources, artifacts_factory=artifacts,
            credentials_factory=lambda spec: Credentials(),
            http_transport_factory=lambda spec: httpx.MockTransport(reply))
        self.gateway = self.make_gateway(provider_factory=dispatch.factory, provider_check=dispatch.check)
        outcome = await self.gateway.request_once(self.identity, self.step)
        self.assertEqual(outcome.kind, "accepted")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["max_output_tokens"], 100)
        self.assertFalse(calls[0].get("stream", False))
        self.assertEqual(calls[0]["tools"][0]["name"], "read_workspace")
        self.assertTrue(await self.gateway.drain())

    async def test_cancelled_paired_measurement_retains_gateway_attempt_until_join(self):
        loop, loop_thread = asyncio.get_running_loop(), threading.get_ident()
        entered, release = asyncio.Event(), threading.Event()
        credentials = Credentials()
        transport = ObservedHttp(lambda: self.fail("Cancelled measurement must not send"))

        async def registered(record):
            self.fail("Cancelled measurement must not publish output")

        artifacts = RunModelArtifacts(self.run["id"], reader=self.store, writer=self.store, register=registered)
        dispatch = GenericModelDispatch(self.sources, artifacts_factory=lambda _: artifacts,
            credentials_factory=lambda _: credentials, http_transport_factory=lambda _: transport)
        self.gateway = self.make_gateway(provider_factory=dispatch.factory, provider_check=dispatch.check)

        def measured(*args, **kwargs):
            result = measure_dispatch(*args, **kwargs)
            if threading.get_ident() != loop_thread:
                loop.call_soon_threadsafe(entered.set)
                if not release.wait(5):
                    raise AssertionError("Measurement was not released")
            return result

        with patch("devflow.runtime.model_dispatch.measure_dispatch", measured):
            task = asyncio.create_task(self.gateway.request_once(self.identity, self.step))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_MODEL_BUSY"):
                    self.gateway.capture_idle()
                with self.db.snapshot() as reader:
                    row = reader.execute("SELECT result,local_retirement_ref FROM model_attempts").fetchone()
                    self.assertEqual(tuple(row), (None, None))
                self.assertGreater(self.gateway.budget(self.run["id"])["reserved"]["tokens"], 0)
                self.assertEqual((transport.closes, credentials.bindings), (0, []))
            finally:
                release.set()
                await asyncio.gather(task, return_exceptions=True)
                self.assertTrue(await self.gateway.drain())

        self.gateway.capture_idle()
        with self.db.snapshot() as reader:
            row = reader.execute("SELECT result,local_retirement_ref FROM model_attempts").fetchone()
        self.assertEqual(loads(row["result"])["status"], "cancelled")
        self.assertIsNotNone(row["local_retirement_ref"])
        self.assertEqual(self.gateway.budget(self.run["id"])["reserved"]["tokens"], 0)
        self.assertEqual((transport.requests, transport.closes, credentials.bindings), ([], 1, []))

    async def test_timed_out_measurement_retains_original_reason_after_late_cleanup(self):
        await self.assert_timed_out_measurement_cleanup()

    async def test_unknown_write_failure_retains_original_measurement_worker(self):
        await self.assert_timed_out_measurement_cleanup(fail_unknown=True)

    async def assert_timed_out_measurement_cleanup(self, *, fail_unknown=False):
        loop, loop_thread = asyncio.get_running_loop(), threading.get_ident()
        entered, release = asyncio.Event(), threading.Event()
        credentials = Credentials()
        transport = ObservedHttp(lambda: self.fail("Timed out measurement must not send"))

        async def registered(record):
            self.fail("Timed out measurement must not publish output")

        artifacts = RunModelArtifacts(self.run["id"], reader=self.store, writer=self.store, register=registered)
        dispatch = GenericModelDispatch(self.sources, artifacts_factory=lambda _: artifacts,
            credentials_factory=lambda _: credentials, http_transport_factory=lambda _: transport)
        self.gateway = self.make_gateway(provider_factory=dispatch.factory, provider_check=dispatch.check)
        self.assertEqual(self.gateway._timeout, 5)

        def measured(*args, **kwargs):
            result = measure_dispatch(*args, **kwargs)
            if threading.get_ident() != loop_thread:
                loop.call_soon_threadsafe(entered.set)
                if not release.wait(20):
                    raise AssertionError("Measurement was not released")
            return result

        if fail_unknown:
            with self.db.transaction() as tx:
                tx.execute("CREATE TRIGGER refuse_model_unknown BEFORE UPDATE OF status ON model_attempts "
                           "WHEN NEW.status='unknown' BEGIN SELECT RAISE(ABORT,'original unknown write failed'); END")
                tx.commit()
        baseline = set(asyncio.all_tasks())
        with patch("devflow.runtime.model_dispatch.measure_dispatch", measured):
            task = asyncio.create_task(self.gateway.request_once(self.identity, self.step))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                if fail_unknown:
                    with self.assertRaisesRegex(sqlite3.IntegrityError, "original unknown write failed"):
                        await asyncio.wait_for(asyncio.shield(task), 15)
                    self.assertEqual(self.health.snapshot().status, "storage_fault")
                    self.assertEqual(self.health.snapshot().reason_code, "MODEL_ATTEMPT_STATE_STORAGE_FAILED")
                else:
                    outcome = await asyncio.wait_for(asyncio.shield(task), 15)
                    self.assertEqual(outcome.error_code, "MODEL_RETIREMENT_UNVERIFIED")
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_MODEL_BUSY"):
                    self.gateway.capture_idle()
                self.assertFalse(await self.gateway.drain(timeout=0.01))
                with self.db.snapshot() as reader:
                    row = reader.execute("SELECT status,result,local_retirement_ref,request FROM model_attempts").fetchone()
                    self.assertEqual(tuple(row)[:3], ("requesting" if fail_unknown else "unknown", None, None))
                    self.assertEqual(loads(row["request"])["step"]["timeout_seconds"], 5)
                reserved = self.gateway.budget(self.run["id"])["reserved"]["tokens"]
                self.assertGreater(reserved, 0)
                self.assertEqual((transport.closes, credentials.bindings), (0, []))
                self.assertEqual((await self.gateway.request_once(self.identity, self.step)).error_code,
                                 "MODEL_ATTEMPT_UNSETTLED")
            finally:
                if fail_unknown:
                    with self.db.transaction() as tx:
                        tx.execute("DROP TRIGGER refuse_model_unknown")
                        tx.commit()
                release.set()
                await asyncio.gather(*(pending for pending in asyncio.all_tasks() if pending not in baseline),
                                     return_exceptions=True)
                self.assertTrue(await self.gateway.drain())

        self.gateway.capture_idle()
        with self.db.snapshot() as reader:
            row = reader.execute("SELECT status,result,error_code,local_retirement_ref,retry_ref,charged_tokens "
                                 "FROM model_attempts").fetchone()
            step = reader.execute("SELECT status,accepted_attempt_id FROM model_steps").fetchone()
            self.assertEqual(reader.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 1)
            self.assertEqual(reader.execute("SELECT count(*) FROM model_retirements").fetchone()[0], 1)
        result = loads(row["result"])
        self.assertEqual((row["status"], row["error_code"], result["status"], result["error_code"]),
                         ("unknown", "MODEL_TIMEOUT", "unknown", "MODEL_TIMEOUT"))
        self.assertIsNotNone(row["local_retirement_ref"])
        self.assertIsNone(row["retry_ref"])
        self.assertEqual(tuple(step), ("superseded" if fail_unknown else "failed", None))
        budget = self.gateway.budget(self.run["id"])
        self.assertEqual((budget["reserved"]["tokens"], budget["consumed"]["tokens"], row["charged_tokens"]),
                         (0, reserved, reserved))
        self.assertEqual((transport.requests, transport.closes, credentials.bindings), ([], 1, []))

    async def test_generic_step_cannot_reference_legacy_input_artifact(self):
        bundle = loads(self.prepared_context.input_bytes)
        for key in ("contract_version", "role", "tool_catalog", "tool_exposure_ref", "tool_exposure_digest"):
            bundle.pop(key)
        record = self.store.publish_raw(self.run["id"], canonical_bytes(bundle))
        with self.db.transaction() as tx:
            SqliteArtifactRegistry(self.db).register(tx, record, kind="model", created_at=self.now.isoformat())
            tx.commit()
        request = {**self.request, "input_ref": asdict(record.reference), "input_hash": record.reference.sha256}
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_PROTOCOL_MISMATCH"):
            self.register(request)
