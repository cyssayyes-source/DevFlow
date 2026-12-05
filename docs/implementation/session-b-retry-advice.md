# Bounded Provider Retry Advice

Status: candidate model-retry-v1, not released. Existing model.v2 and frozen v2
request/result DTOs are unchanged. A owns retry admission, budgets and persistent
retry_at. This producer round alone does not change scheduling delays.

The SDK transport captures local trusted UTC time when it receives an HTTP 429 or
500-599 response, before body decoding and cleanup. Exactly one Retry-After header
is accepted: ASCII integer seconds or canonical IMF-fixdate. Delay is rounded up
for fractional remaining seconds and must be in 0..60. Missing, duplicate,
comma-joined, malformed, negative, expired or longer advice is ignored. The server
Date header is not a clock source. There is still one SDK request and no SDK retry.

`parse_retry_after(values: tuple[str, ...], *, status_code: int,
received_at: datetime) -> RetryAfter | None` is pure. A bad trusted clock is an
error. `RetryAfter(status_code, received_at, delay_seconds)` is an immutable plain
port in runtime/ports/model_retry.py.

On a failed original response with accepted advice, Provider publishes only a
restricted raw canonical JSON document and puts its reference in the existing
response_ref. No raw header, error body, credential, URL or SDK object enters it.
It contains an exact canonical original-request hash plus explicit Run, model
step, attempt, request, epoch, profile, error, HTTP status, UTC reception time and
delay. Normal responses and partial stream evidence retain their existing codecs.
Both legacy and generic protocols use the same timing fact without mixing DTOs.

`decode_retry_advice(content: bytes, *, request: JsonObject,
result: JsonObject) -> RetryAfter` checks bounded canonical bytes (4 KiB), schema,
exact request binding, original failed/error result and response_ref size/hash and
restricted classification. It rejects other codecs and invalid evidence; it does
not silently treat them as no hint. A must first select the eligible failed
HTTP-response path, verify artifact registration/Run ownership, and provide exact
persisted request/result. Reads must happen outside the business transaction; the
transaction must recheck its reference and original attempt. An artifact with
another codec is not advice. The returned fact cannot authorize a retry or replace
source, retirement, pause/cancel, per-step/Run budget or expected-version checks.

A's pending consumer should preserve the original persisted jitter delay and
honor the verified bounded advice when selecting the original retry time. Rebuilds
reuse that stored time. This B round does not implement business ledger changes.

Validation: 44 SDK/provider/streaming/advice tests passed in 9.938 seconds; after
adding fixed reception-time and shared fixture checks, 9 advice tests passed in
4.930 seconds. Both protocols, both providers and streaming/nonstreaming HTTP
errors are covered, plus duplicates, malformed/date bounds, original binding,
exact integers, canonical JSON, hash/size, secret-bearing error body omission and
normal success rejection. Strict mypy passed for all three changed implementation
modules. All 26 schema references and four preserved release baselines validate;
require_all intentionally rejects the new unpublished schema.

Both existing Gateway rate-limit/backoff consumers also passed (2 cases, 8.566
seconds). Independent read-only review found no concrete defect. No live request
was sent; publication and A's persisted scheduling consumer remain separate gates.
