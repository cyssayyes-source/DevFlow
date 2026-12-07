"""Opt-in, offline evaluation of pinned LangChain model integrations.

Run with the candidate packages on sys.path. These observations are not a
production Provider adapter or an authorization to call external services.
"""

import asyncio
from contextlib import asynccontextmanager
from importlib.metadata import version
import json
import unittest
from unittest.mock import patch

import httpx
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_deepseek import ChatDeepSeek
from langchain_openai import ChatOpenAI


TOOLS = [{"type": "function", "function": {"name": "read_note", "description": "Read a note",
    "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
        "required": ["path"], "additionalProperties": False}}}]


def response(provider, *, tool=False):
    arguments = '{"path":"note.txt"}'
    if provider == "openai":
        output = [{"type": "reasoning", "id": "reasoning_original", "summary": [],
            "encrypted_content": "original_opaque_reasoning"},
            {"type": "function_call", "id": "function_original", "call_id": "call_original",
             "name": "read_note", "arguments": arguments, "status": "completed"}] if tool else [
            {"type": "message", "id": "message_original", "role": "assistant", "status": "completed",
             "content": [{"type": "output_text", "text": "done", "annotations": []}]}]
        return {"id": "response_original", "object": "response", "created_at": 1,
            "model": "offline", "status": "completed", "error": None, "output": output,
            "usage": {"input_tokens": 13, "output_tokens": 7, "total_tokens": 20}}
    message = {"role": "assistant", "content": None if tool else "done",
               "reasoning_content": "original_private_reasoning"}
    if tool:
        message["tool_calls"] = [{"id": "call_original", "type": "function",
            "function": {"name": "read_note", "arguments": arguments}}]
    return {"id": "response_original", "object": "chat.completion", "created": 1, "model": "offline",
        "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if tool else "stop"}],
        "usage": {"prompt_tokens": 13, "completion_tokens": 7, "total_tokens": 20,
                  "prompt_cache_hit_tokens": 4, "prompt_cache_miss_tokens": 9}}


class ChunkStream(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk

    async def aclose(self):
        self.closed = True


class ReasoningReplayCandidate(ChatDeepSeek):
    """Pinned conversion seam only; the package still owns SDK/model behavior."""

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        original = self._convert_input(input_).to_messages()
        if len(original) != len(payload["messages"]):
            raise ValueError("Pinned LangChain message cardinality changed")
        for source, target in zip(original, payload["messages"], strict=True):
            if isinstance(source, AIMessage) and "reasoning_content" in source.additional_kwargs:
                target["reasoning_content"] = source.additional_kwargs["reasoning_content"]
        return payload


@asynccontextmanager
async def model_client(provider, handler, *, deepseek_class=ChatDeepSeek):
    def reject_sync(request):
        raise AssertionError("Synchronous HTTP is not authorized")

    with patch.dict("os.environ", {"LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING_V2": "false"}, clear=True), \
            httpx.Client(transport=httpx.MockTransport(reject_sync), trust_env=False) as sync_client:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False,
                                    follow_redirects=False) as client:
            options = {"model": "offline", "api_key": "offline-candidate", "base_url": "https://example.invalid/v1",
                "max_retries": 0, "timeout": 2, "cache": False, "http_async_client": client,
                "http_client": sync_client}
            model = (ChatOpenAI(**options, use_responses_api=True, use_previous_response_id=False,
                               output_version="responses/v1", store=False)
                     if provider == "openai" else deepseek_class(**options))
            try:
                yield model, client
            finally:
                # Both clients are explicit and owned by this fixture.
                model.root_client.close()


class LangChainCandidateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for package, expected in (("langchain-openai", "1.8.7"), ("langchain-deepseek", "1.2.1"),
                                  ("langchain-core", "1.9.1"), ("openai", "2.54.0")):
            self.assertEqual(version(package), expected)

    async def test_openai_responses_replays_original_call_and_opaque_reasoning(self):
        requests = []

        async def handle(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json=response("openai", tool=len(requests) == 1))

        async with model_client("openai", handle) as (model, client):
            bound = model.bind_tools(TOOLS)
            first = await bound.ainvoke([HumanMessage("Read note")])
            self.assertEqual(first.tool_calls[0]["id"], "call_original")
            self.assertEqual(first.usage_metadata["total_tokens"], 20)
            await bound.ainvoke([HumanMessage("Read note"), first,
                ToolMessage("verified contents", tool_call_id="call_original")])
            self.assertFalse(client.is_closed)
        items = requests[1]["input"]
        self.assertEqual(next(item for item in items if item["type"] == "reasoning")["encrypted_content"],
                         "original_opaque_reasoning")
        self.assertEqual(next(item for item in items if item["type"] == "function_call")["call_id"], "call_original")
        self.assertEqual(next(item for item in items if item["type"] == "function_call_output")["call_id"], "call_original")
        self.assertNotIn("previous_response_id", requests[1])
        self.assertEqual(len(requests), 2)

    async def test_deepseek_tool_and_usage_work_but_message_replay_loses_reasoning(self):
        requests = []

        async def handle(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json=response("deepseek", tool=len(requests) == 1))

        async with model_client("deepseek", handle) as (model, _):
            bound = model.bind_tools(TOOLS)
            first = await bound.ainvoke([HumanMessage("Read note")])
            self.assertEqual(first.additional_kwargs["reasoning_content"], "original_private_reasoning")
            self.assertEqual(first.usage_metadata["input_token_details"]["cache_read"], 4)
            self.assertEqual(first.usage_metadata["total_tokens"], 20)
            await bound.ainvoke([HumanMessage("Read note"), first,
                ToolMessage("verified contents", tool_call_id="call_original")])
        assistant = next(item for item in requests[1]["messages"] if item["role"] == "assistant")
        self.assertEqual(assistant["tool_calls"][0]["id"], "call_original")
        self.assertNotIn("reasoning_content", assistant)
        self.assertEqual(len(requests), 2)

    async def test_both_profiles_disable_transparent_retries(self):
        for provider in ("openai", "deepseek"):
            with self.subTest(provider=provider):
                requests = []

                async def handle(request):
                    requests.append(request)
                    return httpx.Response(429, json={"error": {"message": "offline rate limit", "type": "rate_limit"}})

                async with model_client(provider, handle) as (model, _):
                    with self.assertRaises(Exception) as raised:
                        await model.ainvoke([HumanMessage("No retry")])
                self.assertEqual(getattr(raised.exception, "status_code", None), 429)
                self.assertEqual(len(requests), 1)

    async def test_narrow_deepseek_conversion_patch_preserves_reasoning(self):
        requests = []

        async def handle(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json=response("deepseek", tool=len(requests) == 1))

        async with model_client("deepseek", handle, deepseek_class=ReasoningReplayCandidate) as (model, _):
            bound = model.bind_tools(TOOLS)
            first = await bound.ainvoke([HumanMessage("Read note")])
            await bound.ainvoke([HumanMessage("Read note"), first,
                ToolMessage("verified contents", tool_call_id="call_original")])
        assistant = next(item for item in requests[1]["messages"] if item["role"] == "assistant")
        self.assertEqual(assistant["reasoning_content"], "original_private_reasoning")
        self.assertEqual(assistant["tool_calls"][0]["id"], "call_original")
        self.assertEqual(len(requests), 2)

    async def test_missing_native_usage_is_normalized_and_requires_original_evidence(self):
        document = response("deepseek")
        document["usage"] = {"completion_tokens": 7, "total_tokens": 7}
        async with model_client("deepseek", lambda request: httpx.Response(200, json=document)) as (model, _):
            result = await model.ainvoke([HumanMessage("Missing input usage")])
        self.assertEqual(result.usage_metadata["input_tokens"], 0)

    async def test_deepseek_eof_synthesizes_last_without_provider_completion(self):
        chunk = {"id": "partial", "object": "chat.completion.chunk", "created": 1, "model": "offline",
            "choices": [{"index": 0, "finish_reason": None, "delta": {"role": "assistant",
                "tool_calls": [{"index": 0, "id": "call_partial", "type": "function",
                    "function": {"name": "read_note", "arguments": '{"path":"note.txt"}'}}]}}]}
        stream = ChunkStream([b"data: " + json.dumps(chunk).encode() + b"\n\n"])
        async with model_client("deepseek", lambda request: httpx.Response(200,
                headers={"content-type": "text/event-stream"}, stream=stream)) as (model, _):
            chunks = [item async for item in model.bind_tools(TOOLS).astream([HumanMessage("Partial")])]
        self.assertTrue(stream.closed)
        self.assertEqual(chunks[-1].chunk_position, "last")
        self.assertTrue(any(item.tool_calls for item in chunks))
        self.assertFalse(any(item.response_metadata.get("finish_reason") for item in chunks))

    async def test_duplicate_response_members_are_not_preserved_by_message(self):
        document = json.dumps(response("deepseek")).replace('"prompt_tokens": 13', '"prompt_tokens": 1, "prompt_tokens": 13')
        async with model_client("deepseek", lambda request: httpx.Response(200,
                content=document.encode(), headers={"content-type": "application/json"})) as (model, _):
            result = await model.ainvoke([HumanMessage("Duplicate member")])
        self.assertEqual(result.usage_metadata["input_tokens"], 13)
        self.assertNotIn("raw_response", result.additional_kwargs)

    async def test_cancellation_leaves_injected_client_owned_by_caller(self):
        for provider in ("openai", "deepseek"):
            with self.subTest(provider=provider):
                entered, cancelled = asyncio.Event(), asyncio.Event()

                async def handle(request):
                    entered.set()
                    try:
                        await asyncio.Event().wait()
                    except asyncio.CancelledError:
                        cancelled.set()
                        raise

                async with model_client(provider, handle) as (model, client):
                    request = asyncio.create_task(model.ainvoke([HumanMessage("Cancel")]))
                    await asyncio.wait_for(entered.wait(), 2)
                    request.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await request
                    self.assertTrue(cancelled.is_set())
                    self.assertFalse(client.is_closed)
                self.assertTrue(client.is_closed)


if __name__ == "__main__":
    unittest.main()
