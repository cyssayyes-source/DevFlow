"""Local postcommit harness over the actual graph, runtime and provider SDKs.

Only HTTP is controlled. The observer below is deliberately test wiring; passing
this suite does not establish production bootstrap wiring or a Langfuse target.
"""

import asyncio
from dataclasses import asdict
from datetime import datetime
import inspect
import json
import os
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.human import HumanWaitService
from devflow.application.runs.control import PauseCommand
from devflow.runtime.telemetry import (
    encode_event,
    event_id,
    observation_id,
    offer_committed,
    project_graph_segment,
    project_model_attempt,
    project_run,
    project_tool_call,
    project_wait,
    trace_id,
)
from devflow.tools.validation import canonical_bytes
from tests.integration import test_run_driver as driver_fixture
from tests.integration import test_human_wait as human_fixture
from tests.models.test_owned_graph_stop import CountedTransport
from tests.runtime.test_agent_runtime import AgentRuntimeFixture
from tests.runtime.test_human import HumanFixture


SECRET = "TELEMETRY_PRIVATE_BODY_SENTINEL"


class RecordingSink:
    def __init__(self):
        self.events = []
        self.fail = False
        self.failures = 0

    def offer(self, event):
        if self.fail:
            self.failures += 1
            raise RuntimeError(SECRET)
        self.events.append(event)
        return True


class CommittedCollector:
    """Observe successful owner returns, after their actual commit has finished."""

    def __init__(self, fixture):
        self.fixture = fixture
        self.sink = RecordingSink()
        self.seen = set()
        self.model_segments = {}
        self.tool_segments = {}
        self.errors = []
        self.observations = 0

    def after(self, operation):
        def observe():
            self.observations += 1
            try:
                self.collect()
            except Exception as error:
                self.errors.append(error)

        if inspect.iscoroutinefunction(operation):
            async def committed_async(*args, **kwargs):
                result = await operation(*args, **kwargs)
                observe()
                return result
            return committed_async

        def committed(*args, **kwargs):
            result = operation(*args, **kwargs)
            observe()
            return result
        return committed

    def install(self):
        for owner, name in ((self.fixture.gateway, "_settle"), (self.fixture.gateway, "record_usage"),
                            (self.fixture.tool_gateway, "_finish"), (self.fixture.scheduler, "settle")):
            self.fixture.enterContext(patch.object(owner, name, self.after(getattr(owner, name))))

    def publish(self, event):
        identity = event_id(event)
        if identity not in self.seen:
            self.seen.add(identity)
            offer_committed(self.sink, event)

    def collect(self):
        fixture = self.fixture
        with fixture.db.snapshot() as connection:
            run = dict(connection.execute("SELECT * FROM runs WHERE id=?", (fixture.run["id"],)).fetchone())
            event = connection.execute("SELECT occurred_at FROM run_events WHERE run_id=? ORDER BY seq DESC LIMIT 1",
                (run["id"],)).fetchone()
            segments = [dict(row) for row in connection.execute(
                "SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid", (run["id"],))]
            active = [segment for segment in segments if segment["status"] == "reserved"]
            attempts = [dict(row) for row in connection.execute(
                "SELECT a.*, s.accepted_attempt_id, s.role, u.revision AS telemetry_revision, "
                "u.recorded_at, u.usage AS evidence_usage FROM model_attempts a "
                "JOIN model_steps s ON s.id=a.model_step_id "
                "JOIN model_usage_evidence u ON u.attempt_id=a.id "
                "WHERE a.run_id=? AND a.local_retirement_ref IS NOT NULL "
                "AND u.revision=(SELECT max(v.revision) FROM model_usage_evidence v WHERE v.attempt_id=a.id) "
                "ORDER BY a.rowid", (run["id"],))]
            calls = [dict(row) for row in connection.execute(
                "SELECT c.*, m.model_step_id, m.attempt_id FROM tool_calls c "
                "JOIN role_tool_mappings m ON m.call_id=c.id WHERE c.run_id=? AND c.finished_at IS NOT NULL",
                (run["id"],))]
        self.publish(project_run(run, occurred_at=event["occurred_at"]))
        for segment in segments:
            if segment["status"] == "settled":
                self.publish(project_graph_segment(segment, revision=1, occurred_at=segment["finished_at"]))
        for attempt in attempts:
            if attempt["id"] not in self.model_segments:
                if len(active) != 1:
                    raise AssertionError("Initial model settlement lacks its one original graph segment")
                self.model_segments[attempt["id"]] = active[0]["id"]
            self.publish(project_model_attempt(attempt, profile=fixture.profile,
                usage=loads(attempt["evidence_usage"]), revision=attempt["telemetry_revision"],
                occurred_at=attempt["recorded_at"], adopted=attempt["accepted_attempt_id"] == attempt["id"],
                graph_segment_id=self.model_segments[attempt["id"]], node="request_once"))
        for call in calls:
            if call["id"] not in self.tool_segments:
                if len(active) != 1:
                    raise AssertionError("Initial tool settlement lacks its one original graph segment")
                self.tool_segments[call["id"]] = active[0]["id"]
            self.publish(project_tool_call(call, revision=1, occurred_at=call["finished_at"],
                model_step_id=call["model_step_id"], attempt_id=call["attempt_id"],
                graph_segment_id=self.tool_segments[call["id"]]))


