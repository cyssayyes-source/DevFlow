"""Official OpenAI SDK transport with no automatic retry or redirect."""

from __future__ import annotations

import json

from devflow.runtime.ports.model import JsonObject, ModelBinding


class ProviderTransportError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class OpenAISDKTransport:
    """A client belongs to exactly one request and is closed before returning."""

    def __init__(self, *, http_transport=None, max_response_bytes: int = 8 * 1024 * 1024) -> None:
        if type(max_response_bytes) is not int or max_response_bytes < 1:
            raise ValueError("Invalid provider response limit")
        self._http_transport = http_transport
        self._max_response_bytes = max_response_bytes

    async def send(
        self, binding: ModelBinding, secret: str, payload: JsonObject, *, timeout: float
    ) -> JsonObject:
        import httpx
        from openai import (
            APIConnectionError, APIResponseValidationError, APIStatusError,
            APITimeoutError, AsyncOpenAI,
        )

        maximum = self._max_response_bytes

        class BoundedStream(httpx.AsyncByteStream):
            def __init__(self, stream) -> None:
                self.stream = stream

            async def __aiter__(self):
                size = 0
                async for chunk in self.stream:
                    size += len(chunk)
                    if size > maximum:
                        raise ProviderTransportError("MODEL_PAYLOAD_TOO_LARGE")
                    yield chunk

            async def aclose(self) -> None:
                await self.stream.aclose()

        class BoundedTransport(httpx.AsyncBaseTransport):
            def __init__(self, inner) -> None:
                self.inner = inner

            async def handle_async_request(self, request):
                response = await self.inner.handle_async_request(request)
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    await response.aclose()
                    raise ProviderTransportError("MODEL_RESPONSE_ENCODING_UNSUPPORTED")
                return httpx.Response(
                    response.status_code, headers=response.headers,
                    stream=BoundedStream(response.stream), extensions=response.extensions,
                )

            async def aclose(self) -> None:
                await self.inner.aclose()

        try:
            transport = BoundedTransport(self._http_transport or httpx.AsyncHTTPTransport(retries=0))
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
                    if binding.profile["api_profile"] == "openai.responses.v1":
                        response = await client.responses.create(**payload, stream=False)
                    else:
                        response = await client.chat.completions.create(**payload, stream=False)
                    if not hasattr(response, "model_dump"):
                        raise ProviderTransportError("MODEL_RESPONSE_INVALID")
                    return response.model_dump(mode="json", exclude_unset=True)
        except (json.JSONDecodeError, UnicodeDecodeError, APIResponseValidationError):
            raise ProviderTransportError("MODEL_RESPONSE_INVALID") from None
        except APITimeoutError:
            raise ProviderTransportError("MODEL_TIMEOUT") from None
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
            raise ProviderTransportError(code) from None

    async def aclose(self) -> None:
        pass
