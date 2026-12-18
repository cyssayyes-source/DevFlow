"""Native response-body retirement precedes provider evidence settlement."""

import asyncio
import json
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION, LangChainTransport
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.application.models.ports import ProviderCancelled
from tests.models import provider_fixtures


class ClosingBody(httpx.AsyncByteStream):
    def __init__(self, content, *, hold_read=False, failure=None):
        self.content = content
        self.entered, self.release = asyncio.Event(), asyncio.Event()
        self.read_entered, self.read_release = asyncio.Event(), asyncio.Event()
        if not hold_read:
            self.read_release.set()
        self.failure = failure
        self.complete = False
        self.closed = False
        self.closes = 0

    async def __aiter__(self):
        yield self.content[:10]
        yield self.content[10:]
        self.read_entered.set()
        await self.read_release.wait()
        self.complete = True

    async def aclose(self):
        self.closes += 1
        self.entered.set()
        await self.release.wait()
        if self.failure is not None:
            raise self.failure
        self.closed = True


class ResponseCloseEvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def case(self, provider, transport_type, *, timeout=False, failure=None,
                   damage=None, status=200, maximum=8 * 1024 * 1024, hold_read=False):
        original_profile = provider_fixtures.profile

        def profile(name):
            value = original_profile(name)
            return {**value, "adapter_version": ADAPTER_VERSION} if transport_type is LangChainTransport else value

        with patch.object(provider_fixtures, "profile", profile):
            adapter, request, artifacts, _, _ = await provider_fixtures.make_provider(provider)
        content = json.dumps(provider_fixtures.RESPONSES[provider]).encode()
        if damage == "duplicate":
            content = content[:-1] + b',"usage":{},"usage":{}}'
        elif damage == "secret":
            content = content[:-1] + b',"extra":"fixture-test-secret"}'
        wire = ClosingBody(content, hold_read=hold_read, failure=failure)
        seen = []

        async def handle(request):
            seen.append(request)
            return httpx.Response(status, headers={"content-type": "application/json"}, stream=wire)

        adapter._transport = transport_type(http_transport=httpx.MockTransport(handle), max_response_bytes=maximum)
        if timeout:
            request["step"]["timeout_seconds"] = 1
        task = asyncio.create_task(adapter.request(request))
        try:
            if hold_read:
                await asyncio.wait_for(wire.read_entered.wait(), 10)
                task.cancel()
            await asyncio.wait_for(wire.entered.wait(), 10)
            self.assertEqual(wire.complete, not hold_read and len(content) <= maximum)
            if timeout:
                await asyncio.sleep(1.1)
            else:
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
                await asyncio.sleep(0)
            self.assertFalse(task.done())
            self.assertFalse(wire.closed)
        finally:
            wire.release.set()
            wire.read_release.set()
            await asyncio.gather(task, return_exceptions=True)
        if isinstance(failure, Exception):
            with self.assertRaisesRegex(type(failure), "original body close failed"):
                await task
            with self.assertRaisesRegex(type(failure), "original body close failed"):
                await adapter.aclose()
            self.assertFalse(wire.closed)
            self.assertEqual((len(seen), wire.closes), (1, 1))
            return
        if timeout:
            result = await task
            self.assertEqual((result["status"], result["error_code"]), ("unknown", "MODEL_TIMEOUT"))
        else:
            with self.assertRaises(ProviderCancelled) as caught:
                await task
            result = caught.exception.result
            self.assertEqual((result["status"], result["error_code"]), ("cancelled", "MODEL_CANCELLED"))
        self.assertFalse(result["response_complete"])
        self.assertIsNone(result["continuation_ref"])
        if failure or damage or status != 200 or maximum < len(content) or hold_read:
            self.assertIsNone(result["response_ref"])
            self.assertEqual(result["usage"]["measurement_quality"], "unknown")
            if failure:
                self.assertFalse(wire.closed)
                with self.assertRaises(asyncio.CancelledError):
                    await adapter.aclose()
            else:
                self.assertTrue(wire.closed)
                await adapter.aclose()
            self.assertEqual((len(seen), wire.closes), (1, 1))
            return
        self.assertIsNotNone(result["response_ref"])
        saved = loads(await artifacts.read(result["response_ref"]))
        self.assertEqual(saved["response"], provider_fixtures.RESPONSES[provider])
        self.assertEqual((result["usage"]["input_tokens"], result["usage"]["output_tokens"]), (100, 20))
        self.assertTrue(wire.closed)
        self.assertEqual(len(seen), 1)
        await adapter.aclose()
        self.assertEqual(wire.closes, 1)

    async def test_completed_body_survives_cancellation_while_original_response_closes(self):
        for transport_type in (OpenAISDKTransport, LangChainTransport):
            for provider in provider_fixtures.PROVIDERS:
                with self.subTest(transport=transport_type.__name__, provider=provider):
                    await self.case(provider, transport_type)

    async def test_timeout_retains_complete_body_without_adoption(self):
        for transport_type in (OpenAISDKTransport, LangChainTransport):
            with self.subTest(transport=transport_type.__name__):
                await self.case("deepseek", transport_type, timeout=True)

    async def test_cancelled_or_failed_original_body_close_never_retires(self):
        for transport_type in (OpenAISDKTransport, LangChainTransport):
            for failure in (RuntimeError("original body close failed"), asyncio.CancelledError()):
                with self.subTest(transport=transport_type.__name__, failure=type(failure).__name__):
                    await self.case("openai", transport_type, failure=failure)

    async def test_incomplete_invalid_oversized_error_or_secret_body_cannot_be_retained(self):
        for transport_type in (OpenAISDKTransport, LangChainTransport):
            for options in ({"hold_read": True}, {"damage": "duplicate"}, {"damage": "secret"},
                            {"status": 503}, {"maximum": 20}):
                with self.subTest(transport=transport_type.__name__, options=options):
                    await self.case("deepseek", transport_type, **options)


if __name__ == "__main__":
    unittest.main()