class RuntimeTelemetryChecks(AgentRuntimeFixture):
    setUp = driver_fixture.RunDriverTests.setUp
    run_service = driver_fixture.RunDriverTests.run_service
    rows = driver_fixture.RunDriverTests.rows
    facts = driver_fixture.RunDriverTests.facts
    driver_factory = driver_fixture.RunDriverTests.driver_factory
    drain_pump = driver_fixture.RunDriverTests.drain_pump
    until = driver_fixture.RunDriverTests.until
    checkpoints = driver_fixture.RunDriverTests.checkpoints

    async def asyncSetUp(self):
        # Cold imports must not consume an actual model request's deadline.
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key="offline-warmup", base_url="https://example.invalid/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(
                lambda request: self.fail("SDK construction must not send a request"))))
        _ = client.responses, client.chat.completions
        await client.close()
        await driver_fixture.RunDriverTests.asyncSetUp(self)
        # Original timer/exhaustion behavior has independent runtime consumers.
        self.active_ns = 0
        self.block_retry = False
        self.collector = CommittedCollector(self)
        self.collector.install()

    async def completed(self):
        async with asyncio.timeout(900):
            while self.pump._task is None or not self.pump._task.done():
                if self.pump.phase == "retry_wait":
                    self.fail("Success fixture unexpectedly requested retry: " + repr([
                        (row["status"], row["error_code"]) for row in self.rows("model_attempts")]))
                await asyncio.sleep(0.01)
        return await self.pump.wait()

    def response(self, spec, request):
        if self.limit_first and not self.requests:
            self.requests.append((spec.document()["role"], request))
            return httpx.Response(429, json={"error": {"message": "Offline fixture rate limit"}})
        return super().response(spec, request)

    def wire_response(self, response):
        if self.provider_id == "deepseek":
            message = response["choices"][0]["message"]
            message["reasoning_content"] = SECRET
            if not message.get("content"):
                return super().wire_response(response)
            payload = loads(message["content"])
        else:
            if response["output"][0]["type"] != "message":
                return super().wire_response(response)
            message = response["output"][0]["content"][0]
            payload = loads(message["text"])
        if payload["kind"] == "plan_proposal":
            payload["steps"][0]["objective"] = SECRET
        elif payload["kind"] == "step_candidate":
            payload["rationale"] = SECRET
        message["content" if self.provider_id == "deepseek" else "text"] = canonical_bytes(payload).decode()
        return super().wire_response(response)

    def http_transport(self, spec):
        async def handle(request):
            if self.block_retry and len(self.requests) == 1:
                self.http_entered.set()
                try:
                    await self.http_release.wait()
                except asyncio.CancelledError:
                    self.http_cancelled = True
                    raise
            return self.response(spec, request)

        transport = CountedTransport(handle)
        self.transports.append(transport)
        return transport

    def assert_metadata_only(self):
        self.assertEqual(self.collector.errors, [])
        self.assertGreater(self.collector.observations, 0)
        payload = b"\n".join(encode_event(event) for event in self.collector.sink.events)
        for forbidden in (SECRET, "offline-fixture-secret", str(self.root), "restricted_raw", "continuation_ref",
                          "Explain the original requirement", "Requirement explained.", "reasoning_content"):
            self.assertNotIn(forbidden.encode(), payload)
        self.assertTrue(all(event.duration_ms is None for event in self.collector.sink.events))

    async def assert_actual_sdk_payloads(self):
        from devflow.integrations.telemetry.sdk import LangfuseSdkExporter

        sent = []

        def receive(request):
            sent.append(request)
            return httpx.Response(200, json={})

        exporter = LangfuseSdkExporter(endpoint="https://langfuse.invalid", public_key="pk-runtime-fixture",
            secret_key="sk-runtime-fixture", request_timeout=1,
            http_transport=httpx.MockTransport(receive))
        try:
            for event in self.collector.sink.events:
                await exporter.export(event)
        finally:
            await exporter.aclose()
        self.assertEqual(len(sent), len(self.collector.sink.events))
        latest_models = {}
        for request, event in zip(sent, self.collector.sink.events, strict=True):
            self.assertEqual(str(request.url), "https://langfuse.invalid/api/public/otel/v1/traces")
            span = json.loads(request.content)["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
            self.assertEqual(span["traceId"], trace_id(event.run_id))
            self.assertEqual(span["spanId"], observation_id(event.run_id, event.kind, event.entity_id))
            if event.parent_id is not None:
                self.assertEqual(span["parentSpanId"], observation_id(event.run_id, event.parent_kind, event.parent_id))
            if event.kind == "model":
                attributes = {item["key"]: item["value"]["stringValue"] for item in span["attributes"]}
                usage = json.loads(attributes["langfuse.observation.usage_details"])
                self.assertEqual(usage["total"], event.usage.input_tokens + event.usage.output_tokens)
                latest_models[event.attempt_id] = usage["total"]
            for forbidden in (SECRET, "sk-runtime-fixture", "offline-fixture-secret", str(self.root),
                              "restricted_raw", "continuation_ref", "host.name", "process.pid",
                              "observation.input", "observation.output", "code.filepath"):
                self.assertNotIn(forbidden.encode(), request.content)
        self.assertEqual(sum(latest_models.values()), self.rows("budget_accounts")[0]["consumed_tokens"])

    async def test_original_success_late_usage_and_reconstruction_are_metadata_only(self):
        self.native_read = True
        (self.repo / "hello.txt").write_text(SECRET + "\n", encoding="utf-8")
        self.pump.start()
        outcome = await self.completed()
        self.assertEqual(outcome.status, "succeeded", repr(outcome))
        await asyncio.wait_for(self.pump.supervisor.wait(), 10)
        self.collector.collect()
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor", "actor", "evaluator", "reporter"])
        self.assertIn(SECRET.encode(), self.requests[2][1].content)
        self.assertEqual([transport.close_count for transport in self.transports], [1] * 5)
        attempts = self.rows("model_attempts")
        self.assertEqual(len(attempts), 5)
        self.assertTrue(all(row["local_retirement_ref"] is not None for row in attempts))
        self.assertEqual(self.rows("workspace_claims"), [])
        self.assertEqual(len([row for row in self.rows("messages") if row["usage_class"] == "run_result"]), 1)
        self.assertEqual(self.service.get(self.run["id"])["status"], "succeeded")
        self.assertEqual(len(self.rows("agent_completion_candidates")), 1)
        self.assertEqual(len([row for row in self.rows("run_events") if row["type"] == "run.finished"]), 1)
        self.assertTrue(all(row["status"] == "settled" for row in self.rows("graph_segments")))
        emitted = [event for event in self.collector.sink.events if event.kind == "model"]
        self.assertEqual({event.attempt_id for event in emitted}, {row["id"] for row in attempts})
        self.assertEqual(len(emitted), 5)
        self.assertTrue(all(event.adopted and event.revision == 1 for event in emitted))
        self.assertEqual(sum(event.usage.input_tokens + event.usage.output_tokens for event in emitted), 100)
        tools = [event for event in self.collector.sink.events if event.kind == "tool"]
        calls, mappings = self.rows("tool_calls"), self.rows("role_tool_mappings")
        self.assertEqual((len(tools), len(calls), len(mappings)), (1, 1, 1))
        self.assertEqual((tools[0].call_id, tools[0].phase, tools[0].adopted), (calls[0]["id"], "succeeded", True))
        self.assertEqual((tools[0].model_step_id, tools[0].attempt_id),
                         (mappings[0]["model_step_id"], mappings[0]["attempt_id"]))
        self.assertEqual((tools[0].parent_kind, tools[0].parent_id), ("model", mappings[0]["attempt_id"]))
        self.assertIsNone(tools[0].usage)
        graph_ids = {event.entity_id for event in self.collector.sink.events if event.kind == "graph"}
        self.assertTrue({event.graph_segment_id for event in emitted} <= graph_ids)
        original = emitted[0]
        corrected = {"input_tokens": 17, "output_tokens": 9, "cached_input_tokens": 2,
                     "measurement_quality": "measured"}
        self.gateway.record_usage(original.attempt_id, "late_usage", revision=2, usage=corrected)
        revised = [event for event in self.collector.sink.events
                   if event.kind == "model" and event.attempt_id == original.attempt_id]
        self.assertEqual([event.revision for event in revised], [1, 2])
        self.assertEqual(asdict(revised[-1].usage), corrected)
        self.assertEqual(revised[0].identity_at, revised[1].identity_at)
        self.assertEqual(revised[0].graph_segment_id, revised[1].graph_segment_id)
        self.assertEqual(observation_id(original.run_id, original.kind, original.entity_id),
                         observation_id(revised[-1].run_id, revised[-1].kind, revised[-1].entity_id))
        self.assertNotEqual(event_id(revised[0]), event_id(revised[1]))
        self.assertEqual(self.rows("budget_accounts")[0]["consumed_tokens"], 106)
        before = self.facts()
        events = tuple(self.collector.sink.events)
        self.gateway.record_usage(original.attempt_id, "late_usage", revision=2, usage=corrected)
        self.collector.collect()
        self.assertEqual(self.facts(), before)
        self.assertEqual(tuple(self.collector.sink.events), events)
        self.assertEqual(await self.pump.wait(), outcome)
        original_transaction = self.db.transaction

        def rejected_transaction():
            tx = original_transaction()

            def reject_commit():
                raise RuntimeError("Injected failed commit")

            tx.commit = reject_commit
            return tx

        with patch.object(self.db, "transaction", rejected_transaction):
            with self.assertRaisesRegex(RuntimeError, "Injected failed commit"):
                self.gateway.record_usage(original.attempt_id, "rejected_usage", revision=3, usage=corrected)
        self.assertEqual(self.facts(), before)
        self.assertEqual(tuple(self.collector.sink.events), events)
        self.rebuild_runtime()
        with self.db.snapshot() as connection:
            step = connection.execute("SELECT * FROM model_steps WHERE id=?", (original.model_step_id,)).fetchone()
            prepared = self.gateway._prepared(step)
        repeated = await self.gateway.request_once(self.identity, prepared)
        self.assertEqual(repeated.attempt_id, original.attempt_id)
        self.assertEqual((len(self.requests), len(self.credential_reads), len(self.transports)), (5, 5, 5))
        self.assertEqual(self.facts(), before)
        with self.db.transaction() as tx:
            tx.execute("UPDATE budget_accounts SET version=version+1 WHERE run_id=?", (self.run["id"],))
        self.assertEqual(self.facts(), before)
        self.assertEqual(tuple(self.collector.sink.events), events)
        self.assert_metadata_only()
        await self.assert_actual_sdk_payloads()

    async def test_retry_and_cancel_keep_original_ledger_when_observer_raises(self):
        self.limit_first = True
        self.block_retry = True
        self.pump.start()
        await self.until(lambda: self.pump.phase == "retry_wait")
        first = self.rows("model_attempts")[0]
        self.assertEqual((first["status"], first["error_code"]), ("failed", "MODEL_RATE_LIMITED"))
        model_event = next(event for event in self.collector.sink.events if event.kind == "model")
        self.assertEqual((model_event.attempt_id, model_event.adopted), (first["id"], False))
        self.collector.sink.fail = True
        self.now = datetime.fromisoformat(first["retry_at"].replace("Z", "+00:00"))
        self.pump.notify()
        await asyncio.wait_for(self.http_entered.wait(), 120)
        attempts = self.rows("model_attempts")
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[1]["model_step_id"], first["model_step_id"])
        self.assertNotEqual(attempts[1]["id"], first["id"])
        self.assertEqual(attempts[1]["attempt_no"], 2)
        version = self.service.get(self.run["id"])["version"]
        self.pump.cancellation.request_cancel(self.identity, expected_run_version=version,
            idempotency_key="telemetry_retry_cancel")
        self.pump.notify()
        outcome = await asyncio.wait_for(self.pump.wait(), 120)
        self.assertEqual(outcome.status, "cancelled", repr(outcome))
        await asyncio.wait_for(self.pump.supervisor.wait(), 10)
        self.assertTrue(self.http_cancelled)
        self.assertEqual([transport.close_count for transport in self.transports], [1, 1])
        attempts = self.rows("model_attempts")
        self.assertEqual([attempt["status"] for attempt in attempts], ["failed", "cancelled"])
        self.assertTrue(all(attempt["local_retirement_ref"] for attempt in attempts))
        self.assertEqual(len(self.credential_reads), 2)
        account = self.rows("budget_accounts")[0]
        self.assertEqual((account["reserved_tokens"], account["reserved_seconds"]), (0, 0))
        self.assertEqual(account["consumed_tokens"], sum(attempt["charged_tokens"] for attempt in attempts))
        self.assertEqual(self.rows("workspace_claims"), [])
        self.assertEqual(len([row for row in self.rows("messages") if row["usage_class"] == "run_result"]), 1)
        self.assertGreater(self.collector.sink.failures, 0)
        self.assertEqual(self.collector.errors, [])
        before = self.facts()
        self.assertEqual(await self.pump.wait(), outcome)
        self.assertEqual(self.facts(), before)
        self.assert_metadata_only()


