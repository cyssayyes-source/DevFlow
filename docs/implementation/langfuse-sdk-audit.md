# Langfuse SDK audit

Date: 2026-12-07. Scope: L0/L1 SDK selection and actual implementation inspection.
No project credentials were read and no real Langfuse or model request was sent.

## Version evidence

Official [PyPI metadata](https://pypi.org/pypi/langfuse/json) returned `5.3.0`.
The official [v5.3.0 release](https://github.com/langfuse/langfuse-python/releases/tag/v5.3.0)
was published `2026-12-02T09:07:09Z`. Python requirement is `>=3.11,<4.0`,
compatible with the repository's Python 3.12/3.13 range. The tested interpreter
is CPython 3.12.14; the same 13 SDK tests also passed under Python 3.13.9.

The [version-specific PyPI response](https://pypi.org/pypi/langfuse/5.3.0/json)
declares these release-file SHA-256 values for A's lock verification:

- `langfuse-5.3.0-py3-none-any.whl`: `06a9c8971116227394d44f4d616b3c4c21508213b72d4802f0eaa8da96badbce`
- `langfuse-5.3.0.tar.gz`: `be20e84c01e4b1fd9a38116160ec5fe1c925f8e79d79006913575a84e08af669`

Created an isolated `.local/langfuse-sdk-audit` environment, without modifying
the project environment, `pyproject.toml`, or `uv.lock`:

```powershell
uv venv .local/langfuse-sdk-audit --python 3.12
uv pip install --python .local/langfuse-sdk-audit/Scripts/python.exe langfuse==5.3.0
```

The selected optional dependency for A to lock is `langfuse==5.3.0` plus
`httpx==0.29.0`, which is already the agent optional dependency. SDK metadata:

| Dependency | SDK range | Isolated resolution |
| --- | --- | --- |
| httpx | >=0.15.4,<1.0 | 0.29.0 |
| pydantic | >=2,<3 | 2.14.4 |
| backoff | >=1.10.0 | 2.2.1 |
| wrapt | >=1.14,<3 | 2.5.2 |
| packaging | >=23.2,<27.0 | 26.4 |
| opentelemetry-api | >=1.45.0,<2 | 1.46.1 |
| opentelemetry-sdk | >=1.45.0,<2 | 1.46.1 |
| opentelemetry-exporter-otlp-proto-http | >=1.45.0,<2 | 1.46.1 |
| typing-extensions | >=4.12.2,<5 | 4.16.0 |

Additional resolved runtime packages were annotated-types 0.8.0, anyio 4.16.0,
certifi 2026.11.20, charset-normalizer 3.5.3, googleapis-common-protos 1.76.0,
h11 0.16.0, httpcore 1.0.9, idna 3.21, opentelemetry-exporter-http-transport
0.67b1, opentelemetry-exporter-otlp-common 0.67b1,
opentelemetry-exporter-otlp-proto-common 1.46.1, opentelemetry-proto 1.46.1,
opentelemetry-semantic-conventions 0.67b1, protobuf 7.36.2,
pydantic-core 2.50.5, requests 2.34.2, typing-inspection 0.4.5 and urllib3 2.8.0.
This is isolated resolution evidence, not a substitute for A's shared lock.

## API and lifecycle findings

Inspected the installed v5.3.0 sources, equivalent to the official
[client](https://github.com/langfuse/langfuse-python/blob/v5.3.0/langfuse/_client/client.py),
[resource manager](https://github.com/langfuse/langfuse-python/blob/v5.3.0/langfuse/_client/resource_manager.py),
[span processor](https://github.com/langfuse/langfuse-python/blob/v5.3.0/langfuse/_client/span_processor.py)
and [generated API](https://github.com/langfuse/langfuse-python/blob/v5.3.0/langfuse/api/client.py).

- High-level `Langfuse(...)` reads `LANGFUSE_*` defaults, creates a project-keyed
  resource-manager singleton, a BatchSpanProcessor, media and score consumers,
  and an `atexit` callback. Media/score queues each allow 100,000 items. Passing
  `media_upload_thread_count=0` does not disable media threads because the SDK
  uses `value or default`. Media disabling is environment based.
- High-level `flush()` and `shutdown()` accept no deadline. The resource manager
  uses queue `join()` and consumer `join()` without a timeout. Shutdown calls
  flush and joins media/score consumers; the inspected method does not itself
  close both HTTP clients or shut down the supplied TracerProvider. Reusing the
  global provider can also collect unrelated instrumentation and host/resource
  defaults. An outer timeout cannot stop those background resources.
- Selected surface: `from langfuse.api.client import AsyncLangfuseAPI` and
  `from langfuse.api.opentelemetry import OtelResourceSpan, ...`. These are the
  official SDK's generated API and OTLP models, also used by the high-level
  client. Some generated examples show `from langfuse import LangfuseAPI`, but
  that name is not exported at package root in the tested version.
- `AsyncLangfuseAPI.opentelemetry.export_traces(resource_spans=...,
  request_options={"max_retries": 0, "timeout_in_seconds": ...})` performs one
  async HTTP call to `api/public/otel/v1/traces`, with SDK serialization and
  authentication. No OTel provider, queue, consumer, callback or `atexit` hook
  is created by constructing this client. The caller owns the supplied HTTP
  client's `aclose()` lifecycle.
- Generated API defaults permit redirects and two HTTP-status retries. Retry
  delays can use `Retry-After` up to 60 seconds. The implementation supplies its
  own client with redirects/proxy-environment use disabled and passes zero
  retries for each request. There is no hidden SDK retry on connection errors.
- The normal high-level OTLP path sends `x-langfuse-ingestion-version: 4`.
  Our generated API call supplies the same header explicitly.
- Generated OTLP response models allow arbitrary extra response fields. A 2xx
  result carrying OTLP partial success is not sufficient success evidence; the
  adapter rejects unknown or partial-success bodies. The later real-target
  round added recognition of the observed 4.94.0 BullMQ enqueue receipt shape,
  which is acceptance only, never durable-readback evidence. Its private payload
  is not logged. See [target evidence](langfuse-target-evidence.md).

## Remote identity and update evidence

Server source was inspected at fixed commit
[`3f5a1bec99be5aadb5b46d95e91bd380faf77052`](https://github.com/langfuse/langfuse/tree/3f5a1bec99be5aadb5b46d95e91bd380faf77052),
whose commit timestamp is 2026-12-04T17:36:12Z. This does not establish which
version a future configured target runs.

The [legacy ingestion route](https://github.com/langfuse/langfuse/blob/3f5a1bec99be5aadb5b46d95e91bd380faf77052/web/src/pages/api/public/ingestion.ts)
can refuse trace/observation writes in events-only mode and after cutoff,
including HTTP 410. Selecting an older SDK's `ingestion.batch` would not avoid
the update problem or provide compatibility with current targets.

The [events_full table](https://github.com/langfuse/langfuse/blob/3f5a1bec99be5aadb5b46d95e91bd380faf77052/packages/shared/clickhouse/migrations/canonical/0039_create_events_full.up.sql)
uses `ReplacingMergeTree(event_ts, is_deleted)` ordered by project, minute of
start time, trace hash, span ID **and exact start time**. The
[official replay documentation](https://github.com/langfuse/langfuse/blob/3f5a1bec99be5aadb5b46d95e91bd380faf77052/worker/src/features/otel-ingestion/README.md)
states that repeated exporter sends keep one `events_full` row. Consequently,
all revisions must preserve both deterministic trace/span IDs and the immutable
`identity_at` timestamp; falling back from `occurred_at` to a later start time
would create different rows. Model retries must have different attempt IDs.

The [event writer](https://github.com/langfuse/langfuse/blob/3f5a1bec99be5aadb5b46d95e91bd380faf77052/worker/src/services/IngestionService/index.ts)
sets `event_ts` to processing time. It does not compare DevFlow's revision
metadata. Complete usage snapshots can replace earlier observations without
additive local charges, but an old request processed after a newer revision
may replace newer remote data. The local queue must reject known stale
revisions, keep exports ordered and never use remote state for accounting.
The configured target still needs repeated-send/late-usage readback checks;
local HTTP capture cannot prove remote ordering, deduplication or visibility.

## Limits of this evidence

The HTTP transport is controlled in SDK tests. This initial audit did not
configure a remote target. The subsequent [target round](langfuse-target-evidence.md)
verified initial ingestion on the user's 4.94.0 project, but observed duplicate
rows and mixed usage after a same-ID revision. Same-ID late-usage readback
therefore remains an unmet L4 requirement.
