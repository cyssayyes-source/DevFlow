"""Explicit, asynchronous use of the official Langfuse OTLP API.

The generated API client creates no tracer, background queue or worker. All
business facts and lifecycle limits belong to the caller, never to the SDK.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timezone
from importlib.metadata import version
import ipaddress
import json
import math
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from devflow.integrations.telemetry.ports import TelemetryEvent
from devflow.runtime.telemetry import event_bytes, event_id, observation_id, trace_id

if TYPE_CHECKING:
    import httpx
    OtelResourceSpan = Any


SDK_VERSION = "5.3.0"
MAX_RESPONSE_BYTES = 65536
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_METADATA_FIELDS = (
    "run_id", "kind", "entity_id", "revision", "phase", "occurred_at", "identity_at",
    "parent_kind", "parent_id", "execution_epoch", "graph_segment_id", "node",
    "model_step_id", "attempt_id", "call_id", "wait_id", "provider", "model",
    "profile", "error_code", "adopted", "started_at", "ended_at", "duration_ms",
)
_QUEUE_RECEIPT_FIELDS = frozenset({
    "name", "data", "opts", "id", "progress", "returnvalue", "stacktrace", "priority",
    "attemptsStarted", "attemptsMade", "stalledCounter", "timestamp", "queueQualifiedName",
})


class TelemetryExportError(RuntimeError):
    """A fixed diagnostic code; remote response bodies must not reach logs."""


def _accepted_receipt(body: dict[str, object]) -> bool:
    if not body:
        return True
    # Langfuse 4.94.0 returns its BullMQ enqueue receipt on this OTLP route.
    # This attests queue acceptance only; never log its embedded auth payload.
    if set(body) != _QUEUE_RECEIPT_FIELDS or body.get("name") != "otel-ingestion-job":
        return False
    if not isinstance(body.get("id"), str) or not body["id"]:
        return False
    if body.get("returnvalue") is not None or body.get("stacktrace") is not None:
        return False
    if not isinstance(body.get("opts"), dict) or not isinstance(body.get("queueQualifiedName"), str):
        return False
    for field in ("progress", "priority", "attemptsStarted", "attemptsMade", "stalledCounter", "timestamp"):
        value = body.get(field)
        if type(value) is not int or value < 0:
            return False
    data = body.get("data")
    if not isinstance(data, dict) or set(data) != {"id", "timestamp", "name", "payload"}:
        return False
    if data.get("name") != "otel-ingestion-job" or not all(isinstance(data.get(key), str) and data[key] for key in ("id", "timestamp")):
        return False
    # The queued payload is private server state, not an acknowledgement schema.
    return isinstance(data.get("payload"), dict)


def _validate_configuration(endpoint: str, public_key: str, secret_key: str, timeout: float) -> None:
    if type(endpoint) is not str or len(endpoint) > 2048 or any(ord(c) <= 32 for c in endpoint):
        raise ValueError("Invalid telemetry endpoint")
    url = urlsplit(endpoint)
    if not url.hostname or url.username is not None or url.password is not None or url.query or url.fragment:
        raise ValueError("Invalid telemetry endpoint")
    try:
        url.port
    except ValueError:
        raise ValueError("Invalid telemetry endpoint") from None
    try:
        loopback = ipaddress.ip_address(url.hostname).is_loopback
    except ValueError:
        loopback = url.hostname == "localhost"
    if url.scheme != "https" and not (url.scheme == "http" and loopback):
        raise ValueError("Telemetry endpoint requires HTTPS")
    for value in (public_key, secret_key):
        if type(value) is not str or not 1 <= len(value) <= 512 or any(not 33 <= ord(c) <= 126 for c in value):
            raise ValueError("Invalid telemetry credential")
    if ":" in public_key:
        raise ValueError("Invalid telemetry credential")
    if type(timeout) not in (float, int) or not math.isfinite(timeout) or not 0 < timeout <= 30:
        raise ValueError("Invalid telemetry timeout")


def _nano_timestamp(value: str) -> str:
    instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    delta = instant - _EPOCH
    nanos = ((delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds) * 1000
    if not 0 <= nanos <= 18446744073709551615:
        raise ValueError("Invalid telemetry timestamp range")
    return str(nanos)


def _bounded_transport(transport: httpx.AsyncBaseTransport) -> httpx.AsyncBaseTransport:
    import httpx

    class BoundedStream(httpx.AsyncByteStream):
        def __init__(self, stream: httpx.AsyncByteStream) -> None:
            self.stream = stream

        async def __aiter__(self) -> AsyncIterator[bytes]:
            size = 0
            try:
                async for chunk in self.stream:
                    size += len(chunk)
                    if size > MAX_RESPONSE_BYTES:
                        raise TelemetryExportError("response_limit")
                    yield chunk
            finally:
                await self.stream.aclose()

        async def aclose(self) -> None:
            await self.stream.aclose()

    class BoundedTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            response = await transport.handle_async_request(request)
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                await response.aclose()
                raise TelemetryExportError("encoded_response")
            if not isinstance(response.stream, httpx.AsyncByteStream):
                await response.aclose()
                raise TelemetryExportError("invalid_response_stream")
            return httpx.Response(
                response.status_code, headers=response.headers,
                stream=BoundedStream(response.stream), extensions=response.extensions,
            )

        async def aclose(self) -> None:
            await transport.aclose()

    return BoundedTransport()


def _resource(event: TelemetryEvent) -> OtelResourceSpan:
    from langfuse.api.opentelemetry import (  # type: ignore[import-not-found]
        OtelAttribute, OtelAttributeValue, OtelResource, OtelResourceSpan,
        OtelScope, OtelScopeSpan, OtelSpan,
    )

    event_bytes(event)
    metadata: dict[str, object] = {
        key: getattr(event, key)
        for key in _METADATA_FIELDS
        if getattr(event, key) is not None
    }
    metadata.update(schema_version=1, event_id=event_id(event), cost_quality="unknown")
    if event.usage is not None:
        metadata.update(
            usage_input_tokens=event.usage.input_tokens,
            usage_output_tokens=event.usage.output_tokens,
            usage_cached_input_tokens=event.usage.cached_input_tokens,
            usage_measurement_quality=event.usage.measurement_quality,
        )
    attributes = [
        OtelAttribute(
            key="langfuse.observation.metadata." + key,
            value=OtelAttributeValue(string_value=json.dumps(value, separators=(",", ":"))),
        )
        for key, value in metadata.items()
    ]
    observation_type = {"model": "generation", "tool": "tool"}.get(event.kind, "span")
    attributes.append(OtelAttribute(
        key="langfuse.observation.type", value=OtelAttributeValue(string_value=observation_type),
    ))
    attributes.append(OtelAttribute(
        key="langfuse.trace.name", value=OtelAttributeValue(string_value="devflow.run"),
    ))
    usage = event.usage
    if usage is not None and usage.input_tokens is not None and usage.output_tokens is not None:
        # Cached input is already included in input; preserve it in metadata.
        attributes.append(OtelAttribute(
            key="langfuse.observation.usage_details",
            value=OtelAttributeValue(string_value=json.dumps({
                "input": usage.input_tokens, "output": usage.output_tokens,
                "total": usage.input_tokens + usage.output_tokens,
            }, separators=(",", ":"))),
        ))
    if event.error_code is not None:
        attributes.append(OtelAttribute(
            key="langfuse.observation.level", value=OtelAttributeValue(string_value="ERROR"),
        ))
    parent = None
    if event.parent_kind is not None and event.parent_id is not None:
        parent = observation_id(event.run_id, event.parent_kind, event.parent_id)
    span = OtelSpan(
        trace_id=trace_id(event.run_id),
        span_id=observation_id(event.run_id, event.kind, event.entity_id),
        parent_span_id=parent, name="devflow." + event.kind, kind=1,
        start_time_unix_nano=_nano_timestamp(event.identity_at),
        end_time_unix_nano=_nano_timestamp(event.ended_at or event.occurred_at),
        attributes=attributes, status={},
    )
    return OtelResourceSpan(
        resource=OtelResource(attributes=[OtelAttribute(
            key="service.name", value=OtelAttributeValue(string_value="devflow"),
        )]),
        scope_spans=[OtelScopeSpan(
            scope=OtelScope(name="langfuse-sdk-devflow", version=SDK_VERSION), spans=[span],
        )],
    )


class LangfuseSdkExporter:
    """One owned HTTP connection, no SDK buffering, no hidden SDK retries."""

    def __init__(
        self, *, endpoint: str, public_key: str, secret_key: str,
        request_timeout: float = 1.0,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        _validate_configuration(endpoint, public_key, secret_key, request_timeout)
        if version("langfuse") != SDK_VERSION:
            raise ValueError("Unsupported Langfuse SDK version")
        import httpx
        from langfuse.api.client import AsyncLangfuseAPI  # type: ignore[import-not-found]

        limits = httpx.Limits(max_connections=1, max_keepalive_connections=1)
        transport = http_transport if http_transport is not None else httpx.AsyncHTTPTransport(
            limits=limits, retries=0, trust_env=False,
        )
        self._http = httpx.AsyncClient(
            transport=_bounded_transport(transport), limits=limits,
            timeout=request_timeout, follow_redirects=False, trust_env=False,
            headers={"Accept-Encoding": "identity"},
        )
        self._api = AsyncLangfuseAPI(
            base_url=endpoint.rstrip("/"), username=public_key, password=secret_key,
            x_langfuse_sdk_name="python", x_langfuse_sdk_version=SDK_VERSION,
            headers={"x-langfuse-ingestion-version": "4"},
            timeout=request_timeout, follow_redirects=False, httpx_client=self._http,
        )
        self._timeout = request_timeout

    async def export(self, event: TelemetryEvent) -> None:
        if self._http.is_closed:
            raise TelemetryExportError("closed")
        resource = _resource(event)
        try:
            response = await self._api.opentelemetry.export_traces(
                resource_spans=[resource],
                request_options={"max_retries": 0, "timeout_in_seconds": self._timeout},
            )
            if not _accepted_receipt(response.model_dump()):
                raise TelemetryExportError("partial_or_unexpected_response")
        except Exception:
            # SDK exceptions include response text and URLs. Retain only a code.
            raise TelemetryExportError("export_failed") from None

    async def aclose(self) -> None:
        await self._http.aclose()
