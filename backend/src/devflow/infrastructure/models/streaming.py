"""Bounded provider stream reduction. SSE framing is decoded by the pinned SDK."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from contracts.validation import ContractError, loads


class StreamProtocolError(ValueError):
    def __init__(self, code: str = "MODEL_STREAM_INVALID") -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class StreamResponse:
    response: dict[str, Any] = field(repr=False)
    raw_bytes: bytes = field(repr=False)
    terminal_seen: bool
    done_seen: bool
    error_code: str | None = None
    truncated: bool = False


class StreamCancelled(asyncio.CancelledError):
    def __init__(self, evidence: StreamResponse) -> None:
        super().__init__("Model stream cancelled")
        self.evidence = evidence


class StreamReducer:
    def __init__(self, profile: str, *, max_events: int = 65_536) -> None:
        if profile not in ("openai.responses.v1", "deepseek.chat-completions.v1"):
            raise StreamProtocolError("MODEL_CAPABILITY_UNAVAILABLE")
        self.profile = profile
        self.max_events = max_events
        self.events = 0
        self.terminal_seen = False
        self.done_seen = False
        self.response_id: str | None = None
        self.model: str | None = None
        self.sequence = -1
        self.response: dict[str, Any] = {}
        self.message: dict[str, Any] = {"role": "assistant", "content": ""}
        self.calls: dict[int, dict[str, Any]] = {}
        self.finish_reason: str | None = None

    def feed(self, data: str, event: str | None, *, forbidden_secret: str | None = None) -> None:
        self.events += 1
        if self.events > self.max_events:
            raise StreamProtocolError("MODEL_STREAM_EVENT_LIMIT")
        if self.done_seen:
            raise StreamProtocolError()
        if data == "[DONE]":
            self.done_seen = True
            if not self.terminal_seen:
                raise StreamProtocolError("MODEL_STREAM_INCOMPLETE")
            return
        try:
            value = loads(data)
        except ContractError:
            raise StreamProtocolError() from None
        if not isinstance(value, dict):
            raise StreamProtocolError()
        if forbidden_secret and _contains_secret(value, forbidden_secret):
            raise StreamProtocolError("MODEL_SECRET_IN_RESPONSE")
        if "error" in value or value.get("type") == "error":
            raise StreamProtocolError("MODEL_SERVICE_ERROR")
        if self.profile == "openai.responses.v1":
            self._openai(value, event)
        else:
            if event not in (None, "message"):
                raise StreamProtocolError()
            self._deepseek(value)

    def _identity(self, value: dict[str, Any]) -> None:
        identifier, model = value.get("id"), value.get("model")
        if not isinstance(identifier, str) or not identifier or not isinstance(model, str) or not model:
            raise StreamProtocolError()
        if self.response_id is not None and (identifier != self.response_id or model != self.model):
            raise StreamProtocolError("MODEL_STREAM_IDENTITY_CHANGED")
        self.response_id, self.model = identifier, model

    def _openai(self, value: dict[str, Any], event: str | None) -> None:
        kind, sequence = value.get("type"), value.get("sequence_number")
        if not isinstance(kind, str) or event not in (None, kind) or self.terminal_seen:
            raise StreamProtocolError()
        if type(sequence) is not int or sequence <= self.sequence:
            raise StreamProtocolError("MODEL_STREAM_SEQUENCE_INVALID")
        self.sequence = sequence
        lifecycle = {"response.created", "response.in_progress", "response.completed", "response.incomplete", "response.failed"}
        if kind in lifecycle:
            response = value.get("response")
            if not isinstance(response, dict):
                raise StreamProtocolError()
            self._identity(response)
            expected_status = {"response.completed": "completed", "response.incomplete": "incomplete", "response.failed": "failed"}.get(kind)
            if expected_status is not None and response.get("status") != expected_status:
                raise StreamProtocolError()
            self.response = deepcopy(response)
            if expected_status is not None:
                self.terminal_seen = True
            return
        if self.response_id is None:
            raise StreamProtocolError("MODEL_STREAM_IDENTITY_MISSING")
        if kind not in {
            "response.output_item.added", "response.output_item.done",
            "response.content_part.added", "response.content_part.done",
            "response.output_text.delta", "response.output_text.done",
            "response.output_text.annotation.added",
            "response.function_call_arguments.delta", "response.function_call_arguments.done",
            "response.refusal.delta", "response.refusal.done",
            "response.reasoning_summary_part.added", "response.reasoning_summary_part.done",
            "response.reasoning_summary_text.delta", "response.reasoning_summary_text.done",
            "response.reasoning_text.delta", "response.reasoning_text.done",
        }:
            raise StreamProtocolError("MODEL_CAPABILITY_UNAVAILABLE")
        # The complete response event carries authoritative output items. Deltas
        # stay in raw evidence and are never interpreted as executable calls.

    def _deepseek(self, value: dict[str, Any]) -> None:
        self._identity(value)
        if value.get("object") != "chat.completion.chunk":
            raise StreamProtocolError()
        choices = value.get("choices")
        if not isinstance(choices, list) or len(choices) > 1:
            raise StreamProtocolError()
        usage = value.get("usage")
        if usage is not None:
            if not isinstance(usage, dict):
                raise StreamProtocolError()
            if "usage" in self.response and self.response["usage"] != usage:
                raise StreamProtocolError("MODEL_STREAM_USAGE_CONFLICT")
            self.response["usage"] = deepcopy(usage)
        if not choices:
            if usage is None or not self.terminal_seen:
                raise StreamProtocolError()
            return
        if self.terminal_seen:
            raise StreamProtocolError()
        choice = choices[0]
        if not isinstance(choice, dict) or type(choice.get("index")) is not int or choice["index"] != 0:
            raise StreamProtocolError()
        delta = choice.get("delta")
        if not isinstance(delta, dict) or set(delta) - {"role", "content", "reasoning_content", "tool_calls"}:
            raise StreamProtocolError("MODEL_CAPABILITY_UNAVAILABLE")
        if delta.get("role", "assistant") != "assistant":
            raise StreamProtocolError()
        for key in ("content", "reasoning_content"):
            text = delta.get(key)
            if text is not None:
                if not isinstance(text, str):
                    raise StreamProtocolError()
                self.message[key] = self.message.get(key, "") + text
        calls = delta.get("tool_calls")
        if calls is not None:
            if not isinstance(calls, list) or len(calls) > 6:
                raise StreamProtocolError("MODEL_TOOL_CALL_LIMIT")
            for fragment in calls:
                self._call_fragment(fragment)
        finish = choice.get("finish_reason")
        if finish is not None:
            if finish not in ("stop", "tool_calls", "length", "content_filter"):
                raise StreamProtocolError("MODEL_CAPABILITY_UNAVAILABLE")
            self.finish_reason = finish
            self.terminal_seen = True

    def _call_fragment(self, fragment: Any) -> None:
        if not isinstance(fragment, dict) or set(fragment) - {"index", "id", "type", "function"}:
            raise StreamProtocolError()
        index = fragment.get("index")
        if type(index) is not int or not 0 <= index < 6:
            raise StreamProtocolError("MODEL_TOOL_CALL_LIMIT")
        call = self.calls.setdefault(index, {"id": None, "type": "function", "function": {"name": "", "arguments": ""}})
        if fragment.get("type", "function") != "function":
            raise StreamProtocolError("MODEL_CAPABILITY_UNAVAILABLE")
        identifier = fragment.get("id")
        if identifier is not None:
            if not isinstance(identifier, str) or not identifier or call["id"] not in (None, identifier):
                raise StreamProtocolError("MODEL_STREAM_IDENTITY_CHANGED")
            call["id"] = identifier
        function = fragment.get("function", {})
        if not isinstance(function, dict) or set(function) - {"name", "arguments"}:
            raise StreamProtocolError()
        for key in ("name", "arguments"):
            part = function.get(key)
            if part is not None:
                if not isinstance(part, str):
                    raise StreamProtocolError()
                call["function"][key] += part

    def snapshot(self) -> dict[str, Any]:
        response = deepcopy(self.response)
        if self.profile == "deepseek.chat-completions.v1":
            message = deepcopy(self.message)
            if self.calls:
                message["tool_calls"] = [deepcopy(self.calls[index]) for index in sorted(self.calls)]
            response.update(id=self.response_id, model=self.model, object="chat.completion", choices=[{
                "index": 0, "message": message, "finish_reason": self.finish_reason,
            }])
        return response

    def finish(self) -> None:
        if not self.terminal_seen or (self.profile == "deepseek.chat-completions.v1" and not self.done_seen):
            raise StreamProtocolError("MODEL_STREAM_INCOMPLETE")
        if self.calls and set(self.calls) != set(range(len(self.calls))):
            raise StreamProtocolError("MODEL_STREAM_TOOL_INDEX_INVALID")


def _contains_secret(value: Any, secret: str) -> bool:
    if isinstance(value, str):
        return secret in value
    if isinstance(value, list):
        return any(_contains_secret(item, secret) for item in value)
    if isinstance(value, dict):
        return any(secret in key or _contains_secret(item, secret) for key, item in value.items())
    return False


def verify_stream_replay(profile: str, raw: bytes, expected: dict[str, Any]) -> None:
    from openai._streaming import SSEDecoder

    reducer = StreamReducer(profile)
    try:
        for event in SSEDecoder().iter_bytes(iter((raw,))):
            reducer.feed(event.data, event.event)
            if reducer.done_seen or (profile == "openai.responses.v1" and reducer.terminal_seen):
                break
        reducer.finish()
        if reducer.snapshot() != expected:
            raise StreamProtocolError("MODEL_CONTINUATION_INVALID")
    except (UnicodeError, StreamProtocolError):
        raise StreamProtocolError("MODEL_CONTINUATION_INVALID") from None
