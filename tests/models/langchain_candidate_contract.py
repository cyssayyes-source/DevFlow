"""Opt-in tests for the pinned ChatModel-specific production boundaries."""

import asyncio
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import replace
import json
import gc
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.infrastructure.models import langchain_transport as candidate
from devflow.infrastructure.models.langchain_provider import create_langchain_provider
from devflow.infrastructure.models.providers import ProviderProtocolError
from devflow.infrastructure.models.request_projection import build_request_payload
from devflow.infrastructure.models.sdk_transport import ProviderTransportError
from devflow.application.models.ports import ModelBinding
from tests.context.test_meter_v2 import exposure, meter
from tests.models.generic_fixtures import make_generic_provider, tool_response
from tests.models.provider_fixtures import PROVIDERS, RESPONSES, make_provider, profile
from tests.models.streaming_fixtures import WireStream, chunks, event


def binding(provider):
    return ModelBinding("https://provider.test/v1", "fixture",
                        {**profile(provider), "adapter_version": candidate.ADAPTER_VERSION},
                        thinking=provider == "deepseek")


def payload(bound):
    return build_request_payload(bound, [{"role": "user", "content": "Inspect original"}], (),
                                 max_output_tokens=64)


class LangChainCandidateContracts(unittest.IsolatedAsyncioTestCase):
    async def test_factory_is_pure_and_wrong_profile_does_not_resolve_credentials(self):
        for provider in PROVIDERS:
            original, request, artifacts, credentials, _, fixture = await make_generic_provider(provider)
            with patch.object(httpx, "AsyncHTTPTransport", side_effect=AssertionError("allocated HTTP")):
                created = create_langchain_provider(original._binding, artifacts=artifacts,
                    credentials=credentials, tool_artifacts=fixture.artifacts.objects)
                document = loads(await artifacts.read(request["step"]["input_ref"]))
                self.assertGreater(meter(created, request, artifacts).measure(document, exposure(request, fixture)).request_bytes, 0)
                self.assertEqual(credentials.bindings, [])
                await created.aclose()
                wrong = replace(original._binding, profile={**original._binding.profile, "adapter_version": "old_sdk"})
                with self.assertRaisesRegex(ProviderProtocolError, "Provider boundary rejected"):
                    create_langchain_provider(wrong, artifacts=artifacts, credentials=credentials,
                                             tool_artifacts=fixture.artifacts.objects)
            self.assertEqual(credentials.bindings, [])

    async def test_factory_returns_the_same_projector_used_for_actual_generic_request(self):
        for provider in PROVIDERS:
            original, request, artifacts, credentials, _, fixture = await make_generic_provider(provider)
            seen = []

            async def handler(request):
                seen.append(request)
                return httpx.Response(200, json=tool_response(provider))

            transport = httpx.MockTransport(handler)
            created = create_langchain_provider(original._binding, artifacts=artifacts,
                credentials=credentials, tool_artifacts=fixture.artifacts.objects, http_transport=transport)
            self.assertIs(created._transport.supplied_http_transport, transport)
            document = loads(await artifacts.read(request["step"]["input_ref"]))
            measured = meter(created, request, artifacts).measure(document, exposure(request, fixture))
            try:
                result = await created.request(request)
                self.assertEqual(result["status"], "completed", result)
                self.assertEqual(measured.request_bytes, len(seen[0].content))
                self.assertEqual(len(seen), 1)
            finally:
                await created.aclose()

    def test_version_and_invalid_options_fail_before_http_allocation(self):
        with patch.object(candidate, "version", return_value="changed"), \
                patch.object(httpx, "AsyncHTTPTransport", side_effect=AssertionError("allocated HTTP")):
            with self.assertRaisesRegex(ProviderTransportError, "MODEL_CAPABILITY_UNAVAILABLE"):
                candidate.LangChainTransport()
        with patch.object(httpx, "AsyncHTTPTransport", side_effect=AssertionError("allocated HTTP")):
            for options in ({"max_response_bytes": 0}, {"streaming": 1}):
                with self.assertRaises(ValueError):
                    candidate.LangChainTransport(**options)

    async def test_payload_mutation_and_second_request_are_refused_before_physical_send(self):
        bound = binding("openai")
        expected = payload(bound)
        seen = []

        async def handler(request):
            seen.append(request)
            return httpx.Response(200, json=RESPONSES["openai"])

        transport = candidate._CapturedTransport(httpx.MockTransport(handler))
        exchange = candidate._Exchange(bound, expected, False, 8 * 1024 * 1024)
        transport.exchange = exchange
        for changed in ({**exchange.expected, "store": 0}, {**exchange.expected, "max_output_tokens": 65}):
            with self.assertRaisesRegex(ProviderTransportError, "MODEL_REQUEST_PROJECTION_MISMATCH"):
                await transport.handle_async_request(httpx.Request("POST", exchange.endpoint, json=changed))
        # Equivalent JSON with extra bytes is also outside the measured request.
        with self.assertRaisesRegex(ProviderTransportError, "MODEL_REQUEST_PROJECTION_MISMATCH"):
            await transport.handle_async_request(httpx.Request("POST", exchange.endpoint,
                content=json.dumps(exchange.expected, indent=2).encode()))
        self.assertEqual(seen, [])
        response = await transport.handle_async_request(httpx.Request("POST", exchange.endpoint, json=exchange.expected))
        await response.aclose()
        with self.assertRaisesRegex(ProviderTransportError, "MODEL_REQUEST_PROJECTION_MISMATCH"):
            await transport.handle_async_request(httpx.Request("POST", exchange.endpoint, json=exchange.expected))
        self.assertEqual(len(seen), 1)
        await transport.aclose()

    async def test_ambient_callbacks_and_stream_defaults_cannot_change_invocation(self):
        from langchain_core.callbacks import BaseCallbackHandler
        from langchain_core.tracers.context import register_configure_hook, tracing_v2_callback_var

        events = []

        class Recorder(BaseCallbackHandler):
            def on_chat_model_start(self, *args, **kwargs):
                events.append("start")

            def on_llm_end(self, *args, **kwargs):
                events.append("end")

        recorder = Recorder()
        ambient = ContextVar("devflow_test_model_callback", default=None)
        register_configure_hook(ambient, True)
        token, trace_token = ambient.set(recorder), tracing_v2_callback_var.set(recorder)
        try:
            with patch.dict("os.environ", {"LANGSMITH_TRACING": "true", "LANGCHAIN_TRACING_V2": "true",
                    "LANGCHAIN_OPENAI_STREAM_CHUNK_TIMEOUT_S": "0.000001", "LC_OUTPUT_VERSION": "invalid"}):
                for provider in PROVIDERS:
                    for streaming in (False, True):
                        async def handler(request):
                            await asyncio.sleep(0.01)
                            if streaming:
                                return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                                                      stream=WireStream(chunks(provider)))
                            return httpx.Response(200, json=RESPONSES[provider])

                        transport = candidate.LangChainTransport(http_transport=httpx.MockTransport(handler), streaming=streaming)
                        try:
                            result = await transport.send(binding(provider), "offline-secret", payload(binding(provider)), timeout=2)
                            if streaming:
                                self.assertIsNone(result.error_code)
                        finally:
                            await transport.aclose()
                self.assertEqual(events, [])
        finally:
            tracing_v2_callback_var.reset(trace_token)
            ambient.reset(token)

    async def test_stream_error_keeps_original_evidence_and_closes(self):
        for provider in PROVIDERS:
            frames = [chunks(provider, complete=False, done=False)[0], event({"error": {"message": "private failure"}})]
            wire = WireStream(frames)
            transport = candidate.LangChainTransport(streaming=True, http_transport=httpx.MockTransport(
                lambda request: httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=wire)))
            try:
                result = await transport.send(binding(provider), "offline-secret", payload(binding(provider)), timeout=2)
                self.assertEqual(result.error_code, "MODEL_SERVICE_ERROR")
                self.assertEqual(result.raw_bytes, b"".join(frames))
                self.assertTrue(wire.closed)
            finally:
                await transport.aclose()

    async def test_empty_normalized_choices_preserve_native_response_for_strict_provider(self):
        body = {"choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 2}}
        transport = candidate.LangChainTransport(http_transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=body)))
        try:
            result = await transport.send(binding("deepseek"), "offline-secret", payload(binding("deepseek")), timeout=2)
            self.assertEqual(result, body)
        finally:
            await transport.aclose()

    async def test_completed_stream_does_not_wait_for_connection_eof(self):
        for provider in PROVIDERS:
            tail = asyncio.Event()
            wire = WireStream(chunks(provider), entered=tail, release=asyncio.Event())
            transport = candidate.LangChainTransport(streaming=True, http_transport=httpx.MockTransport(
                lambda request: httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=wire)))
            try:
                result = await transport.send(binding(provider), "offline-secret", payload(binding(provider)), timeout=0.3)
                self.assertIsNone(result.error_code)
                self.assertFalse(tail.is_set())
                self.assertTrue(wire.closed)
            finally:
                await transport.aclose()

    async def test_stream_response_close_failure_is_retained(self):
        class FailedClose(WireStream):
            async def aclose(self):
                raise ValueError("original cleanup failure")

        wire = FailedClose(chunks("openai"))
        transport = candidate.LangChainTransport(streaming=True, http_transport=httpx.MockTransport(
            lambda request: httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=wire)))
        loop = asyncio.get_running_loop()
        errors, previous = [], loop.get_exception_handler()
        loop.set_exception_handler(lambda loop, context: errors.append(context))
        try:
            with self.assertRaisesRegex(ValueError, "original cleanup failure"):
                await transport.send(binding("openai"), "offline-secret", payload(binding("openai")), timeout=2)
            for _ in range(2):
                with self.assertRaisesRegex(ValueError, "original cleanup failure"):
                    await transport.aclose()
            gc.collect()
            for _ in range(5):
                await asyncio.sleep(0)
            self.assertEqual(errors, [], errors)
        finally:
            loop.set_exception_handler(previous)

    async def test_request_above_tool_artifact_limit_still_uses_model_byte_limit(self):
        bound = binding("openai")
        large = build_request_payload(bound, [{"role": "user", "content": "x" * (1024 * 1024 + 1)}], (),
                                      max_output_tokens=64)
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, json=RESPONSES["openai"])

        transport = candidate.LangChainTransport(http_transport=httpx.MockTransport(handler))
        try:
            result = await transport.send(bound, "offline-secret", large, timeout=2)
            self.assertEqual(result, RESPONSES["openai"])
            self.assertEqual(len(seen), 1)
        finally:
            await transport.aclose()

    async def test_total_timeout_retains_original_handler_and_one_request(self):
        for provider in PROVIDERS:
            for streaming in (False, True):
                seen, finished = [], asyncio.Event()

                async def handler(request):
                    seen.append(request)
                    try:
                        await asyncio.Event().wait()
                    finally:
                        finished.set()

                transport = candidate.LangChainTransport(http_transport=httpx.MockTransport(handler), streaming=streaming)
                try:
                    if streaming:
                        result = await transport.send(binding(provider), "offline-secret", payload(binding(provider)), timeout=0.05)
                        self.assertEqual(result.error_code, "MODEL_TIMEOUT")
                    else:
                        with self.assertRaisesRegex(ProviderTransportError, "MODEL_TIMEOUT"):
                            await transport.send(binding(provider), "offline-secret", payload(binding(provider)), timeout=0.05)
                    self.assertEqual(len(seen), 1)
                    self.assertTrue(finished.is_set())
                finally:
                    await transport.aclose()

    async def test_native_failure_preserves_original_response_and_measured_usage(self):
        for provider in PROVIDERS:
            adapter, request, artifacts, _, _ = await make_provider(provider)
            body = deepcopy(RESPONSES[provider])
            if provider == "openai":
                body.update(status="failed", error={"code": "server_error", "message": "original failure"})
            else:
                body["choices"] = []
            seen = []

            def handler(request):
                seen.append(request)
                return httpx.Response(200, json=body)

            adapter._transport = candidate.LangChainTransport(http_transport=httpx.MockTransport(handler))
            try:
                result = await adapter.request(request)
                self.assertFalse(result["response_complete"])
                self.assertIsNone(result["continuation_ref"])
                self.assertEqual(result["usage"]["measurement_quality"], "measured")
                self.assertEqual(result["usage"]["input_tokens"], 100)
                self.assertEqual(result["usage"]["output_tokens"], 20)
                evidence = loads(await artifacts.read(result["response_ref"]))
                self.assertEqual(evidence["response"], body)
                self.assertEqual(len(seen), 1)
            finally:
                await adapter.aclose()
