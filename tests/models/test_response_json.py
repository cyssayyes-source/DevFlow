"""Strict non-stream response bytes through the actual SDK, without network I/O."""

import asyncio
from copy import deepcopy
import json
import unittest

import httpx

from contracts.validation import loads
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.application.models.ports import ProviderCancelled
from tests.models.generic_fixtures import make_generic_provider
from tests.models.provider_fixtures import PROVIDERS, make_provider
from tests.models.streaming_fixtures import WireStream
from tests.models.test_owned_graph_stop import CountedTransport


def ambiguous_response(response, provider, field):
    body = json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode()
    if field == "completion":
        original = b'"status":"completed"' if provider == "openai" else b'"finish_reason":"tool_calls"'
        changed = b'"status":"incomplete",' + original if provider == "openai" else b'"finish_reason":"length",' + original
    elif field == "usage":
        original = b'"input_tokens":' if provider == "openai" else b'"prompt_tokens":'
        changed = b'"input_\\u0074okens":999999,' + original if provider == "openai" else b'"prompt_\\u0074okens":999999,' + original
    else:
        original = b'"output":' if provider == "openai" else b'"choices":'
        changed = original + b'null,' + original
    assert original in body
    return body.replace(original, changed, 1)


class ResponseJSONTests(unittest.IsolatedAsyncioTestCase):
    async def response_case(self, factory, provider, transform, *, error=None, maximum=None):
        adapter, request, artifacts, credentials, fixture, *_ = await factory(provider)
        before = deepcopy(artifacts.contents)
        body = transform(deepcopy(fixture.response))
        wire = WireStream([body[:7], body[7:]], error=error)
        sent = []

        def handler(http_request):
            sent.append(http_request)
            return httpx.Response(200, headers={"Content-Type": "application/json"}, stream=wire)

        transport = CountedTransport(handler)
        adapter._transport = OpenAISDKTransport(http_transport=transport,
            **({"max_response_bytes": maximum} if maximum is not None else {}))
        try:
            result = await adapter.request(request)
        finally:
            await adapter.aclose()
        self.assertEqual((len(sent), len(credentials.bindings), transport.close_count), (1, 1, 1))
        self.assertTrue(wire.closed)
        return result, artifacts, before

    async def test_duplicate_completion_output_and_escaped_usage_members_are_rejected(self):
        for factory in (make_provider, make_generic_provider):
            for provider in PROVIDERS:
                for field in ("completion", "output", "usage"):
                    with self.subTest(factory=factory.__name__, provider=provider, field=field):
                        result, artifacts, before = await self.response_case(factory, provider,
                            lambda response: ambiguous_response(response, provider, field))
                        self.assertEqual((result["status"], result["error_code"]), ("failed", "MODEL_RESPONSE_INVALID"))
                        self.assertFalse(result["response_complete"])
                        self.assertIsNone(result["response_ref"])
                        self.assertIsNone(result["continuation_ref"])
                        self.assertEqual(result["usage"]["measurement_quality"], "unknown")
                        self.assertEqual(artifacts.contents, before)

    async def test_invalid_json_values_are_rejected_without_response_publication(self):
        for provider in PROVIDERS:
            for malformed in (b'[]', b'{"value":NaN}', b'{"value":1e999}',
                    b'{"value":"\\ud800"}', b'{"value":"\xff"}', b'[' * 70 + b'0' + b']' * 70):
                with self.subTest(provider=provider, malformed=malformed):
                    result, artifacts, before = await self.response_case(make_generic_provider, provider,
                        lambda _: malformed)
                    self.assertEqual(result["error_code"], "MODEL_RESPONSE_INVALID")
                    self.assertFalse(result["response_complete"])
                    self.assertEqual(artifacts.contents, before)

    async def test_original_values_survive_strict_parse_and_continuation(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                def body(response):
                    response["extension"] = {"large_integer": 9007199254740993, "text": "\u4f60\u597d"}
                    self.expected = deepcopy(response)
                    return json.dumps(response, ensure_ascii=False).encode()

                result, artifacts, _ = await self.response_case(make_generic_provider, provider, body)
                self.assertTrue(result["response_complete"])
                envelope = loads(await artifacts.read(result["continuation_ref"]["artifact"]))
                self.assertEqual(envelope["response"], self.expected)

    async def test_body_read_errors_remain_single_unknown_attempts(self):
        for provider in PROVIDERS:
            for error, code in ((httpx.ReadError("private transport detail"), "MODEL_CONNECTION_ERROR"),
                                (httpx.ReadTimeout("private timeout detail"), "MODEL_TIMEOUT")):
                with self.subTest(provider=provider, code=code):
                    result, artifacts, before = await self.response_case(make_generic_provider, provider,
                        lambda _: b'{"status":', error=error)
                    self.assertEqual((result["status"], result["error_code"]), ("unknown", code))
                    self.assertFalse(result["response_complete"])
                    self.assertIsNone(result["continuation_ref"])
                    self.assertEqual(artifacts.contents, before)

    async def test_oversized_original_body_rejected_before_json_decoding(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                result, artifacts, before = await self.response_case(make_generic_provider, provider,
                    lambda _: b'{"value":"' + b'x' * 80 + b'"}', maximum=64)
                self.assertEqual(result["error_code"], "MODEL_PAYLOAD_TOO_LARGE")
                self.assertFalse(result["response_complete"])
                self.assertEqual(artifacts.contents, before)

    async def test_cancel_during_body_read_joins_original_response_cleanup(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, artifacts, _, *_ = await make_generic_provider(provider)
                before = deepcopy(artifacts.contents)
                entered, release = asyncio.Event(), asyncio.Event()
                closing, closed = asyncio.Event(), asyncio.Event()
                wire = WireStream([b'{"unfinished":'], entered=entered, release=release)
                original_close = wire.aclose

                async def close():
                    closing.set()
                    await closed.wait()
                    await original_close()

                wire.aclose = close
                transport = CountedTransport(lambda _: httpx.Response(200,
                    headers={"Content-Type": "application/json"}, stream=wire))
                adapter._transport = OpenAISDKTransport(http_transport=transport)
                task = asyncio.create_task(adapter.request(request))
                try:
                    await asyncio.wait_for(entered.wait(), 3)
                    task.cancel()
                    await asyncio.wait_for(closing.wait(), 3)
                    task.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(task.done())
                    self.assertFalse(wire.closed)
                finally:
                    release.set()
                    closed.set()
                    try:
                        with self.assertRaises(ProviderCancelled) as caught:
                            await task
                    finally:
                        await adapter.aclose()
                self.assertEqual(caught.exception.result["error_code"], "MODEL_CANCELLED")
                self.assertEqual(artifacts.contents, before)
                self.assertTrue(wire.closed)
                self.assertEqual(transport.close_count, 1)


if __name__ == "__main__":
    unittest.main()
