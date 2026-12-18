"""Actual SDK and HTTP serialization; transport alone is controlled."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import importlib.util
import json
import os
import threading
import unittest
from unittest.mock import patch

from devflow.integrations.telemetry.sdk import LangfuseSdkExporter, TelemetryExportError
from devflow.integrations.telemetry.ports import TelemetryEvent, TelemetryUsage
from devflow.runtime.telemetry import observation_id, trace_id


SDK_AVAILABLE = importlib.util.find_spec("langfuse") is not None


def model_event(**changes):
    return replace(TelemetryEvent(
        run_id="run-1", kind="model", entity_id="attempt-1", revision=1,
        phase="completed", occurred_at="2026-12-07T03:00:02Z",
        identity_at="2026-12-07T03:00:00Z",
        parent_kind="graph", parent_id="segment-1", graph_segment_id="segment-1",
        node="planner", model_step_id="step-1", attempt_id="attempt-1",
        provider="openai", model="gpt-4.1", profile="profile-1",
        started_at="2026-12-07T03:00:00.100000Z",
        ended_at="2026-12-07T03:00:01Z", duration_ms=900,
        usage=TelemetryUsage(17, 10, 4, "measured"),
    ), **changes)


@unittest.skipUnless(SDK_AVAILABLE, "Langfuse optional SDK is not installed")
class LangfuseSdkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import httpx

        self.httpx = httpx
        self.requests = []
        self.exporters = []

    async def asyncTearDown(self):
        for exporter in self.exporters:
            await exporter.aclose()

    def exporter(self, handler=None, **options):
        if handler is None:
            def handler(request):
                self.requests.append(request)
                return self.httpx.Response(200, json={})
        exporter = LangfuseSdkExporter(
            endpoint="https://langfuse.invalid", public_key="pk-explicit",
            secret_key="sk-explicit-fake-secret", request_timeout=0.2,
            http_transport=self.httpx.MockTransport(handler), **options,
        )
        self.exporters.append(exporter)
        return exporter

    def payload(self, index=-1):
        return json.loads(self.requests[index].content)

    def span(self, index=-1):
        return self.payload(index)["resourceSpans"][0]["scopeSpans"][0]["spans"][0]

    def attributes(self, index=-1):
        return {item["key"]: item["value"]["stringValue"] for item in self.span(index)["attributes"]}

    async def test_actual_sdk_payload_identity_usage_and_allowlist(self):
        await self.exporter().export(model_event())
        request = self.requests[0]
        self.assertEqual(str(request.url), "https://langfuse.invalid/api/public/otel/v1/traces")
        self.assertEqual(request.headers["x-langfuse-ingestion-version"], "4")
        self.assertEqual(request.headers["x-langfuse-sdk-version"], "5.3.0")
        self.assertEqual(request.headers["accept-encoding"], "identity")
        self.assertTrue(request.headers["authorization"].startswith("Basic "))
        body = request.content.decode()
        for disallowed in ("sk-explicit", "pk-explicit", "restricted_raw", "code.filepath", "process.pid", "host.name", "observation.input", "observation.output", "model.parameters"):
            self.assertNotIn(disallowed, body)
        span = self.span()
        self.assertEqual(span["traceId"], trace_id("run-1"))
        self.assertEqual(span["spanId"], observation_id("run-1", "model", "attempt-1"))
        self.assertEqual(span["parentSpanId"], observation_id("run-1", "graph", "segment-1"))
        attrs = self.attributes()
        self.assertEqual(json.loads(attrs["langfuse.observation.usage_details"]), {"input": 17, "output": 10, "total": 27})
        self.assertEqual(json.loads(attrs["langfuse.observation.metadata.usage_cached_input_tokens"]), 4)
        self.assertEqual(json.loads(attrs["langfuse.observation.metadata.cost_quality"]), "unknown")
        self.assertNotIn("langfuse.observation.cost_details", attrs)
        self.assertNotIn("langfuse.observation.model.name", attrs)
        self.assertEqual(self.payload()["resourceSpans"][0]["resource"]["attributes"], [{"key": "service.name", "value": {"stringValue": "devflow"}}])

    async def test_replay_and_late_usage_preserve_complete_remote_identity(self):
        exporter = self.exporter()
        event = model_event(usage=None)
        await exporter.export(event)
        await exporter.export(event)
        await exporter.export(replace(event, revision=2, occurred_at="2026-12-07T04:00:00Z", usage=TelemetryUsage(17, 10, 4, "measured")))
        self.assertEqual(self.requests[0].content, self.requests[1].content)
        for key in ("traceId", "spanId", "startTimeUnixNano", "endTimeUnixNano"):
            self.assertEqual(self.span(0)[key], self.span(2)[key])
        self.assertNotIn("langfuse.observation.usage_details", self.attributes(0))
        self.assertEqual(json.loads(self.attributes(2)["langfuse.observation.usage_details"])["total"], 27)
        self.assertEqual(json.loads(self.attributes(2)["langfuse.observation.metadata.revision"]), 2)

    async def test_retry_attempt_has_distinct_span_identity(self):
        exporter = self.exporter()
        await exporter.export(model_event())
        await exporter.export(model_event(entity_id="attempt-2", attempt_id="attempt-2"))
        self.assertEqual(self.span(0)["traceId"], self.span(1)["traceId"])
        self.assertNotEqual(self.span(0)["spanId"], self.span(1)["spanId"])

    async def test_unknown_tokens_and_cost_are_not_fabricated(self):
        await self.exporter().export(model_event(usage=TelemetryUsage(None, None, None, "unknown")))
        attrs = self.attributes()
        self.assertNotIn("langfuse.observation.usage_details", attrs)
        self.assertNotIn("langfuse.observation.cost_details", attrs)
        self.assertEqual(json.loads(attrs["langfuse.observation.metadata.usage_measurement_quality"]), "unknown")
        self.assertIsNone(json.loads(attrs["langfuse.observation.metadata.usage_input_tokens"]))

    async def test_environment_does_not_select_target_keys_or_attributes(self):
        with patch.dict(os.environ, {
            "LANGFUSE_HOST": "https://untrusted.invalid", "LANGFUSE_BASE_URL": "https://untrusted.invalid",
            "LANGFUSE_PUBLIC_KEY": "ENV_PUBLIC_SENTINEL", "LANGFUSE_SECRET_KEY": "ENV_SECRET_SENTINEL",
            "LANGFUSE_RELEASE": "ENV_RELEASE_SENTINEL", "LANGFUSE_TRACING_ENABLED": "true",
            "LANGFUSE_TRACING_ENVIRONMENT": "ENV_ENVIRONMENT_SENTINEL", "LANGFUSE_DEBUG": "true",
            "OTEL_RESOURCE_ATTRIBUTES": "host.name=HOST_SENTINEL", "OTEL_SERVICE_NAME": "SERVICE_SENTINEL",
            "OTEL_EXPORTER_OTLP_ENDPOINT": "https://untrusted.invalid", "HTTPS_PROXY": "https://untrusted.invalid",
        }):
            before = {thread.ident for thread in threading.enumerate()}
            exporter = self.exporter()
            self.assertEqual(len(self.requests), 0)
            await exporter.export(model_event())
            await exporter.aclose()
            after = {thread.ident for thread in threading.enumerate()}
        self.assertEqual(before, after)
        self.assertEqual(self.requests[0].url.host, "langfuse.invalid")
        self.assertNotIn("SENTINEL", self.requests[0].content.decode())
        self.assertNotIn("ENV_PUBLIC", str(self.requests[0].headers))
        self.assertTrue(exporter._http.is_closed)

    async def test_401_429_503_have_no_sdk_retry_and_no_body_in_error(self):
        for status in (401, 429, 503):
            with self.subTest(status=status):
                calls = []
                def handler(request):
                    calls.append(request)
                    return self.httpx.Response(status, json={"message": "REMOTE_SECRET_SENTINEL"}, headers={"Retry-After": "60"})
                with self.assertRaises(TelemetryExportError) as raised:
                    await self.exporter(handler).export(model_event())
                self.assertEqual(str(raised.exception), "export_failed")
                self.assertEqual(len(calls), 1)

    async def test_connection_failure_is_not_retried(self):
        calls = []
        def handler(request):
            calls.append(request)
            raise self.httpx.ConnectError("REMOTE_SECRET_SENTINEL", request=request)
        with self.assertRaises(TelemetryExportError) as raised:
            await self.exporter(handler).export(model_event())
        self.assertEqual(str(raised.exception), "export_failed")
        self.assertEqual(len(calls), 1)

    async def test_redirect_does_not_forward_credentials(self):
        calls = []
        def handler(request):
            calls.append(request)
            return self.httpx.Response(307, headers={"Location": "https://untrusted.invalid"})
        with self.assertRaises(TelemetryExportError):
            await self.exporter(handler).export(model_event())
        self.assertEqual(len(calls), 1)

    async def test_partial_success_is_not_counted_as_success(self):
        def handler(request):
            return self.httpx.Response(200, json={"partialSuccess": {"rejectedSpans": 1}})
        with self.assertRaises(TelemetryExportError):
            await self.exporter(handler).export(model_event())

    async def test_v494_queue_receipt_is_accepted_without_exposing_auth_payload(self):
        receipt = self.queue_receipt()
        exporter = self.exporter(lambda request: self.httpx.Response(200, json=receipt))
        self.assertIsNone(await exporter.export(model_event()))

    @staticmethod
    def queue_receipt():
        return {"name": "otel-ingestion-job", "id": "job-1",
            "data": {"id": "event-1", "timestamp": "2026-12-07T00:00:00Z", "name": "otel-ingestion-job",
                     "payload": {"data": {}, "authCheck": {"synthetic": "PRIVATE_AUTH_SENTINEL"},
                                 "sdkName": "python", "sdkVersion": "5.3.0", "ingestionVersion": 4}},
            "opts": {}, "progress": 0, "returnvalue": None, "stacktrace": None, "priority": 0,
            "attemptsStarted": 0, "attemptsMade": 0, "stalledCounter": 0, "timestamp": 1796601600000,
            "queueQualifiedName": "queue:otel"}

    async def test_unknown_partial_and_failed_queue_receipts_are_rejected(self):
        for field, value in (("name", "other-job"), ("id", ""), ("returnvalue", {"error": "private"}),
                             ("stacktrace", ["private"]), ("partialSuccess", {"rejectedSpans": 1}),
                             ("attemptsMade", True), ("data", {})):
            with self.subTest(field=field):
                receipt = self.queue_receipt()
                receipt[field] = value
                with self.assertRaisesRegex(TelemetryExportError, "export_failed"):
                    await self.exporter(lambda request: self.httpx.Response(200, json=receipt)).export(model_event())

    async def test_response_limit_and_compression_rejection(self):
        for headers, body in (({}, b"x" * 65537), ({"Content-Encoding": "gzip"}, b"unused")):
            with self.subTest(headers=headers):
                def handler(request):
                    return self.httpx.Response(200, headers=headers, stream=self.httpx.ByteStream(body))
                with self.assertRaises(TelemetryExportError):
                    await self.exporter(handler).export(model_event())

    async def test_cancellation_reaches_transport_and_close_releases_it(self):
        entered = asyncio.Event()
        cancelled = asyncio.Event()
        closed = asyncio.Event()
        httpx = self.httpx
        class HangingTransport(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request):
                entered.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()
            async def aclose(self):
                closed.set()
        exporter = LangfuseSdkExporter(
            endpoint="https://langfuse.invalid", public_key="pk-test", secret_key="sk-test",
            request_timeout=0.1, http_transport=HangingTransport(),
        )
        self.exporters.append(exporter)
        task = asyncio.create_task(exporter.export(model_event()))
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await exporter.aclose()
        self.assertTrue(cancelled.is_set())
        self.assertTrue(closed.is_set())
        self.assertTrue(task.done())

    async def test_close_is_idempotent_and_prevents_later_export(self):
        exporter = self.exporter()
        await exporter.aclose()
        await exporter.aclose()
        with self.assertRaisesRegex(TelemetryExportError, "closed"):
            await exporter.export(model_event())
        self.assertEqual(self.requests, [])

    def test_invalid_config_and_sdk_version_fail_before_transport(self):
        for endpoint in ("http://example.com", "https://user:pass@example.com", "https://example.com?token=bad", "https://example.com/#secret", "https://example.com:bad", "https://example.com\n"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                LangfuseSdkExporter(endpoint=endpoint, public_key="pk-test", secret_key="sk-test")
        with patch("devflow.integrations.telemetry.sdk.version", return_value="5.4.0"), self.assertRaises(ValueError):
            self.exporter()


if __name__ == "__main__":
    unittest.main()
