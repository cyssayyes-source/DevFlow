"""SQLite attempt races and artifact-backed model responses, without network calls."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import sqlite3
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
import threading

from devflow.agent.decisions import DecisionBasis
from devflow.agent.role_output import bind_role_output, prepare_role_output, role_output_schema
from devflow.context.builder import DeterministicContextBuilder, freeze_tool_exposure, verify_source_guard
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.models import ModelGateway, _ROLE_SCHEMAS
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.context import CapacityPolicy, ContextUnit, InputMeasurement, SourceGuard, SourceVersion
from devflow.runtime.ports.control import PauseCommand
from devflow.runtime.ports.model import ProviderCancelled
from devflow.application.common.errors import IdempotencyConflict
from tests.runtime.support import RuntimeFixture


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def wrapper(role="user", content="Inspect README"):
    return {"message": {"role": role, "content": content, "tool_calls": [], "tool_call_id": None,
                        "tool_outcome": None},
            "provenance": {"source_model_step_id": None, "source_attempt_id": None, "source_input_entry_id": None,
                           "based_input_seq": None, "context_revision": None, "usage_class": "process",
                           "superseded_reason": None}, "continuation_ref": None}


class Provider:
    def __init__(self, owner):
        self.owner = owner
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.close_release = asyncio.Event()
        self.close_release.set()
        self.closed = False
        self.calls = []

    async def request(self, request):
        self.calls.append(deepcopy(request))
        # Another write transaction can commit during the request.
        with self.owner.db.transaction() as tx:
            tx.execute("SELECT 1")
            tx.commit()
        self.entered.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            result = self.owner.gateway._fallback(request, "MODEL_CANCELLED", cancelled=True)
            result["usage"] = {"input_tokens": 20, "output_tokens": 2, "cached_input_tokens": 5,
                               "measurement_quality": "measured"}
            raise ProviderCancelled(result)
        if self.owner.error is not None:
            return self.owner.gateway._fallback(request, self.owner.error)
        provenance = {"source_model_step_id": request["step"]["model_step_id"],
                      "source_attempt_id": request["attempt_id"], "source_input_entry_id": None,
                      "based_input_seq": request["step"]["context"]["based_input_seq"],
                      "context_revision": request["step"]["context"]["context_revision"],
                      "usage_class": "process", "superseded_reason": None}
        message = wrapper("assistant", content=self.owner.response_text)
        message["provenance"] = provenance
        output = {"schema_version": 2, "context": request["step"]["context"],
                  "model_profile": request["step"]["model_profile"],
                  "model_step_id": request["step"]["model_step_id"], "attempt_id": request["attempt_id"],
                  "message": message, "finish_reason": "stop"}
        reference = self.owner.publish(encoded(output))
        result = self.owner.gateway._fallback(request, "PLACEHOLDER")
        result.update(status="completed", response_complete=True, response_ref=reference,
                      finish_reason="stop", error_code=None, usage=deepcopy(self.owner.usage))
        if self.owner.corrupt_result:
            result["attempt_no"] += 1
        return result

    async def aclose(self):
        await self.close_release.wait()
        self.closed = True


class ModelGatewayTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_runtime()
        self.run = self.new_run()
        self.identity = self.scheduler.schedule(self.run["id"])
        self.now = datetime.now(timezone.utc)
        self.providers = []
        self.release_immediately = True
        self.error = None
        self.corrupt_result = False
        self.response_text = "A complete response"
        self.sources_valid = True
        self.checkpoint_present = True
        self.usage = {"input_tokens": 20, "output_tokens": 7, "cached_input_tokens": 8,
                      "measurement_quality": "measured"}

        def source_check(tx, basis, now):
            tx.execute("SELECT 1")
            if not self.sources_valid:
                raise AdmissionDenied("SOURCE_EXPIRED")

        async def checkpoint_check(identity, prepared):
            if not self.checkpoint_present:
                raise AdmissionDenied("MODEL_CHECKPOINT_NOT_PREPARED")

        self.source_check, self.checkpoint_check = source_check, checkpoint_check
        self.gateway = self.make_gateway()
        self.prepared = self.prepare("step")

    def make_gateway(self):
        return ModelGateway(self.db, self.scheduler, self.store, self.factory,
                            source_check=self.source_check, checkpoint_check=self.checkpoint_check,
                            clock=lambda: self.now, jitter=lambda: 0, retirement_timeout=0.05)

    def factory(self, request):
        provider = Provider(self)
        if self.release_immediately:
            provider.release.set()
        self.providers.append(provider)
        return provider

    def publish(self, content):
        record = self.store.publish_raw(self.run["id"], content)
        with self.db.transaction() as tx:
            SqliteArtifactRegistry(self.db).register(tx, record, kind="model", created_at=self.now.isoformat())
            tx.commit()
        return asdict(record.reference)

    def prepare(self, identifier, timeout=5):
        context = {"run_id": self.run["id"], "workspace_id": self.run["workspace_id"],
                   "execution_epoch": self.identity.execution_epoch, "based_input_seq": 0, "context_revision": 0}
        profile = {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1",
                   "config_version": 1, "adapter_version": "test", "capability_version": "test"}
        bundle = {"schema_version": 2, "context": context, "model_profile": profile, "messages": [wrapper()]}
        reference = self.publish(encoded(bundle))
        guard = SourceGuard("assembly", hashlib.sha256(encoded(context)).hexdigest(), hashlib.sha256(b"[]").hexdigest(), "a" * 64, ())
        basis = DecisionBasis(self.run["id"], self.identity.execution_epoch, 0, 0, guard, "b" * 64)
        request = {"context": context, "model_step_id": identifier, "expected_step_version": 1,
                   "input_ref": reference, "input_hash": reference["sha256"], "model_profile": profile,
                   "max_output_tokens": 100, "timeout_seconds": timeout, "tools": []}
        self.request, self.basis = request, basis
        return self.gateway.register_step(self.identity, "request_" + identifier, request, role="actor",
                                          expected_output_schema=role_output_schema("actor"), basis=basis,
                                          input_token_bound=50, counter_version="bytes-v1")

    async def wait_provider(self, count=1):
        for _ in range(100):
            if len(self.providers) >= count:
                await asyncio.wait_for(self.providers[-1].entered.wait(), timeout=2)
                return self.providers[-1]
            await asyncio.sleep(0.001)
        self.fail("Provider did not start")

    async def test_completed_response_reused_after_restart_without_second_request(self):
        outcome = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(outcome.kind, "accepted")
        self.assertTrue(self.providers[0].closed)
        self.gateway = self.make_gateway()
        self.assertEqual(await self.gateway.request_once(self.identity, self.prepared), outcome)
        self.assertEqual(len(self.providers), 1)
        budget = self.gateway.budget(self.run["id"])
        self.assertEqual(budget["consumed"]["tokens"], 27)
        self.assertEqual(budget["reserved"]["tokens"], 0)
        role, expected, source = self.gateway.decision_source(self.identity, outcome)
        self.assertEqual((role, expected, source.attempt_id), ("actor", role_output_schema("actor"), outcome.attempt_id))

    async def test_duplicate_concurrent_request_has_one_actual_attempt(self):
        self.release_immediately = False
        first = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        provider = await self.wait_provider()
        second = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(second.error_code, "MODEL_ATTEMPT_UNSETTLED")
        provider.release.set()
        self.assertEqual((await first).kind, "accepted")
        self.assertEqual(len(provider.calls), 1)

    async def test_full_response_missing_usage_consumes_conservative_bound_without_retry(self):
        self.usage = {"input_tokens": None, "output_tokens": None, "cached_input_tokens": None,
                      "measurement_quality": "unknown"}
        result = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(result.kind, "accepted")
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 150)
        self.assertEqual(await self.gateway.request_once(self.identity, self.prepared), result)

    async def test_usage_revision_is_delta_and_idempotent_even_after_run_terminal(self):
        self.usage["measurement_quality"] = "unknown"
        result = await self.gateway.request_once(self.identity, self.prepared)
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET status='cancelled',finished_at=? WHERE id=?", (self.now.isoformat(), self.run["id"]))
            tx.commit()
        usage = {"input_tokens": 30, "output_tokens": 4, "cached_input_tokens": 10, "measurement_quality": "measured"}
        for _ in range(2):
            self.gateway.record_usage(result.attempt_id, "bill", revision=2, usage=usage)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 34)
        with self.assertRaises(IdempotencyConflict):
            self.gateway.record_usage(result.attempt_id, "bill", revision=2, usage={**usage, "output_tokens": 7})
        self.assertEqual((await self.gateway.request_once(self.identity, self.prepared)).kind, "stale")

    async def test_pause_after_reservation_allows_settlement_but_blocks_new_attempt(self):
        self.release_immediately = False
        task = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        provider = await self.wait_provider()
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause", "pause"))
        provider.release.set()
        self.assertEqual((await task).kind, "accepted")
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            self.prepare("other")

    async def test_new_input_preserves_fee_but_never_adopts_old_response(self):
        self.release_immediately = False
        task = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        provider = await self.wait_provider()
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET received_input_seq=1 WHERE id=?", (self.run["id"],))
            tx.commit()
        provider.release.set()
        self.assertEqual((await task).kind, "stale")
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 27)
        with self.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])

    async def test_retry_wait_persists_retirement_backoff_and_original_input(self):
        self.error = "MODEL_RATE_LIMITED"
        first = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(first.kind, "retry_wait")
        self.assertEqual(await self.gateway.request_once(self.identity, self.prepared), first)
        self.assertEqual(len(self.providers), 1)
        self.assertFalse(self.gateway.retry_ready(self.identity, self.prepared, first))
        self.now += timedelta(seconds=1)
        self.assertTrue(self.gateway.retry_ready(self.identity, self.prepared, first))
        self.error = None
        second = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(second.kind, "accepted")
        self.assertEqual([p.calls[0]["attempt_no"] for p in self.providers], [1, 2])
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 177)
        self.assertEqual(self.providers[0].calls[0]["step"]["input_ref"], self.providers[1].calls[0]["step"]["input_ref"])

    async def test_prepared_step_requires_actual_checkpoint_and_sources(self):
        self.checkpoint_present = False
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_CHECKPOINT_NOT_PREPARED"):
            await self.gateway.request_once(self.identity, self.prepared)
        self.checkpoint_present = True
        self.sources_valid = False
        with self.assertRaisesRegex(AdmissionDenied, "SOURCE_EXPIRED"):
            await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(self.providers, [])

    async def test_incomplete_stream_retries_original_input_after_retirement_and_backoff(self):
        self.error = "MODEL_STREAM_INCOMPLETE"
        first = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(first.kind, "retry_wait")
        self.assertEqual(first.error_code, self.error)
        self.assertTrue(self.providers[0].closed)
        with self.db.snapshot() as connection:
            attempt = connection.execute("SELECT * FROM model_attempts").fetchone()
            # This fixture uses the conservative fallback; the SDK consumer
            # separately checks a failed partial artifact with real stream bytes.
            self.assertEqual(attempt["status"], "unknown")
            self.assertIsNotNone(attempt["local_retirement_ref"])
            self.assertIsNone(connection.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])
        self.gateway = self.make_gateway()
        self.assertEqual(await self.gateway.request_once(self.identity, self.prepared), first)
        self.assertFalse(self.gateway.retry_ready(self.identity, self.prepared, first))
        self.assertEqual(len(self.providers), 1)
        self.now += timedelta(seconds=1)
        self.error = None
        self.assertTrue(self.gateway.retry_ready(self.identity, self.prepared, first))
        self.assertEqual((await self.gateway.request_once(self.identity, self.prepared)).kind, "accepted")
        self.assertEqual([p.calls[0]["attempt_no"] for p in self.providers], [1, 2])
        first_step, second_step = (p.calls[0]["step"].copy() for p in self.providers)
        self.assertEqual((first_step.pop("expected_step_version"), second_step.pop("expected_step_version")), (1, 3))
        self.assertEqual(first_step, second_step)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 177)

    async def test_cancelled_request_keeps_partial_usage_and_waits_for_provider_close(self):
        self.release_immediately = False
        task = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        provider = await self.wait_provider()
        provider.close_release.clear()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(await self.gateway.drain(timeout=0.01))
        self.assertEqual((await self.gateway.request_once(self.identity, self.prepared)).error_code, "MODEL_ATTEMPT_UNSETTLED")
        provider.close_release.set()
        self.assertTrue(await self.gateway.drain(timeout=2))
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 22)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM model_retirements").fetchone()[0], 1)

    async def test_unknown_retains_budget_until_late_actual_cleanup(self):
        self.release_immediately = False
        task = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        provider = await self.wait_provider()
        provider.close_release.clear()
        provider.release.set()
        result = await task
        self.assertEqual(result.error_code, "MODEL_RETIREMENT_UNVERIFIED")
        self.assertEqual(self.gateway.budget(self.run["id"])["reserved"]["tokens"], 150)
        provider.close_release.set()
        self.assertTrue(await self.gateway.drain(timeout=2))
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM model_attempts").fetchone()
            self.assertEqual(row["status"], "unknown")
            self.assertIsNotNone(row["local_retirement_ref"])
            self.assertIsNone(connection.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])

    async def test_crash_after_reservation_never_sends_again(self):
        reservation = self.gateway._reserve(self.identity, self.prepared)
        self.gateway = self.make_gateway()
        outcome = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(outcome.attempt_id, reservation["attempt_id"])
        self.assertEqual(outcome.error_code, "MODEL_ATTEMPT_UNSETTLED")
        self.assertEqual(self.providers, [])
        self.assertEqual(self.gateway.budget(self.run["id"])["reserved"]["tokens"], 150)

    async def test_corrupt_result_is_not_adopted_and_preserves_upper_bound(self):
        self.corrupt_result = True
        result = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(result.kind, "fault")
        self.assertEqual(result.error_code, "MODEL_RESULT_INVALID")
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 150)

    async def test_stale_epoch_and_changed_profile_cannot_create_request(self):
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_IDENTITY_CONFLICT"):
            await self.gateway.request_once(replace(self.identity, execution_epoch=2), self.prepared)
        with self.db.transaction() as tx:
            tx.execute("UPDATE provider_configuration_heads SET revoked_at=? WHERE config_id='provider'", (self.now.isoformat(),))
            tx.commit()
        with self.assertRaisesRegex(AdmissionDenied, "PROVIDER_BINDING_REVOKED"):
            await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(self.providers, [])

    async def test_repeated_preparation_reuses_exact_identity_and_rejects_changed_role(self):
        kwargs = {"expected_output_schema": role_output_schema("actor"), "basis": self.basis, "input_token_bound": 50,
                  "counter_version": "bytes-v1"}
        self.assertEqual(self.gateway.register_step(self.identity, "request_step", self.request, role="actor", **kwargs), self.prepared)
        kwargs["expected_output_schema"] = role_output_schema("planner")
        with self.assertRaises(IdempotencyConflict):
            self.gateway.register_step(self.identity, "request_step", self.request, role="planner", **kwargs)

    async def test_two_prepared_steps_racing_cannot_overallocate_one_run(self):
        second = self.prepare("other")
        barrier = threading.Barrier(2)

        def reserve(step):
            barrier.wait(timeout=5)
            try:
                return self.gateway._reserve(self.identity, step)
            except AdmissionDenied as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(reserve, (self.prepared, second)))
        self.assertEqual(results.count("MODEL_ATTEMPT_UNSETTLED"), 1)
        self.assertEqual(self.gateway.budget(self.run["id"])["reserved"]["tokens"], 150)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["model_attempts"], 1)

    async def test_unknown_existing_consumption_blocks_new_budget(self):
        with self.db.transaction() as tx:
            tx.execute("UPDATE budget_accounts SET consumed_tokens=9900 WHERE run_id=?", (self.run["id"],))
            tx.commit()
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_BUDGET_EXHAUSTED"):
            await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(self.providers, [])
        self.assertEqual(self.gateway.budget(self.run["id"])["reserved"]["tokens"], 0)

    async def test_nonretryable_failure_is_never_retried(self):
        self.error = "MODEL_AUTHENTICATION_ERROR"
        result = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(result.kind, "fault")
        self.now += timedelta(seconds=30)
        result = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(result.kind, "fault")
        self.assertEqual(len(self.providers), 1)

    async def test_source_expiry_without_context_revision_change_blocks_adoption(self):
        self.release_immediately = False
        task = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        provider = await self.wait_provider()
        self.sources_valid = False
        provider.release.set()
        self.assertEqual((await task).kind, "stale")
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 27)

    async def test_unrelated_run_artifact_cannot_be_registered_as_input(self):
        another = self.new_run("third")
        record = self.store.publish_raw(another["id"], encoded({"secret": "other-run"}))
        with self.db.transaction() as tx:
            SqliteArtifactRegistry(self.db).register(tx, record, kind="model", created_at=self.now.isoformat())
            tx.commit()
        request = deepcopy(self.request)
        request.update(model_step_id="foreign", input_ref=asdict(record.reference), input_hash=record.reference.sha256)
        with self.assertRaises(Exception):
            self.gateway.register_step(self.identity, "foreign", request, role="actor", expected_output_schema=role_output_schema("actor"),
                                       basis=self.basis, input_token_bound=50, counter_version="bytes-v1")
        with self.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM model_steps WHERE id='foreign'").fetchone())

    async def test_timeout_retries_only_after_joined_local_disposal(self):
        prepared = self.prepare("timeout", timeout=1)
        self.release_immediately = False
        result = await self.gateway.request_once(self.identity, prepared)
        self.assertEqual(result.kind, "retry_wait")
        self.assertEqual(result.error_code, "MODEL_TIMEOUT")
        self.assertTrue(self.providers[0].closed)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 22)

    async def test_late_timeout_keeps_original_reason_and_partial_usage(self):
        await self.assert_late_cleanup_reason("timeout")

    async def test_late_request_failure_is_not_classified_as_cancellation(self):
        await self.assert_late_cleanup_reason("failure")

    async def test_late_cancellation_keeps_original_reason_and_partial_usage(self):
        await self.assert_late_cleanup_reason("cancelled")

    async def assert_late_cleanup_reason(self, cause):
        prepared = self.prepare("late_" + cause, timeout=1 if cause == "timeout" else 5)
        self.release_immediately = False
        original_factory = self.gateway._factory

        def factory(request):
            provider = original_factory(request)
            provider.close_release.clear()
            if cause == "failure":
                async def fail_request(value):
                    provider.calls.append(deepcopy(value))
                    provider.entered.set()
                    raise RuntimeError("Original request failed")
                provider.request = fail_request
            return provider

        provider = None
        with patch.object(self.gateway, "_factory", factory):
            task = asyncio.create_task(self.gateway.request_once(self.identity, prepared))
            try:
                provider = await self.wait_provider()
                runner, = tuple(self.gateway._tasks)
                if cause == "cancelled":
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                outcome = await asyncio.wait_for(asyncio.shield(runner), 5)
                self.assertEqual(outcome.error_code, "MODEL_RETIREMENT_UNVERIFIED")
                self.assertFalse(provider.closed)
                self.assertFalse(await self.gateway.drain(timeout=0.01))
                self.assertEqual(self.gateway.budget(self.run["id"])["reserved"]["tokens"], 150)
                with self.db.snapshot() as reader:
                    row = reader.execute("SELECT status,result,local_retirement_ref FROM model_attempts").fetchone()
                    self.assertEqual(tuple(row), ("unknown", None, None))
            finally:
                if provider is not None:
                    provider.close_release.set()
                    provider.release.set()
                await asyncio.gather(task, return_exceptions=True)
                self.assertTrue(await self.gateway.drain(timeout=2))

        expected_code = {"timeout": "MODEL_TIMEOUT", "failure": "MODEL_REQUEST_FAILED", "cancelled": "MODEL_CANCELLED"}[cause]
        expected_charge = 150 if cause == "failure" else 22
        with self.db.snapshot() as reader:
            row = reader.execute("SELECT status,result,error_code,local_retirement_ref,retry_ref,charged_tokens FROM model_attempts").fetchone()
            self.assertEqual(reader.execute("SELECT count(*) FROM model_retirements").fetchone()[0], 1)
            step = reader.execute("SELECT status,accepted_attempt_id FROM model_steps WHERE id=?",
                                  (prepared.model_step_id,)).fetchone()
        result = json.loads(row["result"])
        self.assertEqual((row["status"], row["error_code"], result["error_code"]), ("unknown", expected_code, expected_code))
        self.assertEqual(result["status"], "cancelled" if cause == "cancelled" else "unknown")
        self.assertIsNotNone(row["local_retirement_ref"])
        self.assertIsNone(row["retry_ref"])
        self.assertEqual(tuple(step), ("failed", None))
        self.assertTrue(provider.closed)
        budget = self.gateway.budget(self.run["id"])
        self.assertEqual((row["charged_tokens"], budget["consumed"]["tokens"], budget["reserved"]["tokens"]),
                         (expected_charge, expected_charge, 0))

    async def test_close_failure_retains_reservation_and_prevents_retry(self):
        original_factory = self.gateway._factory

        def factory(request):
            provider = original_factory(request)

            async def fail_close():
                raise RuntimeError("close failure")

            provider.aclose = fail_close
            return provider

        self.gateway._factory = factory
        result = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(result.error_code, "MODEL_RETIREMENT_UNVERIFIED")
        self.assertEqual(self.gateway.budget(self.run["id"])["reserved"]["tokens"], 150)
        self.assertEqual((await self.gateway.request_once(self.identity, self.prepared)).error_code, "MODEL_ATTEMPT_UNSETTLED")
        self.assertFalse(await self.gateway.drain())

    async def test_send_coordination_allows_prior_pause_and_guidance_but_fences_cancel(self):
        reservation = self.gateway._reserve(self.identity, self.prepared)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause", "pause"))
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET received_input_seq=1 WHERE id=?", (self.run["id"],))
            tx.commit()
        self.gateway._send(self.identity, reservation)
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET cancel_requested_at=? WHERE id=?", (self.now.isoformat(), self.run["id"]))
            tx.commit()
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_SEND_FENCED"):
            self.gateway._send(self.identity, reservation)

    async def test_tools_require_trusted_exact_catalog_mapping(self):
        request = deepcopy(self.request)
        request.update(model_step_id="tool_step", tools=[{"name": "read_file", "version": 1}])
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_TOOL_CATALOG_BINDING_REQUIRED"):
            self.gateway.register_step(self.identity, "tool_step", request, role="actor", expected_output_schema=role_output_schema("actor"),
                                       basis=self.basis, input_token_bound=50, counter_version="bytes-v1")
        with self.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM model_steps WHERE id='tool_step'").fetchone())

    async def test_counter_uses_context_measurement_version_constraint(self):
        version = "utf8-request.v1:policy.v1:" + "a" * 64
        request = {**self.request, "model_step_id": "measured_step"}
        prepared = self.gateway.register_step(self.identity, "measured_step", request, role="actor",
            expected_output_schema=role_output_schema("actor"), basis=self.basis,
            input_token_bound=50, counter_version=version)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT counter_version FROM model_steps WHERE id=?",
                             (prepared.model_step_id,)).fetchone()[0], version)
        for invalid in ("", " ", "x" * 257, None, 1):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.gateway.register_step(self.identity, "invalid_counter", request, role="actor",
                    expected_output_schema=role_output_schema("actor"), basis=self.basis,
                    input_token_bound=50, counter_version=invalid)

    async def test_superseded_adopted_result_retains_history_without_authority(self):
        result = await self.gateway.request_once(self.identity, self.prepared)
        with self.db.transaction() as tx:
            tx.execute("UPDATE model_steps SET status='superseded' WHERE id=?", (self.prepared.model_step_id,))
            tx.commit()
        self.assertEqual((await self.gateway.request_once(self.identity, self.prepared)).kind, "stale")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0], result.attempt_id)

    async def test_context_guard_rejects_substitution_of_whole_input_hash(self):
        guard = replace(self.basis.sources, context_sha256=self.request["input_hash"])
        self.assertNotEqual(guard.context_sha256, self.basis.sources.context_sha256)
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_CONTEXT_BINDING_MISMATCH"):
            self.gateway.register_step(self.identity, "wrong_guard", self.request, role="actor",
                                       expected_output_schema=role_output_schema("actor"),
                                       basis=replace(self.basis, sources=guard), input_token_bound=50,
                                       counter_version="bytes-v1")

    async def test_input_hash_cannot_be_replaced_with_context_guard_hash(self):
        request = {**self.request, "input_hash": self.basis.sources.context_sha256}
        with self.assertRaises(ValueError):
            self.gateway.register_step(self.identity, "wrong_input", request, role="actor",
                                       expected_output_schema=role_output_schema("actor"), basis=self.basis,
                                       input_token_bound=50, counter_version="bytes-v1")

    async def test_expected_output_schema_must_match_runtime_fixed_role(self):
        for role, expected in _ROLE_SCHEMAS.items():
            self.assertEqual(expected, role_output_schema(role))
        for schema in ("actor-v1", role_output_schema("reporter")):
            with self.subTest(schema=schema), self.assertRaisesRegex(ValueError, "Invalid trusted model preparation"):
                self.gateway.register_step(self.identity, "wrong_schema", self.request, role="actor",
                                           expected_output_schema=schema, basis=self.basis,
                                           input_token_bound=50, counter_version="bytes-v1")

    async def test_real_context_builder_and_role_parser_consume_adopted_source(self):
        class Meter:
            def measure(self, bundle, exposure):
                return InputMeasurement(50, "estimated", "fixture_v1",
                                        hashlib.sha256(encoded(bundle["model_profile"])).hexdigest(),
                                        len(encoded(bundle)) + len(exposure.document_bytes))

        trigger = self.service.input_snapshot(self.run["id"])["trigger_message"]
        source_version = SourceVersion(trigger["id"], self.run["workspace_id"], trigger["version"], 1,
                                       trigger["content_hash"])
        context, profile = self.request["context"], self.request["model_profile"]
        exposure = freeze_tool_exposure(role="actor", catalog=self.catalog,
                                        profile_sha256=hashlib.sha256(encoded(profile)).hexdigest(), entries=())
        unit = ContextUnit("initial", 0, (wrapper(content=trigger["content"]),), (trigger["id"],), True, 100)
        prepared_context = DeterministicContextBuilder(Meter()).build(
            assembly_id="actual_context", context=context, model_profile=profile, role="actor",
            units=(unit,), sources=(source_version,), exposure=exposure,
            capacity=CapacityPolicy(1000, 900, 100, 0), server_now=self.now)
        self.assertNotEqual(prepared_context.source_guard.context_sha256, prepared_context.input_sha256)
        reference = self.publish(prepared_context.input_bytes)
        request = {**self.request, "model_step_id": "real_context", "input_ref": reference,
                   "input_hash": prepared_context.input_sha256}
        basis = replace(self.basis, sources=prepared_context.source_guard)

        def actual_source_check(tx, actual_basis, now):
            row = tx.execute("SELECT * FROM messages WHERE id=?", (trigger["id"],)).fetchone()
            current = SourceVersion(row["id"], self.run["workspace_id"], row["version"], 1, row["content_hash"])
            verify_source_guard(actual_basis.sources, context=context, current_sources=(current,), server_now=now)

        self.gateway._sources = actual_source_check
        step = self.gateway.register_step(self.identity, "real_context", request, role="actor",
                                          expected_output_schema=role_output_schema("actor"), basis=basis,
                                          input_token_bound=prepared_context.measurement.input_tokens,
                                          counter_version="fixture_v1")
        self.response_text = encoded({"kind": "step_candidate", "rationale": "Ready for verification.",
                                      "evidence_ids": []}).decode()
        outcome = await self.gateway.request_once(self.identity, step)
        self.assertEqual(outcome.kind, "accepted")
        role, schema, adopted_source = self.gateway.decision_source(self.identity, outcome)
        response_record = SqliteArtifactRegistry(self.db).get_artifact(outcome.response_ref)
        response_bytes = self.store.read_internal(response_record.reference, run_id=self.run["id"])
        candidate = prepare_role_output(role=role, expected_schema=schema, source=adopted_source,
                                        current_basis=basis, request=self.providers[-1].calls[0],
                                        response_ref=asdict(response_record.reference), response_bytes=response_bytes,
                                        known_evidence_ids=frozenset())
        registered = self.publish(candidate.content)
        decision = bind_role_output(candidate, registered_ref=registered, source=adopted_source)
        self.assertEqual(decision.kind, "step_candidate")
        self.assertEqual(decision.source, adopted_source)

    async def test_settlement_sql_fault_is_broadcast_after_passive_caller_cancellation(self):
        await self._settlement_fault_without_waiter(late_cleanup=False)

    async def test_late_cleanup_sql_fault_is_broadcast_after_original_owner_returns(self):
        await self._settlement_fault_without_waiter(late_cleanup=True)

    async def test_unknown_write_failure_retains_sent_provider_cleanup(self):
        await self.assert_unknown_write_failure_retains_cleanup(sent=True)

    async def test_legacy_provider_rejection_closes_original_before_retirement(self):
        def reject(request, provider):
            raise AdmissionDenied("ORIGINAL_PROVIDER_REJECTED")

        with patch.object(self.gateway, "_provider_check", reject):
            outcome = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(outcome.error_code, "MODEL_SEND_FENCED")
        provider, = self.providers
        self.assertEqual(provider.calls, [])
        self.assertTrue(provider.closed)
        self.assertEqual(self.health.snapshot().status, "healthy")
        budget = self.gateway.budget(self.run["id"])
        self.assertEqual((budget["reserved"]["tokens"], budget["consumed"]["tokens"]), (0, 0))
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM model_retirements").fetchone()[0], 1)

    async def test_unknown_write_failure_retains_unsent_provider_cleanup(self):
        await self.assert_unknown_write_failure_retains_cleanup(sent=False)

    async def test_unknown_write_failure_preserves_existing_fault_reason(self):
        await self.assert_unknown_write_failure_retains_cleanup(sent=False, prior_fault=True)

    async def test_persistent_unknown_write_failure_does_not_retire_closed_provider(self):
        await self.assert_unknown_write_failure_retains_cleanup(sent=True, restore_storage=False)

    async def assert_unknown_write_failure_retains_cleanup(self, *, sent, prior_fault=False, restore_storage=True):
        self.release_immediately = False
        allocated = asyncio.Event()
        original_factory = self.gateway._factory

        def factory(request):
            provider = original_factory(request)
            provider.close_release.clear()
            allocated.set()
            return provider

        def check(request, provider):
            if not sent:
                if prior_fault:
                    self.health.storage_fault("ORIGINAL_STORAGE_FAULT")
                raise AdmissionDenied("ORIGINAL_SEND_REFUSED")

        with self.db.transaction() as tx:
            tx.execute("CREATE TRIGGER refuse_unknown BEFORE UPDATE OF status ON model_attempts "
                       "WHEN NEW.status='unknown' BEGIN SELECT RAISE(ABORT,'original unknown write failed'); END")
            tx.commit()
        baseline = set(asyncio.all_tasks())
        with patch.object(self.gateway, "_factory", factory), patch.object(self.gateway, "_provider_check", check):
            caller = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
            try:
                await asyncio.wait_for(allocated.wait(), 2)
                provider, = self.providers
                if sent:
                    await asyncio.wait_for(provider.entered.wait(), 2)
                    provider.release.set()
                with self.assertRaisesRegex(sqlite3.IntegrityError, "original unknown write failed"):
                    await asyncio.wait_for(asyncio.shield(caller), 5)
                with self.subTest(fact="health"):
                    self.assertEqual(self.health.snapshot().status, "storage_fault")
                    self.assertEqual(self.health.snapshot().reason_code,
                        "ORIGINAL_STORAGE_FAULT" if prior_fault else "MODEL_ATTEMPT_STATE_STORAGE_FAILED")
                with self.subTest(fact="capture"):
                    with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_MODEL_BUSY"):
                        self.gateway.capture_idle()
                self.assertFalse(provider.closed)
                self.assertFalse(await self.gateway.drain(timeout=0.01))
                self.assertEqual(self.gateway.budget(self.run["id"])["reserved"]["tokens"], 150)
                with self.db.snapshot() as reader:
                    row = reader.execute("SELECT status,result,local_retirement_ref FROM model_attempts").fetchone()
                    self.assertEqual(tuple(row), ("requesting" if sent else "reserved", None, None))
            finally:
                if restore_storage:
                    with self.db.transaction() as tx:
                        tx.execute("DROP TRIGGER refuse_unknown")
                        tx.commit()
                for provider in self.providers:
                    provider.release.set()
                    provider.close_release.set()
                cleanup_results = await asyncio.gather(*(task for task in asyncio.all_tasks() if task not in baseline),
                                                       return_exceptions=True)
                if not restore_storage:
                    with self.db.transaction() as tx:
                        tx.execute("DROP TRIGGER refuse_unknown")
                        tx.commit()

        self.assertTrue(self.providers[0].closed)
        if not restore_storage:
            self.assertTrue(any(isinstance(error, sqlite3.IntegrityError) for error in cleanup_results))
            self.assertFalse(await self.gateway.drain())
            self.assertEqual(self.health.snapshot().status, "storage_fault")
            self.assertEqual(self.gateway.budget(self.run["id"])["reserved"]["tokens"], 150)
            with self.db.snapshot() as reader:
                row = reader.execute("SELECT status,result,local_retirement_ref FROM model_attempts").fetchone()
                self.assertEqual(tuple(row), ("requesting", None, None))
                self.assertEqual(reader.execute("SELECT count(*) FROM model_retirements").fetchone()[0], 0)
                self.assertEqual(reader.execute("SELECT count(*) FROM model_usage_evidence").fetchone()[0], 0)
            return
        self.assertTrue(await self.gateway.drain())
        with self.db.snapshot() as reader:
            row = reader.execute("SELECT status,local_retirement_ref,retry_ref,charged_tokens FROM model_attempts").fetchone()
            step = reader.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()
            self.assertEqual(reader.execute("SELECT count(*) FROM model_retirements").fetchone()[0], 1)
        self.assertEqual(row["status"], "unknown")
        self.assertIsNotNone(row["local_retirement_ref"])
        self.assertIsNone(row["retry_ref"])
        self.assertIsNone(step["accepted_attempt_id"])
        self.assertEqual(row["charged_tokens"], 27 if sent else 0)
        self.assertEqual(self.gateway.budget(self.run["id"])["reserved"]["tokens"], 0)

    async def _settlement_fault_without_waiter(self, *, late_cleanup):
        self.release_immediately = False
        caller = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        for _ in range(100):
            if self.providers:
                break
            await asyncio.sleep(0.01)
        provider, = self.providers
        await asyncio.wait_for(provider.entered.wait(), 5)
        provider.close_release.clear()
        original = self.gateway._attempt_limits
        reached = []

        def broken(tx, identity, step, **kwargs):
            value = original(tx, identity, step, **kwargs)
            reached.append(True)
            tx.execute("SELECT * FROM missing_original_model_settlement")
            return value

        with patch.object(self.gateway, "_attempt_limits", side_effect=broken):
            try:
                if late_cleanup:
                    provider.release.set()
                    outcome = await asyncio.wait_for(caller, 5)
                    self.assertEqual(outcome.error_code, "MODEL_RETIREMENT_UNVERIFIED")
                else:
                    caller.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await caller
                    provider.release.set()
                owners = tuple(self.gateway._tasks)
                self.assertTrue(owners)
                self.assertFalse(await self.gateway.drain_run(self.identity, timeout=0.01))
                self.assertEqual(self.health.snapshot().status, "healthy")
            finally:
                provider.close_release.set()
                provider.release.set()
                await asyncio.gather(caller, return_exceptions=True)
                results = await asyncio.gather(*tuple(self.gateway._tasks), return_exceptions=True)
        self.assertTrue(any(isinstance(error, sqlite3.OperationalError) for error in results))
        self.assertEqual(reached, [True])
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(provider.closed)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM model_retirements").fetchone()[0], 0)
            self.assertIsNotNone(connection.execute("SELECT 1 FROM workspace_claims WHERE run_id=?",
                (self.identity.run_id,)).fetchone())
            self.assertGreater(connection.execute("SELECT reserved_tokens FROM budget_accounts WHERE run_id=?",
                (self.identity.run_id,)).fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
