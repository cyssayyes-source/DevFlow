# Trace Queue Snapshot Integrity

Round 65, 2026-12-07. Scope: C0b/T22's existing optional tool trace queue,
also required for future C9a reuse. No exporter or public capability is added.

## Reproduced Failure

`BoundedTraceQueue.offer` validated the caller's mutable event and serialized it
for the byte limit, but discarded those bytes and deep-copied the caller again
for insertion. A concurrent caller mutation after serialization therefore entered
the queue without matching either the schema check or the byte limit.

The new real-thread regression uses events to hold the producer after the actual
serializer has captured its bytes. The caller then changes either the nested
projection classification to `restricted_raw` or the event ID to 32,768 characters
with a 4,096-byte queue limit. Before the fix, both subcases failed: `offer`
accepted and `take` returned the changed data. One test ran in 2.769 seconds with
two subcase failures. No sleeps or timing assumptions select the race window.

## Fix And Evidence

The queue now decodes the bounded canonical bytes into its own JSON value,
validates that exact value against the frozen ToolTrace schema, then inserts it.
The caller can no longer change the queued event after validation. Capacity,
nonblocking insertion, invalid/full drop counting and the existing take API are
unchanged. No SDK, outbound I/O, business audit or execution state is involved.

Verification:

```powershell
$env:PYTHONPATH = 'backend/src;.'
.\.venv-contracts\Scripts\python.exe -m unittest tests.tools.test_harness -v
.\.venv\Scripts\python.exe -m mypy --strict --no-incremental backend/src/devflow/tools/hooks.py
```

All 27 harness tests passed in 5.341 seconds without skips, including both new
thread-barrier subcases and existing raw-reference/queue-overflow rejection.
Strict mypy passed for the changed production module; scoped diff checks passed.
The first mypy command used `.venv-contracts`, which has no mypy installed, and
was rerun successfully with the existing root development environment. No
dependency installation or shared dependency change was necessary. Test workers
joined before completion.

`hooks.py` is absent from the source sets used by the current native read, patch
and process implementation digests. This change therefore neither rewrites an
immutable definition nor requires new ToolRef versions. Existing schemas and
catalog/availability history remain untouched.

The queue still has no production exporter. A6o's cross-domain DTO, committed
event source, trusted exporter configuration and lifecycle integration remain
prerequisites for C9a. These component checks do not prove remote redaction,
Langfuse delivery, business failure isolation, or G2-OBS/G3/G4/G5 completion.
