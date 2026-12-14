"""Official OpenAI SDK transport with no automatic retry or redirect."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from datetime import datetime, timezone
import json
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    import httpx
    from openai import AsyncOpenAI
    from openai._response import AsyncAPIResponse

from contracts.validation import ContractError, loads
from devflow.application.models.ports import JsonObject, ModelBinding
from devflow.runtime.ports.model_retry import RetryAfter
from .retry_advice import parse_retry_after
from .streaming import StreamCancelled, StreamProtocolError, StreamReducer, StreamResponse


class AsyncClosable(Protocol):
    async def aclose(self) -> None: ...


async def _close_joined(resource: AsyncClosable) -> None:
    """Repeated caller cancellation cannot detach transport cleanup."""
    await _join_close(asyncio.create_task(resource.aclose()))


async def _join_close(task: asyncio.Task[None]) -> None:
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    task.result()
    if cancelled:
        raise asyncio.CancelledError


class _CloseOnce:
    def __init__(self, resource: AsyncClosable) -> None:
        self.resource = resource
        self.task: asyncio.Task[None] | None = None

    async def aclose(self) -> None:
        if self.task is None:
            self.task = asyncio.create_task(self.resource.aclose())
        await _join_close(self.task)


class ProviderTransportError(Exception):
    def __init__(self, code: str, *, retry_after: RetryAfter | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


class ResponseCancelled(asyncio.CancelledError):
    """A decoded response survived cancellation while its original client closed."""

    def __init__(self, response: JsonObject) -> None:
        super().__init__("Model response cancelled during client close")
        self.response = response


class OpenAISDKTransport:
    """A client belongs to exactly one request and is closed before returning."""

    def __init__(self, *, http_transport: httpx.AsyncBaseTransport | None = None,
                 max_response_bytes: int = 8 * 1024 * 1024, streaming: bool = False,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        if type(max_response_bytes) is not int or max_response_bytes < 1:
            raise ValueError("Invalid provider response limit")
        self._http_transport = http_transport
        self._max_response_bytes = max_response_bytes
        if type(streaming) is not bool:
            raise ValueError("Streaming mode must be explicit")
        self._streaming = streaming
        self._clock = clock
        self._closed = False
        self._http_close = _CloseOnce(http_transport) if http_transport is not None else None
        self._response_close: _CloseOnce | None = None

    async def send(
        self, binding: ModelBinding, secret: str, payload: JsonObject, *, timeout: float
    ) -> JsonObject | StreamResponse:
        if self._closed:
            raise ProviderTransportError("MODEL_PROVIDER_CLOSED")
        import httpx
        from openai import (
            APIConnectionError, APIResponseValidationError, APIStatusError,
            APITimeoutError, AsyncOpenAI,
        )

        maximum = self._max_response_bytes
        streaming = self._streaming
        clock = self._clock
        retry_after: RetryAfter | None = None
        received: JsonObject | StreamResponse | None = None
        response_body: BoundedStream | None = None
        owner = self

        class BoundedStream(httpx.AsyncByteStream):
            def __init__(self, stream: httpx.AsyncByteStream, *, captured: bool, retain: bool) -> None:
                self.stream = stream
                self.captured = captured
                self.retain = retain
                self.raw = bytearray()
                self.complete = False
                self.cleanup = _CloseOnce(stream)

            async def __aiter__(self) -> AsyncIterator[bytes]:
                size = 0
                async for chunk in self.stream:
                    size += len(chunk)
                    if size > maximum and not self.captured:
                        await self.cleanup.aclose()
                        raise ProviderTransportError("MODEL_PAYLOAD_TOO_LARGE")
                    if self.retain:
                        self.raw.extend(chunk)
                    yield chunk
                self.complete = True

            async def aclose(self) -> None:
                await self.cleanup.aclose()

        class BoundedTransport(httpx.AsyncBaseTransport):
            def __init__(self, inner: httpx.AsyncBaseTransport, cleanup: _CloseOnce) -> None:
                self.inner = inner
                self.cleanup = cleanup

            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                nonlocal retry_after, response_body
                response = await self.inner.handle_async_request(request)
                if response.status_code == 429 or 500 <= response.status_code <= 599:
                    retry_after = parse_retry_after(tuple(response.headers.get_list("retry-after")),
                        status_code=response.status_code, received_at=clock())
                if not isinstance(response.stream, httpx.AsyncByteStream):
                    raise ProviderTransportError("MODEL_RESPONSE_INVALID")
                captured = (
                    streaming and 200 <= response.status_code < 300
                    and response.headers.get("content-type", "").split(";", 1)[0].strip().lower() == "text/event-stream"
                )
                response_body = BoundedStream(response.stream, captured=captured,
                    retain=not streaming and 200 <= response.status_code < 300)
                owner._response_close = response_body.cleanup
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    await response_body.aclose()
                    raise ProviderTransportError("MODEL_RESPONSE_ENCODING_UNSUPPORTED")
                return httpx.Response(
                    response.status_code, headers=response.headers,
                    stream=response_body, extensions=response.extensions,
                )

            async def aclose(self) -> None:
                try:
                    if owner._response_close is not None:
                        await owner._response_close.aclose()
                finally:
                    await self.cleanup.aclose()

        try:
            inner = self._http_transport if self._http_transport is not None else httpx.AsyncHTTPTransport(retries=0)
            if self._http_transport is None:
                self._http_close = _CloseOnce(inner)
            assert self._http_close is not None
            transport = BoundedTransport(inner, self._http_close)
            async with httpx.AsyncClient(
                trust_env=False, follow_redirects=False, transport=transport,
                headers={"Accept-Encoding": "identity"},
            ) as http:
                async with AsyncOpenAI(
                    api_key=secret,
                    base_url=binding.endpoint,
                    max_retries=0,
                    timeout=timeout,
                    http_client=http,
                ) as client:
                    try:
                        received = await self._invoke(client, binding, payload, secret, timeout=timeout)
                    except StreamCancelled as error:
                        received = error.evidence
                        raise
                    return received
        except asyncio.CancelledError:
            # Context-manager exit can replace a completed return or an earlier
            # partial cancellation. Preserve facts only after its cleanup joins.
            cleanup = self._http_close.task if self._http_close is not None else None
            if (cleanup is None or not cleanup.done() or cleanup.cancelled()
                    or cleanup.exception() is not None):
                raise
            body_cleanup = self._response_close.task if self._response_close is not None else None
            if (body_cleanup is None or not body_cleanup.done() or body_cleanup.cancelled()
                    or body_cleanup.exception() is not None):
                raise
            # HTTPX closes the body before read() returns. Its original EOF and
            # joined close can therefore precede our decoded return value.
            if received is None and response_body is not None and response_body.retain and response_body.complete:
                try:
                    document = loads(bytes(response_body.raw))
                except ContractError:
                    raise asyncio.CancelledError from None
                if isinstance(document, dict):
                    received = document
            if isinstance(received, StreamResponse):
                raise StreamCancelled(replace(received, error_code="MODEL_CANCELLED")) from None
            if received is not None:
                raise ResponseCancelled(received) from None
            raise
        except (json.JSONDecodeError, UnicodeDecodeError, APIResponseValidationError):
            raise ProviderTransportError("MODEL_RESPONSE_INVALID") from None
        except APITimeoutError:
            raise ProviderTransportError("MODEL_TIMEOUT") from None
        except httpx.TimeoutException:
            raise ProviderTransportError("MODEL_TIMEOUT") from None
        except httpx.TransportError:
            raise ProviderTransportError("MODEL_CONNECTION_ERROR") from None
        except APIConnectionError as exc:
            if isinstance(exc.__cause__, ProviderTransportError):
                raise exc.__cause__ from None
            raise ProviderTransportError("MODEL_CONNECTION_ERROR") from None
        except APIStatusError as exc:
            code = {
                400: "MODEL_INVALID_REQUEST", 401: "MODEL_AUTHENTICATION_FAILED",
                403: "MODEL_PERMISSION_DENIED", 404: "MODEL_NOT_FOUND",
                408: "MODEL_TIMEOUT", 413: "MODEL_CONTEXT_LIMIT",
                429: "MODEL_RATE_LIMITED",
            }.get(exc.status_code, "MODEL_SERVICE_ERROR" if exc.status_code >= 500 else "MODEL_HTTP_ERROR")
            raise ProviderTransportError(code, retry_after=retry_after) from None

    async def _invoke(self, client: AsyncOpenAI, binding: ModelBinding, payload: JsonObject,
                      secret: str, *, timeout: float) -> JsonObject | StreamResponse:
        if self._streaming:
            return await self._read_stream(client, binding, payload, secret, timeout=timeout)
        method = client.responses if binding.profile["api_profile"] == "openai.responses.v1" else client.chat.completions
        async with method.with_streaming_response.create(**payload, stream=False) as response:
            # Decode before SDK model parsing can collapse duplicate members.
            try:
                document = loads(await response.read())
            except ContractError:
                raise ProviderTransportError("MODEL_RESPONSE_INVALID") from None
            if not isinstance(document, dict):
                raise ProviderTransportError("MODEL_RESPONSE_INVALID")
            return document

    async def _read_stream(self, client: AsyncOpenAI, binding: ModelBinding, payload: JsonObject,
                           secret: str, *, timeout: float) -> StreamResponse:
        import httpx
        # The pinned SDK decoder handles split UTF-8, comments and multiline SSE.
        # Iterating its high-level AsyncStream would hide [DONE] versus plain EOF.
        from openai._streaming import SSEDecoder

        profile = binding.profile["api_profile"]
        reducer = StreamReducer(profile)
        raw = bytearray()
        truncated = False

        def evidence(code: str | None = None) -> StreamResponse:
            return StreamResponse(reducer.snapshot(), bytes(raw), reducer.terminal_seen, reducer.done_seen, code, truncated)

        async def capture(response: AsyncAPIResponse[Any]) -> AsyncIterator[bytes]:
            nonlocal truncated
            async for chunk in response.iter_bytes():
                remaining = self._max_response_bytes - len(raw)
                raw.extend(chunk[:remaining])
                if len(chunk) > remaining:
                    truncated = True
                    raise StreamProtocolError("MODEL_PAYLOAD_TOO_LARGE")
                yield chunk

        method = client.responses if profile == "openai.responses.v1" else client.chat.completions
        options = dict(payload)
        if profile == "deepseek.chat-completions.v1":
            options["stream_options"] = {"include_usage": True}
        try:
            async with asyncio.timeout(timeout):
                async with method.with_streaming_response.create(**options, stream=True) as response:
                    if response.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "text/event-stream":
                        raise StreamProtocolError("MODEL_STREAM_CONTENT_TYPE_INVALID")
                    async for event in SSEDecoder().aiter_bytes(capture(response)):
                        reducer.feed(event.data, event.event, forbidden_secret=secret)
                        if reducer.done_seen or (profile == "openai.responses.v1" and reducer.terminal_seen):
                            break
                    reducer.finish()
            return evidence()
        except asyncio.CancelledError:
            raise StreamCancelled(evidence("MODEL_CANCELLED")) from None
        except TimeoutError:
            return evidence("MODEL_TIMEOUT")
        except httpx.TimeoutException:
            return evidence("MODEL_TIMEOUT")
        except httpx.TransportError:
            return evidence("MODEL_CONNECTION_ERROR")
        except ProviderTransportError as exc:
            return evidence(exc.code)
        except StreamProtocolError as exc:
            return evidence(exc.code)
        except (UnicodeError, ValueError):
            return evidence("MODEL_STREAM_INVALID")

    async def aclose(self) -> None:
        self._closed = True
        try:
            if self._response_close is not None:
                await self._response_close.aclose()
        finally:
            if self._http_close is not None:
                await self._http_close.aclose()
