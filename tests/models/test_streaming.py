from __future__ import annotations

import asyncio
from copy import deepcopy
import json
import unittest

import httpx

from contracts.modules_v2 import validate_model_output, validate_module_response
from contracts.validation import loads
from devflow.infrastructure.models import ProviderProtocolError
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.infrastructure.models.streaming import StreamProtocolError, StreamReducer
from devflow.application.models.ports import ProviderCancelled
from tests.models.provider_fixtures import PROVIDERS, continue_request, make_provider
from tests.models.streaming_fixtures import WireStream, chunks, event, make_streaming_provider


class StreamingProviderContracts(unittest.IsolatedAsyncioTestCase):
    async def test_single_request_end_evidence_raw_roundtrip_and_private_continuation(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                frames = [b": keepalive\r\n\r\n", *chunks(provider)]
                adapter, request, artifacts, wire, seen = await make_streaming_provider(provider, frames=frames)
                result = await adapter.request(request)
                validate_module_response("model.request", result, request=request)
                self.assertEqual(result["status"], "completed")
                self.assertTrue(wire.closed)
                self.assertEqual(len(seen), 1)
                payload = json.loads(seen[0].content)
                self.assertTrue(payload["stream"])
                if provider == "deepseek":
                    self.assertEqual(payload["stream_options"], {"include_usage": True})
                output = loads(await artifacts.read(result["response_ref"]))
                validate_model_output(output, request=request)
                self.assertEqual(output["message"]["message"]["tool_calls"][0]["provider_call_id"], "call_fixture")
                self.assertNotIn("opaque-fixture-state", json.dumps(output["message"]["message"]))
                envelope = loads(await artifacts.read(result["continuation_ref"]["artifact"]))
                raw = await artifacts.read(envelope["transport"]["raw_ref"])
                self.assertEqual(raw, b"".join(frames))
                self.assertTrue(envelope["transport"]["terminal_seen"])
                self.assertEqual(result["usage"]["input_tokens"], 100)
                self.assertEqual(result["usage"]["output_tokens"], 20)
                next_request = await continue_request(request, result, artifacts)
                second = await adapter.request(next_request)
                self.assertEqual(second["status"], "completed")
                replay = json.loads(seen[1].content)
                history = replay["input"] if provider == "openai" else replay["messages"]
                self.assertIn("opaque-fixture-state", json.dumps(history))
                await adapter.aclose()

    async def test_missing_usage_remains_complete_without_retry(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, _, _, seen = await make_streaming_provider(provider, frames=chunks(provider, usage=False))
                result = await adapter.request(request)
                self.assertEqual(result["status"], "completed")
                self.assertEqual(result["usage"]["measurement_quality"], "unknown")
                self.assertEqual(len(seen), 1)

    async def test_missing_terminal_or_done_does_not_form_tool_plan(self):
        for provider in PROVIDERS:
            frames = chunks(provider, complete=False, done=False)
            if provider == "deepseek":
                frames = chunks(provider, done=False)
            with self.subTest(provider=provider):
                adapter, request, artifacts, wire, seen = await make_streaming_provider(provider, frames=frames)
                result = await adapter.request(request)
                self.assertFalse(result["response_complete"])
                self.assertEqual(result["error_code"], "MODEL_STREAM_INCOMPLETE")
                self.assertIsNone(result["continuation_ref"])
                self.assertEqual(len(seen), 1)
                self.assertTrue(wire.closed)
                evidence = loads(await artifacts.read(result["response_ref"]))
                self.assertEqual(await artifacts.read(evidence["transport"]["raw_ref"]), b"".join(frames))
                if provider == "deepseek":
                    self.assertEqual(result["usage"]["measurement_quality"], "measured")

    async def test_partial_network_error_keeps_evidence_without_executable_output(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                frames = chunks(provider, complete=False, done=False)
                adapter, request, artifacts, wire, seen = await make_streaming_provider(provider, frames=frames, error=httpx.ReadError("private upstream error"))
                result = await adapter.request(request)
                self.assertEqual(result["status"], "unknown")
                self.assertEqual(result["error_code"], "MODEL_CONNECTION_ERROR")
                self.assertFalse(result["response_complete"])
                self.assertNotIn("private upstream error", json.dumps(result))
                self.assertIsNotNone(result["response_ref"])
                self.assertTrue(wire.closed)
                self.assertEqual(len(seen), 1)

    async def test_cancellation_returns_partial_evidence_only_after_stream_is_closed(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                entered, release = asyncio.Event(), asyncio.Event()
                adapter, request, artifacts, wire, seen = await make_streaming_provider(provider, frames=chunks(provider, complete=False, done=False), entered=entered, release=release)
                task = asyncio.create_task(adapter.request(request))
                await asyncio.wait_for(entered.wait(), 3)
                task.cancel()
                with self.assertRaises(ProviderCancelled) as caught:
                    await task
                result = caught.exception.result
                self.assertTrue(wire.closed)
                self.assertEqual(result["status"], "cancelled")
                validate_module_response("model.request", result, request=request)
                self.assertIsNotNone(result["response_ref"])
                self.assertIsNone(result["continuation_ref"])
                self.assertEqual(len(seen), 1)

    async def test_invalid_arguments_and_stream_identity_never_make_a_plan(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, _, wire, seen = await make_streaming_provider(provider, frames=chunks(provider, arguments='{"path":'))
                result = await adapter.request(request)
                self.assertFalse(result["response_complete"])
                self.assertIsNone(result["continuation_ref"])
                self.assertTrue(wire.closed)
                self.assertEqual(len(seen), 1)

    async def test_streaming_error_body_is_bounded_before_sdk_error_parsing(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, _, _, _ = await make_provider(provider)
                seen = []
                wire = WireStream([b'{"error":{"message":"' + b'x' * 1024 + b'"}}'])

                async def handler(http_request):
                    seen.append(http_request)
                    return httpx.Response(429, headers={"Content-Type": "application/json"}, stream=wire)

                adapter._transport = OpenAISDKTransport(http_transport=httpx.MockTransport(handler), streaming=True, max_response_bytes=64)
                result = await adapter.request(request)
                self.assertEqual(result["error_code"], "MODEL_PAYLOAD_TOO_LARGE")
                self.assertFalse(result["response_complete"])
                self.assertTrue(wire.closed)
                self.assertEqual(len(seen), 1)

    async def test_repeated_cancellation_joins_stream_close(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                entered, release = asyncio.Event(), asyncio.Event()
                close_entered, close_release = asyncio.Event(), asyncio.Event()
                adapter, request, _, wire, seen = await make_streaming_provider(
                    provider, frames=chunks(provider, complete=False, done=False),
                    entered=entered, release=release,
                )

                async def close():
                    close_entered.set()
                    await close_release.wait()
                    wire.closed = True

                wire.aclose = close
                task = asyncio.create_task(adapter.request(request))
                try:
                    await asyncio.wait_for(entered.wait(), 3)
                    task.cancel()
                    await asyncio.wait_for(close_entered.wait(), 3)
                    task.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(task.done())
                    self.assertFalse(wire.closed)
                finally:
                    close_release.set()
                    release.set()
                with self.assertRaises(ProviderCancelled) as caught:
                    await task
                self.assertTrue(wire.closed)
                self.assertFalse(caught.exception.result["response_complete"])
                self.assertIsNotNone(caught.exception.result["response_ref"])
                self.assertEqual(len(seen), 1)

    async def test_unicode_text_survives_byte_boundaries(self):
        text = "\u4f60\u597d\U0001f642\nDone"
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, artifacts, _, _ = await make_streaming_provider(provider, frames=chunks(provider, text=text))
                result = await adapter.request(request)
                self.assertEqual(result["status"], "completed")
                output = loads(await artifacts.read(result["response_ref"]))
                self.assertEqual(output["message"]["message"]["content"], text)

    async def test_raw_stream_secret_is_never_persisted(self):
        for provider in PROVIDERS:
            for escaped in (False, True):
                with self.subTest(provider=provider, escaped=escaped):
                    frames = chunks(provider, text="fixture-test-secret")
                    if escaped:
                        frames = [frame.replace(b"fixture-test-secret", b"\\u0066ixture-test-secret").replace(b'"fi"', b'"\\u0066i"') for frame in frames]
                    adapter, request, artifacts, _, _ = await make_streaming_provider(provider, frames=frames)
                    before = deepcopy(artifacts.contents)
                    result = await adapter.request(request)
                    self.assertEqual(result["error_code"], "MODEL_SECRET_IN_RESPONSE")
                    self.assertEqual(artifacts.contents, before)

    async def test_stream_size_is_bounded_and_retained_prefix_is_marked(self):
        adapter, request, artifacts, wire, _ = await make_streaming_provider("openai", maximum=50)
        result = await adapter.request(request)
        self.assertEqual(result["error_code"], "MODEL_PAYLOAD_TOO_LARGE")
        self.assertTrue(wire.closed)
        evidence = loads(await artifacts.read(result["response_ref"]))
        raw = await artifacts.read(evidence["transport"]["raw_ref"])
        self.assertEqual(len(raw), 50)
        self.assertTrue(evidence["transport"]["truncated"])

    async def test_raw_continuation_corruption_blocks_replay(self):
        adapter, request, artifacts, _, seen = await make_streaming_provider("deepseek")
        result = await adapter.request(request)
        next_request = await continue_request(request, result, artifacts)
        continuation = loads(await artifacts.read(result["continuation_ref"]["artifact"]))
        artifacts.contents[continuation["transport"]["raw_ref"]["artifact_id"]] += b"corrupt"
        with self.assertRaises(ProviderProtocolError):
            await adapter.request(next_request)
        self.assertEqual(len(seen), 1)


class StreamReducerTests(unittest.TestCase):
    def test_openai_sequence_identity_and_terminal_event_agree(self):
        for changed in ("sequence", "identity", "status", "duplicate"):
            with self.subTest(changed=changed):
                reducer = StreamReducer("openai.responses.v1")
                reducer.feed(json.dumps({"type": "response.created", "sequence_number": 0, "response": {"id": "a", "model": "m"}}), None)
                event_value = {"type": "response.completed", "sequence_number": 1, "response": {"id": "a", "model": "m", "status": "completed"}}
                if changed == "sequence":
                    event_value["sequence_number"] = 0
                elif changed == "identity":
                    event_value["response"]["id"] = "b"
                elif changed == "status":
                    event_value["response"]["status"] = "in_progress"
                else:
                    reducer.feed(json.dumps(event_value), None)
                with self.assertRaises(StreamProtocolError):
                    reducer.feed(json.dumps(event_value), None)

    def test_event_limit_and_duplicate_json_keys_are_rejected(self):
        reducer = StreamReducer("deepseek.chat-completions.v1", max_events=0)
        with self.assertRaises(StreamProtocolError):
            reducer.feed("{}", None)
        with self.assertRaises(StreamProtocolError):
            StreamReducer("deepseek.chat-completions.v1").feed('{"id":"a","id":"b"}', None)
