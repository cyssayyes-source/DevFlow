"""Synthetic SSE fixtures consumed through the actual pinned SDK transport."""

from copy import deepcopy
import json

import httpx

from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from tests.models.provider_fixtures import RESPONSES, make_provider


def event(value, name=None):
    data = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return ((f"event: {name}\r\n" if name else "") + f"data: {data}\r\n\r\n").encode("utf-8")


def chunks(provider, *, usage=True, complete=True, done=True, arguments=None, text=None):
    if provider == "openai":
        final = deepcopy(RESPONSES[provider])
        if not usage:
            final.pop("usage")
        if arguments is not None:
            final["output"][1]["arguments"] = arguments
        if text is not None:
            final["output"] = [{"id": "message_fixture", "type": "message", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": text}]}]
        initial = {**deepcopy(final), "status": "in_progress", "output": []}
        initial.pop("usage", None)
        sequence = [event({"type": "response.created", "sequence_number": 0, "response": initial}, "response.created")]
        sequence.append(event({"type": "response.function_call_arguments.delta", "sequence_number": 1, "delta": '{"path":'}, "response.function_call_arguments.delta"))
        if complete:
            sequence.append(event({"type": "response.completed", "sequence_number": 2, "response": final}, "response.completed"))
        return sequence
    response = deepcopy(RESPONSES[provider])
    message = response["choices"][0]["message"]
    call = message["tool_calls"][0]
    argument_text = call["function"]["arguments"] if arguments is None else arguments

    def chunk(delta, finish=None, *, only_usage=False):
        return {"id": response["id"], "model": response["model"], "object": "chat.completion.chunk", "choices": [] if only_usage else [{"index": 0, "delta": delta, "finish_reason": finish}], "usage": response["usage"] if only_usage else None}

    sequence = [event(chunk({"role": "assistant", "content": None, "reasoning_content": "opaque-"})), event(chunk({"reasoning_content": "fixture-state"}))]
    if text is None:
        sequence.extend([
            event(chunk({"tool_calls": [{"index": 0, "id": call["id"], "type": "function", "function": {"name": call["function"]["name"], "arguments": argument_text[:9]}}]})),
            event(chunk({"tool_calls": [{"index": 0, "function": {"arguments": argument_text[9:]}}]})),
        ])
    else:
        sequence.extend([event(chunk({"content": text[:2]})), event(chunk({"content": text[2:]}))])
    if complete:
        sequence.append(event(chunk({}, "tool_calls" if text is None else "stop")))
        if usage:
            sequence.append(event(chunk({}, only_usage=True)))
    if done:
        sequence.append(event("[DONE]"))
    return sequence


class WireStream(httpx.AsyncByteStream):
    def __init__(self, frames, *, error=None, entered=None, release=None):
        self.frames = frames
        self.error = error
        self.entered, self.release = entered, release
        self.closed = False

    async def __aiter__(self):
        for frame in self.frames:
            # Exercise splits inside UTF-8 and both CRLF framing delimiters.
            for offset in range(0, len(frame), 7):
                yield frame[offset:offset + 7]
        if self.entered:
            self.entered.set()
        if self.release:
            await self.release.wait()
        if self.error:
            raise self.error

    async def aclose(self):
        self.closed = True


async def make_streaming_provider(provider, *, frames=None, error=None, entered=None, release=None, maximum=8 * 1024 * 1024):
    adapter, request, artifacts, credentials, _ = await make_provider(provider)
    wire = WireStream(chunks(provider) if frames is None else frames, error=error, entered=entered, release=release)
    seen = []

    async def handler(http_request):
        seen.append(http_request)
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=wire)

    adapter._transport = OpenAISDKTransport(http_transport=httpx.MockTransport(handler), streaming=True, max_response_bytes=maximum)
    return adapter, request, artifacts, wire, seen
