"""Already received native facts survive cancellation during final client close."""

import asyncio
from unittest.mock import patch
import unittest

import httpx

from contracts.modules_v2 import validate_module_response
from contracts.validation import loads
from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION, LangChainTransport
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.application.models.ports import ProviderCancelled
from tests.models import provider_fixtures
from tests.models.streaming_fixtures import WireStream, chunks


class ClosingTransport(httpx.MockTransport):
    def __init__(self, response):
        self.requests = []

        def handler(request):
            self.requests.append(request)
            return response

        super().__init__(handler)
        self.entered, self.release = asyncio.Event(), asyncio.Event()
        self.closed = False
        self.closes = 0
        self.failure = None

    async def aclose(self):
        self.closes += 1
        self.entered.set()
        await self.release.wait()
        if self.failure:
            raise self.failure
        self.closed = True
        await super().aclose()


class ClientCloseEvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def case(self, provider, transport_type, *, streaming, partial=False, timeout=False,
                   close_error=False, cancel_read=False, close_cancelled=False):
        original_profile = provider_fixtures.profile

        def profile(name):
            value = original_profile(name)
            return {**value, "adapter_version": ADAPTER_VERSION} if transport_type is LangChainTransport else value

        with patch.object(provider_fixtures, "profile", profile):
            adapter, request, artifacts, _, _ = await provider_fixtures.make_provider(provider)
        frames = chunks(provider, complete=not partial, done=not partial)
        read_entered, read_release = asyncio.Event(), asyncio.Event()
        wire = WireStream(frames, entered=read_entered if cancel_read else None,
                          release=read_release if cancel_read else None)
        response = (httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=wire)
                    if streaming else httpx.Response(200, json=provider_fixtures.RESPONSES[provider]))
        inner = ClosingTransport(response)
        if close_error:
            inner.failure = RuntimeError("original client close failed")
        if close_cancelled:
            inner.failure = asyncio.CancelledError("original close task was cancelled")
        adapter._transport = transport_type(http_transport=inner, streaming=streaming)
        if timeout:
            request["step"]["timeout_seconds"] = 1
        task = asyncio.create_task(adapter.request(request))
        try:
            if cancel_read:
                await asyncio.wait_for(read_entered.wait(), 10)
                task.cancel()
            await asyncio.wait_for(inner.entered.wait(), 10)
            self.assertEqual(len(inner.requests), 1)
            if streaming:
                self.assertTrue(wire.closed)
            if timeout:
                await asyncio.sleep(1.1)
            else:
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
                await asyncio.sleep(0)
            self.assertFalse(task.done())
            self.assertFalse(inner.closed)
        finally:
            inner.release.set()
            read_release.set()
            await asyncio.gather(task, return_exceptions=True)
        if close_error:
            with self.assertRaisesRegex(RuntimeError, "original client close failed"):
                await task
            self.assertFalse(inner.closed)
            with self.assertRaisesRegex(RuntimeError, "original client close failed"):
                await adapter.aclose()
            self.assertEqual(inner.closes, 1)
            return
        if timeout:
            result = await task
            self.assertEqual((result["status"], result["error_code"]), ("unknown", "MODEL_TIMEOUT"))
        else:
            with self.assertRaises(ProviderCancelled) as caught:
                await task
            result = caught.exception.result
            self.assertEqual((result["status"], result["error_code"]), ("cancelled", "MODEL_CANCELLED"))
        if close_cancelled:
            self.assertFalse(inner.closed)
            self.assertIsNone(result["response_ref"])
            self.assertEqual(result["usage"]["measurement_quality"], "unknown")
            with self.assertRaises(asyncio.CancelledError):
                await adapter.aclose()
            self.assertEqual(inner.closes, 1)
            return
        validate_module_response("model.request", result, request=request)
        self.assertTrue(inner.closed)
        self.assertFalse(result["response_complete"])
        self.assertIsNone(result["continuation_ref"])
        self.assertIsNotNone(result["response_ref"])
        saved = loads(await artifacts.read(result["response_ref"]))
        self.assertNotIn("message", saved)
        if streaming:
            self.assertEqual(await artifacts.read(saved["transport"]["raw_ref"]), b"".join(frames))
            self.assertEqual(saved["transport"]["terminal_seen"], not partial)
            self.assertEqual(saved["transport"]["error_code"], result["error_code"])
        else:
            self.assertEqual(saved["response"], provider_fixtures.RESPONSES[provider])
        self.assertEqual(result["usage"]["measurement_quality"], "unknown" if partial else "measured")
        if not partial:
            self.assertEqual((result["usage"]["input_tokens"], result["usage"]["output_tokens"]), (100, 20))
        await adapter.aclose()
        self.assertEqual((len(inner.requests), inner.closes), (1, 1))

    async def test_complete_stream_retains_original_bytes_and_usage_when_client_close_is_cancelled(self):
        for transport_type in (OpenAISDKTransport, LangChainTransport):
            for provider in provider_fixtures.PROVIDERS:
                with self.subTest(transport=transport_type.__name__, provider=provider):
                    await self.case(provider, transport_type, streaming=True)

    async def test_nonstream_retains_native_response_without_making_continuation(self):
        for transport_type in (OpenAISDKTransport, LangChainTransport):
            for provider in provider_fixtures.PROVIDERS:
                with self.subTest(transport=transport_type.__name__, provider=provider):
                    await self.case(provider, transport_type, streaming=False)

    async def test_partial_stream_retains_only_original_evidence_after_client_close_cancellation(self):
        for transport_type in (OpenAISDKTransport, LangChainTransport):
            for provider in provider_fixtures.PROVIDERS:
                with self.subTest(transport=transport_type.__name__, provider=provider):
                    await self.case(provider, transport_type, streaming=True, partial=True)

    async def test_timeout_during_client_close_keeps_usage_but_never_accepts_response(self):
        for transport_type in (OpenAISDKTransport, LangChainTransport):
            for streaming in (False, True):
                with self.subTest(transport=transport_type.__name__, streaming=streaming):
                    await self.case("openai", transport_type, streaming=streaming, timeout=True)

    async def test_second_cancellation_preserves_evidence_from_original_cancelled_read(self):
        for transport_type in (OpenAISDKTransport, LangChainTransport):
            for provider in provider_fixtures.PROVIDERS:
                with self.subTest(transport=transport_type.__name__, provider=provider):
                    await self.case(provider, transport_type, streaming=True, partial=True, cancel_read=True)

    async def test_original_close_failure_is_not_hidden_by_retained_response_or_cancellation(self):
        for transport_type in (OpenAISDKTransport, LangChainTransport):
            with self.subTest(transport=transport_type.__name__):
                await self.case("deepseek", transport_type, streaming=True, close_error=True)

    async def test_cancelled_original_close_task_is_not_treated_as_verified_cleanup(self):
        for transport_type in (OpenAISDKTransport, LangChainTransport):
            for streaming in (False, True):
                with self.subTest(transport=transport_type.__name__, streaming=streaming):
                    await self.case("deepseek", transport_type, streaming=streaming, close_cancelled=True)
