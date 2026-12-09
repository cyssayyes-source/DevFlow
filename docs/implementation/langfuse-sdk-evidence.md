# Langfuse SDK adapter evidence

Date: 2026-12-07. Owner: L SDK subtask. Files:

- `backend/src/devflow/integrations/telemetry/sdk.py`
- `tests/integrations/telemetry/test_sdk.py`
- [SDK/version audit](langfuse-sdk-audit.md)

## Construct and close

`LangfuseSdkExporter(endpoint=..., public_key=..., secret_key=...,
request_timeout=1.0)` validates explicit configuration and exact SDK version
`5.3.0` before creating one owned HTTP client. HTTPS is required except for an
explicit loopback HTTP endpoint. Credentials are injected only as HTTP Basic
authentication. No environment credential or endpoint is selected, and
constructing the exporter does not request authentication or project discovery.

`await exporter.export(event)` sends one metadata-only DTO through the official
SDK OTLP endpoint. `await exporter.aclose()` closes the owned client and
transport; repeated closure is harmless. Async cancellation propagates to the
real pending transport await. Worker/flush deadlines are the L lifecycle
component's responsibility; this adapter creates no task, thread or SDK queue.

HTTP limits are one connection, one idle connection, zero transport/SDK retries,
an explicit per-request timeout, no redirects, no environment proxy discovery,
and a 65,536-byte response cap. The request declares `Accept-Encoding: identity`
and compressed responses are rejected before decoding to avoid expansion past
the response bound. Remote response text and SDK exception text are replaced
with a fixed `TelemetryExportError` code.

## Mapping

Run IDs map to deterministic 32-hex trace IDs. Kind/entity IDs map to stable
16-hex observation IDs, and parent IDs use that same mapping. The root name is
`devflow.run`; observation names are static `devflow.<kind>`. Only the DTO's
closed fields and schema/event identifiers are metadata. The sole resource
attribute is the static `service.name=devflow`; no default OTel resource
detector runs.

Model attempts are generations. `input`, `output` and `total` are absolute
usage snapshots only when both token counts are known. Cached tokens remain
metadata because they are a subset of input and must not be added twice.
Partial/unknown usage remains explicit nullable metadata. Cost is explicitly
`unknown`, without fabricated zero cost. Provider/model/profile names remain
metadata and are not sent as price-inference model attributes. Non-model
observations do not carry generation usage.

The remote span origin is immutable `identity_at`, because current server
deduplication includes exact start time. Actual execution `started_at`,
`ended_at` and owner-measured `duration_ms` remain separate metadata; wall-clock
span length is not charged as model usage. A closed observation retains its
original end timestamp when late usage changes `occurred_at`.

## Executed checks

```powershell
.local/langfuse-sdk-audit/Scripts/python.exe -c "import sys, unittest; sys.path[:0]=['backend/src','.']; suite=unittest.defaultTestLoader.discover('tests/integrations/telemetry',pattern='test_sdk.py'); result=unittest.TextTestRunner(verbosity=2).run(suite); sys.exit(not result.wasSuccessful())"
.local/langfuse-sdk-audit/Scripts/python.exe -m mypy --strict backend/src/devflow/integrations/telemetry/sdk.py
uv run --no-project --python 3.13 --with langfuse==5.3.0 --with httpx==0.29.0 python -c "import sys, unittest; sys.path[:0]=['backend/src','.']; suite=unittest.defaultTestLoader.discover('tests/integrations/telemetry',pattern='test_sdk.py'); result=unittest.TextTestRunner(verbosity=1).run(suite); sys.exit(not result.wasSuccessful())"
```

SDK tests: **13 passed, no skips**, actual `langfuse==5.3.0` and `httpx==0.29.0`,
CPython 3.12.14. The same **13 passed, no skips** under Python 3.13.9. Strict
type check with normal imported-module checking: one source file passed. L
separately checks its runtime DTO/projection modules and lifecycle component.

Coverage: exact endpoint/header and captured body, stable replay bytes and
late-usage observation identity, distinct retry attempt IDs, unknown usage/cost,
fake environment keys/OTel attributes, no extra threads, 401/429/503 and
connection failure with exactly one request, redirects, partial success,
response size/compression, cancellation reaching transport, and idempotent
close/no post-close export. The first run caught handling of an already-read
controlled HTTP response stream; after the wrapper consumed the owned raw
stream directly, all 13 tests passed.

This is **component and local transmitted-payload evidence**, not production
bootstrap wiring or a real Langfuse project receipt/query result. In particular,
remote duplicate suppression and late-usage winner selection need target
readback against the local authoritative ledger. See the fixed server-source
evidence and processing-order limitation in the audit.

## Configured 4.94.0 target round

The real target returned a nonempty BullMQ `otel-ingestion-job` queue receipt.
The adapter now recognizes its exact outer field set and validated job envelope,
while treating the embedded payload as private opaque server state. It still
rejects partial-success responses, error receipts and unknown bodies. No receipt
body or SDK exception text is logged. A receipt only increments acknowledged
export counts; actual visibility requires a separate explicit acceptance query.

The expanded SDK suite has **15 passing tests, no skips**. Four production
telemetry modules pass strict mypy with normal import checking. The worker now
defaults to one second between a completed/failed request and the next attempt,
including shutdown drain; it still has a hard process-close deadline. Its
expanded **13 process/queue tests pass**, including failure pacing and shutdown
while waiting for the next allowed request.

The [real target evidence](langfuse-target-evidence.md) confirms 13 initial
observations and 100 tokens, but same-ID late usage returned 14 rows with old
and new usage. This is an outstanding server readback issue, not a passing
deduplication result or permission to enable production telemetry.
