"""Opt-in ChatModel invocation within the existing single-request HTTP owner.

Fixed request bytes and raw completion evidence stay authoritative. ChatModels
own SDK invocation and chunk conversion; their normalized messages never grant
tool execution or replace native usage evidence.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from copy import deepcopy
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
import json
from typing import TYPE_CHECKING, Any

import httpx

from contracts.validation import ContractError, loads
from devflow.application.models.ports import JsonObject, ModelBinding
from devflow.application.models.request_projection import project_wire_request
from .sdk_transport import OpenAISDKTransport, ProviderTransportError, _CloseOnce, _close_joined
from .streaming import StreamCancelled, StreamProtocolError, StreamReducer, StreamResponse

if TYPE_CHECKING:
    from openai import AsyncOpenAI
    from langchain_openai.chat_models.base import BaseChatOpenAI


ADAPTER_VERSION = "langchain_models_v1"
_VERSIONS = {"langchain-openai": "1.8.7", "langchain-deepseek": "1.2.1",
             "langchain-core": "1.9.1", "openai": "2.54.0", "httpx": "0.29.0"}


def require_langchain_versions() -> None:
    try:
        actual = {package: version(package) for package in _VERSIONS}
    except PackageNotFoundError:
        raise ProviderTransportError("MODEL_CAPABILITY_UNAVAILABLE") from None
    if actual != _VERSIONS:
        raise ProviderTransportError("MODEL_CAPABILITY_UNAVAILABLE")


class _Exchange:
    def __init__(self, binding: ModelBinding, payload: JsonObject, streaming: bool, maximum: int) -> None:
        self.expected = project_wire_request(payload, streaming=streaming)
        self.expected_bytes = json.dumps(self.expected, ensure_ascii=False, separators=(",", ":"),
                                         allow_nan=False).encode("utf-8")
        self.endpoint = httpx.URL(binding.endpoint.rstrip("/") + (
            "/responses" if binding.profile["api_profile"] == "openai.responses.v1" else "/chat/completions"))
        self.maximum = maximum
        self.raw = bytearray()
        self.truncated = False
        self.requests = 0
        self.success = False
        self.content_type = ""
        self.body_complete = False
        self.response_close: _CloseOnce | None = None

    def append(self, content: bytes) -> None:
        remaining = self.maximum - len(self.raw)
        self.raw.extend(content[:remaining])
        if len(content) > remaining:
            self.truncated = True
            raise ProviderTransportError("MODEL_PAYLOAD_TOO_LARGE")


class _CapturedStream(httpx.AsyncByteStream):
    def __init__(self, stream: httpx.AsyncByteStream, exchange: _Exchange) -> None:
        self.stream, self.exchange = stream, exchange
        self.cleanup = _CloseOnce(stream)

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for content in self.stream:
            self.exchange.append(content)
            yield content
        self.exchange.body_complete = True

    async def aclose(self) -> None:
        await self.cleanup.aclose()


class _CapturedTransport(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport | None) -> None:
        self.inner = inner
        self.exchange: _Exchange | None = None
        self.response_close: _CloseOnce | None = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        exchange = self.exchange
        if (exchange is None or exchange.requests or request.method != "POST"
                or request.url != exchange.endpoint):
            raise ProviderTransportError("MODEL_REQUEST_PROJECTION_MISMATCH")
        try:
            body = loads(request.content)
        except ContractError:
            raise ProviderTransportError("MODEL_REQUEST_PROJECTION_MISMATCH") from None
        # Canonical comparison preserves JSON types, unlike dict equality.
        from devflow.tools.validation import canonical_bytes
        if (len(request.content) != len(exchange.expected_bytes)
                or canonical_bytes(body, 8 * 1024 * 1024) != canonical_bytes(exchange.expected, 8 * 1024 * 1024)):
            raise ProviderTransportError("MODEL_REQUEST_PROJECTION_MISMATCH")
        exchange.requests += 1
        if self.inner is None:
            self.inner = httpx.AsyncHTTPTransport(retries=0, trust_env=False)
        response = await self.inner.handle_async_request(request)
        exchange.success = 200 <= response.status_code < 300
        exchange.content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if not isinstance(response.stream, httpx.AsyncByteStream):
            raise ProviderTransportError("MODEL_RESPONSE_INVALID")
        captured = _CapturedStream(response.stream, exchange)
        exchange.response_close = captured.cleanup
        self.response_close = captured.cleanup
        return httpx.Response(response.status_code, headers=response.headers,
            stream=captured, extensions=response.extensions)

    async def aclose(self) -> None:
        try:
            if self.response_close is not None:
                await self.response_close.aclose()
        finally:
            if self.inner is not None:
                await self.inner.aclose()


def _chat_model(client: AsyncOpenAI, binding: ModelBinding, secret: str, payload: JsonObject) -> BaseChatOpenAI:
    from langchain_deepseek import ChatDeepSeek
    from langchain_openai import ChatOpenAI
    from pydantic import PrivateAttr

    class FixedRequest:
        _devflow_payload: JsonObject

        def _get_request_payload(self, input_: Any, *, stop: Any = None, **kwargs: Any) -> JsonObject:
            if stop is not None or set(kwargs) - {"stream"}:
                raise ProviderTransportError("MODEL_REQUEST_PROJECTION_MISMATCH")
            return {**deepcopy(self._devflow_payload), "stream": kwargs.get("stream", False)}

    class Responses(FixedRequest, ChatOpenAI):
        _devflow_payload: JsonObject = PrivateAttr(default_factory=dict)

    class Completions(FixedRequest, ChatDeepSeek):
        _devflow_payload: JsonObject = PrivateAttr(default_factory=dict)

    options: dict[str, Any] = {"model": binding.profile["model_id"], "api_key": secret,
        "base_url": binding.endpoint, "max_retries": 0, "cache": False,
        "root_async_client": client, "async_client": client.chat.completions,
        # An unavailable sync client prevents implicit allocation or sync I/O.
        "client": object(), "stream_usage": False, "stream_chunk_timeout": None,
        "callbacks": [], "output_version": "responses/v1" if binding.profile["provider_id"] == "openai" else "v0"}
    model = (Responses(**options, use_responses_api=True, use_previous_response_id=False)
             if binding.profile["api_profile"] == "openai.responses.v1" else Completions(**options))
    model._devflow_payload = deepcopy(payload)
    return model


class LangChainTransport(OpenAISDKTransport):
    """Candidate transport; explicit construction never switches an existing Run."""

    _adapter_version = ADAPTER_VERSION

    def __init__(self, *, http_transport: httpx.AsyncBaseTransport | None = None,
                 max_response_bytes: int = 8 * 1024 * 1024, streaming: bool = False,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        require_langchain_versions()
        self._capture = _CapturedTransport(http_transport)
        super().__init__(http_transport=self._capture, max_response_bytes=max_response_bytes,
                         streaming=streaming, clock=clock)

    @property
    def supplied_http_transport(self) -> httpx.AsyncBaseTransport | None:
        """The actual inner transport, allowing dispatch to recheck injection identity."""
        return self._capture.inner

    async def send(self, binding: ModelBinding, secret: str, payload: JsonObject, *, timeout: float) -> JsonObject | StreamResponse:
        if binding.profile["adapter_version"] != self._adapter_version:
            raise ProviderTransportError("MODEL_BINDING_MISMATCH")
        if self._capture.exchange is not None:
            raise ProviderTransportError("MODEL_PROVIDER_BUSY")
        exchange = _Exchange(binding, payload, self._streaming, self._max_response_bytes)
        self._capture.exchange = exchange
        try:
            return await super().send(binding, secret, payload, timeout=timeout)
        finally:
            self._capture.exchange = None

    async def _invoke(self, client: AsyncOpenAI, binding: ModelBinding, payload: JsonObject,
                      secret: str, *, timeout: float) -> JsonObject | StreamResponse:
        from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError
        from langchain_core.messages import AIMessageChunk
        from langchain_openai.chat_models.base import BaseChatOpenAI

        exchange = self._capture.exchange
        assert exchange is not None
        options = deepcopy(payload)
        if self._streaming and binding.profile["api_profile"] == "deepseek.chat-completions.v1":
            options["stream_options"] = {"include_usage": True}
        model = _chat_model(client, binding, secret, options)
        error_code = None
        cancelled = False
        try:
            try:
                # The protected ChatModel invocation skips ambient callback hooks.
                async with asyncio.timeout(timeout):
                    if self._streaming:
                        # Own the actual package generator, including its finally;
                        # its outer forwarding generators do not join early close.
                        stream = (model._astream_responses([], run_manager=None)
                                  if binding.profile["api_profile"] == "openai.responses.v1"
                                  else BaseChatOpenAI._astream(model, [], run_manager=None))
                        if not isinstance(stream, AsyncGenerator):
                            raise ProviderTransportError("MODEL_CAPABILITY_UNAVAILABLE")
                        try:
                            async for chunk in stream:
                                if (binding.profile["api_profile"] == "openai.responses.v1"
                                        and isinstance(chunk.message, AIMessageChunk)
                                        and chunk.message.chunk_position == "last"):
                                    break
                        finally:
                            await _close_joined(stream)
                    else:
                        await model._agenerate([], run_manager=None)
            finally:
                # SDK error-body reads can fail before its stream context exists.
                if exchange.response_close is not None:
                    await exchange.response_close.aclose()
        except APIStatusError:
            raise
        except asyncio.CancelledError:
            if not self._streaming:
                raise
            cancelled, error_code = True, "MODEL_CANCELLED"
        except (APITimeoutError, httpx.TimeoutException, TimeoutError):
            if not self._streaming:
                raise ProviderTransportError("MODEL_TIMEOUT") from None
            error_code = "MODEL_TIMEOUT"
        except (ProviderTransportError, APIConnectionError, httpx.TransportError) as error:
            source: BaseException = error
            # ChatModels wrap the SDK's connection error once more.
            while isinstance(source, APIConnectionError) and source.__cause__ is not None:
                source = source.__cause__
            if not self._streaming:
                if isinstance(source, ProviderTransportError):
                    raise source from None
                raise
            error_code = source.code if isinstance(source, ProviderTransportError) else "MODEL_CONNECTION_ERROR"
        except (APIError, ValueError, TypeError, KeyError, AttributeError, IndexError):
            if self._streaming:
                error_code = "MODEL_STREAM_INVALID"
            elif not (exchange.success and exchange.body_complete):
                error_code = "MODEL_RESPONSE_INVALID"
        if not self._streaming:
            if error_code:
                raise ProviderTransportError(error_code)
            try:
                document = loads(bytes(exchange.raw))
            except ContractError:
                raise ProviderTransportError("MODEL_RESPONSE_INVALID") from None
            if not isinstance(document, dict):
                raise ProviderTransportError("MODEL_RESPONSE_INVALID")
            return document
        evidence = self._evidence(binding, exchange, secret, error_code)
        if cancelled:
            raise StreamCancelled(evidence)
        return evidence

    @staticmethod
    def _evidence(binding: ModelBinding, exchange: _Exchange, secret: str, error_code: str | None) -> StreamResponse:
        from openai._streaming import SSEDecoder

        reducer = StreamReducer(binding.profile["api_profile"])
        if exchange.success and exchange.content_type != "text/event-stream":
            error_code = "MODEL_STREAM_CONTENT_TYPE_INVALID"
        else:
            try:
                for event in SSEDecoder().iter_bytes(iter((bytes(exchange.raw),))):
                    reducer.feed(event.data, event.event, forbidden_secret=secret)
                    if reducer.done_seen or (binding.profile["api_profile"] == "openai.responses.v1" and reducer.terminal_seen):
                        break
                if error_code is None:
                    reducer.finish()
            except StreamProtocolError as error:
                error_code = error.code
            except (ValueError, UnicodeError):
                error_code = "MODEL_STREAM_INVALID"
        return StreamResponse(reducer.snapshot(), bytes(exchange.raw), reducer.terminal_seen,
                              reducer.done_seen, error_code, exchange.truncated)