@unittest.skipUnless(os.name == "nt", "Uses an actual Windows workspace")
class OpenAIRuntimeTelemetryTests(RuntimeTelemetryChecks, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


@unittest.skipUnless(os.name == "nt", "Uses an actual Windows workspace")
class DeepSeekRuntimeTelemetryTests(RuntimeTelemetryChecks, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"


class ApprovalRuntimeTelemetryTests(HumanFixture, unittest.IsolatedAsyncioTestCase):
    """Reuse the existing real nested Human graph and original approval ledger."""

    setUp = human_fixture.HumanWaitIntegrationTests.setUp
    driver = human_fixture.HumanWaitIntegrationTests.driver
    segment = human_fixture.HumanWaitIntegrationTests.segment
    prepare = human_fixture.HumanWaitIntegrationTests.prepare
    enter = human_fixture.HumanWaitIntegrationTests.enter
    resume = human_fixture.HumanWaitIntegrationTests.resume

    def observation(self, phase):
        with self.db.snapshot() as connection:
            approval = dict(connection.execute("SELECT * FROM approvals WHERE id=?", (self.binding.wait_id,)).fetchone())
            run = dict(connection.execute("SELECT * FROM runs WHERE id=?", (self.identity.run_id,)).fetchone())
            event = connection.execute("SELECT * FROM run_events WHERE run_id=? ORDER BY seq DESC LIMIT 1",
                (self.identity.run_id,)).fetchone()
        return project_wait(approval, revision=run["last_event_seq"], phase=phase, occurred_at=event["occurred_at"])

    async def test_original_approval_pause_restart_resume_and_sdk_identity(self):
        from devflow.integrations.telemetry.sdk import LangfuseSdkExporter

        async with open_checkpoint_store(self.path) as saver:
            waiting, evidence, segment_id = await self.enter(saver, confirm=False)
            self.assertEqual(self.human.get(self.identity, self.binding)["status"], "preparing")
        self.human = HumanWaitService(self.scheduler, self.store)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), waiting)
            actual = await driver.inspect_wait(self.binding)
            await driver.stop_and_drain(timeout=2)
            self.assertEqual(actual, evidence)
            self.human.confirm_wait(self.identity, self.binding, actual, segment_id)
            pending = self.observation("pending")
            self.scheduler.set_pause(PauseCommand(self.identity.run_id, 0, "telemetry_pause", "pause"))
            self.human.decide(self.identity, self.binding, self.decision(self.binding), idempotency_key="telemetry_approve")
            approved = self.observation("approved")
            self.assertEqual(self.service.get(self.identity.run_id)["pause_status"], "requested")
            self.assertEqual(self.service.get(self.identity.run_id)["blocking_approval_id"], self.binding.wait_id)
            self.scheduler.set_pause(PauseCommand(self.identity.run_id, 1, "telemetry_continue", "continue"))
            consumed, _, intent = await self.resume(saver, waiting, confirm=False)
        self.human = HumanWaitService(self.scheduler, self.store)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), consumed)
            actual = await driver.inspect_wait(self.binding)
            await driver.stop_and_drain(timeout=2)
            self.assertEqual(actual.intent_id, intent.intent_id)
            self.human.confirm_wait(self.identity, self.binding, actual, "resume")
            finished = self.observation("consumed")
            self.human.confirm_wait(self.identity, self.binding, actual, "resume")
            self.assertEqual(self.observation("consumed"), finished)
            self.assertIsNone(self.service.get(self.identity.run_id)["blocking_approval_id"])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM human_resume_intents").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT status FROM human_resume_intents").fetchone()[0], "settled")
        events = (pending, approved, finished)
        self.assertEqual(len({event.identity_at for event in events}), 1)
        self.assertTrue(pending.revision < approved.revision < finished.revision)
        self.assertTrue(all(event.usage is None and event.duration_ms is None for event in events))
        sent = []

        def receive(request):
            sent.append(json.loads(request.content))
            return httpx.Response(200, json={})

        exporter = LangfuseSdkExporter(endpoint="https://langfuse.invalid", public_key="pk-runtime-fixture",
            secret_key="sk-runtime-fixture", request_timeout=1,
            http_transport=httpx.MockTransport(receive))
        try:
            for event in events:
                await exporter.export(event)
        finally:
            await exporter.aclose()
        spans = [payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0] for payload in sent]
        self.assertEqual(len({(span["traceId"], span["spanId"], span["startTimeUnixNano"]) for span in spans}), 1)
        self.assertTrue(all(span["traceId"] == trace_id(self.identity.run_id) for span in spans))
        self.assertNotIn(intent.payload_ref, json.dumps(sent))
        self.assertNotIn("example.txt", json.dumps(sent))
        self.assertNotIn("restricted_raw", json.dumps(sent))
        self.assertNotIn(str(self.root), json.dumps(sent))


if __name__ == "__main__":
    unittest.main()
