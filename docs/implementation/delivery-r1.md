# R1 Delivery

2026-12-10. Sole writer: this delivery chat, original worktree only.
Queue: [delivery reset](delivery-reset-plan.md). R0 identity: [R0 record](delivery-r0.md).
R1b remains incomplete. No desktop rebuild, paid Provider request or push occurred.

## Startup Deferred By User

The user requested measurement without the 20-second deadline, then explicitly
deferred startup slowness and authorized subsequent work. The original product
gate remains unchanged and unpassed. Only the temporary Electron archive disables
startup/handshake timers; its R0 backend is unchanged.
Diagnostic payload: `1d59a03cdc0cd43005c8627f8bdafc517fbcfff8ae8c3a7fcb70fc9f4fa21c24`.

| Sample | Backend Listening | Backend Ready | Desktop Launch To Ready |
| --- | ---: | ---: | ---: |
| First isolated backend data | 21.396s | 21.618s | 22.762s |
| Retained data restart | 32.592s | 33.247s | 34.547s |

Both backend processes exited 0; no diagnostic processes remain. The workbench
showed local service ready, but no workspace/model was configured. This does not
prove question input or old-profile compatibility. Ordinary OS caches and
uncontrolled host load apply; these are not cold-cache or percentile measurements.
Evidence: `.local/delivery-r1a/no-deadline-1796867904894/` (exact diagnostic edits,
screenshots, timings and exit records). The initial runner's premature
`BACKEND_NOT_STARTED` handling was corrected before these two samples.

## Context Metadata Decoding

Source baseline: `3b94a8e`. Owned files: `backend/src/devflow/context/documents.py`,
`backend/src/devflow/context/documents_v2.py`,
`tests/context/test_documents.py`, and this record. Only this chat writes them.

Low-frequency sampling of the unchanged four-role consumer found contract
validation in 53.87% of 2,742 GIL-held samples, versus graph compilation 2.52%,
graph codecs 5.07%, checkpointing 1.57%, and owner-current checks 5.54%.
Inclusive percentages overlap and exclude non-GIL time. Evidence:
`.local/delivery-r1b-sampling/` (120s at 50Hz, no sampling errors;
functional runner 227.632s). This supports addressing metadata decoding.

Successful SourceGuard, ModelToolExposure and ContextManifest decodes reuse exact
bytes under process-fixed schemas. Separate v1/v2 caches each retain at most 128
entries of at most 64 KiB, and callers receive deep copies. Changed/invalid bytes
are validated normally; oversized documents bypass retention. Assemblies and
historical message bodies are uncached. SQL facts, authorization, expiry, original
source lineage and commit checks remain at their existing boundaries.

Verification: 25 context tests, strict mypy for both changed modules, and 13
runtime boundary tests pass. Coverage includes independent returns, kind/version
mismatch, corrupted bytes, eviction, large/body bypass, ancestor/provider/tool
revocation, source expiry, rollback, changed transaction/time/schema, original
provider substitution and tampered registration. The runtime suite took 197.157s.

The original offline four-role consumer passed once after the change, with four
responses/80 tokens, formal success, original HTTP cleanup and workspace release.
Source identity was unchanged throughout. No concurrent tests/builds were started.
Same host: Windows 11, Python 3.13.9, Intel family 6/model 154, 20 logical CPUs;
other host load was uncontrolled. No artificial model delay was introduced.

| Same Timer Instrumentation | Before Metadata Change | After Metadata Change |
| --- | ---: | ---: |
| Test runner total | 218.228s | 145.586s |
| Owner execution | 200.656s | 133.192s |
| Finalization | 8.383s | 7.751s |
| Wrapper CPU | 191.438s | 125.344s |
| Strict JSON decodes | 59,879 | 52,967 |
| v2 ContextManifest schema calls | 1,037 | 5 |
| SourceGuard schema calls | 2,051 | 1,049 |
| Context ModelToolExposure schema calls | 2,236 | 78 |
| Maximum sampled method-notification delay | 7.003s | 4.367s |

Single diagnostic samples establish reduced repeated work, not stable performance
or causation for the entire wall-time difference. Notification samples do not
cover every event-loop stall or public control latency. The report interval
including post-run bookkeeping was 145.740s; the wrapper wall time was 147.982s.
Current evidence: `.local/delivery-r1b-context-metadata/{report,attribution}.json`;
reproduce with `.venv/Scripts/python.exe .local/delivery-r1b-attribution.py --output <new-directory>`.
The unchanged probe retains the original 360s scenario deadline and assertions.

## Earlier Source Checkpoints

| Change | Source Commit | Evidence And Limits |
| --- | --- | --- |
| Agent document decoding: bounded exact-byte reuse, copy isolation, per-call role/basis checks | `2fbdc14` | `.local/delivery-r1b-decoding/`; consumer 185.035s, max notification 8.225s; concurrent regressions prevent isolated timing comparison |
| Assembly checks reused inside one unchanged synchronous transaction scope | `487369c` | `.local/delivery-r1b-assemblies/`; consumer 209.900s, max notification 6.145s; 1,389 requests, 999 full loads, 390 hits |
| Compiled surrogate-range search replaces Python character loop | `15e6496` | `.local/delivery-r1b-unicode/`; consumer 218.228s, max notification 7.003s |
| Corrected evidence interpretation | `3b94a8e` | No production change |

Assembly reuse preserves complete basis, historical/current mode, transaction,
thread, time and revision identity. Non-SELECT/control statements, rollback and
pending RETURNING writes invalidate it. Storage/scope and source/history tests,
including ancestor revocation and changed basis/schema, passed; strict mypy passed.
Pure agent-decoding benchmark and raw measurements remain under
`.local/delivery-r1b-decode-benchmark.json` and `.local/delivery-r1b-baseline/`.
The old cProfile run exceeded the unchanged 360s deadline and is hotspot evidence
only. Two old migration tests missing `compaction_model_requests` and
`compaction_successors` also fail with baseline decoding; frozen migrations
were not changed.

Unicode verification covered every scalar/surrogate, depth and error redaction;
42 schemas, 18 unchanged baselines and 238 contract tests passed. The same
34-document corpus repeated 200 times took old/new 0.765/0.166s, 0.763/0.167s,
0.904/0.428s. Lightweight attribution before that change took runner 239.567s,
Owner 221.777s and strict JSON 23.312s/59,479 calls. Raw evidence:
`.local/delivery-r1b-attribution/`, `.local/delivery-r1b-json-benchmark.json`.
These differently instrumented/loaded samples are not acceptance repetitions.

## Remaining Exit And Next Package

Completed attempt-metadata source package: sole writer this chat; baseline `fac8f82`.
Owned files: `contracts/model_attempt_v1.py`,
`contracts/tests/test_model_attempt_v1.py`, this record, and local measurement
scripts. Reuse only successful pure envelope validation keyed by complete
canonical metadata bytes and kind, bounded by count and bytes. Strict JSON types
are checked before canonicalization; cross-request binding remains per-call.
No runtime authority, artifact body or graph change is included.

The cache retains up to 128 envelopes of at most 64 KiB each, returns no mutable
cached value, and bypasses larger documents. Current document-size limits apply
even after a hit. All 42 schemas, OpenAPI, 18 unchanged baselines and 243 contract
tests pass, as does strict mypy. Nine Provider/Gateway regressions pass (49.258s),
including exact original output/continuation binding, protocol refusal, partial
response retry, cancellation and original client close before settlement.

Pure metadata benchmark: four request/result pairs repeated 100 times, checking
identical bytes against `fac8f82`. Baseline/changed wall seconds for all three
samples: 10.095/0.292, 13.181/0.310, 12.813/0.276. Evidence and reproducible script:
`.local/delivery-r1b-attempt-benchmark.{py,json}`.

The same isolated full consumer passed once in **178.281s** (report interval
178.407s), with Owner execution 164.331s, finalization 5.258s, wrapper CPU 152.344s,
four responses/80 tokens, formal success and original resource release. Source
identity remained unchanged. The original deadline and assertions were retained;
no other test/build was started by this chat. Host and instrumentation are the
same as above; other host load was uncontrolled.

Attempt-request schema calls fell from 2,208 to 4, result calls from 560 to 4.
Maximum sampled notification delay was 3.705s; completion staging took 1.944s.
This proves removal of repeated envelope validation, **not an overall speedup**:
the preceding total was 145.586s. Selected synchronous spans cover only 56.616s
of wall time; do not attribute all remaining time to schema checks or host load.
Evidence: `.local/delivery-r1b-attempt-metadata/{report,attribution}.json`, produced
by the unchanged `.local/delivery-r1b-attribution.py` entry point.

R1b still fails <=15s total and <=200ms maximum loop lag. Three final samples,
normal desktop question flows, failure/cancel feedback and an authorized real
Provider remain required. Startup slowness remains deferred. R2 is not unlocked.
No unchanged acceptance matrix will be rerun while this far from the target.

## Owned Connection Sessions

Source baseline `362b563`; sole writer this chat. Full consumer sampling at 50Hz
recorded 3,800 GIL-held samples without sampling errors: contract validation
39.13%, graph codecs 4.45%, Owner checks 6.68%, supervision file 17.39%.
Inclusive percentages overlap and exclude non-GIL waits. The consumer passed in
169.519s. Raw profile: `.local/delivery-r1b-owner-profile.speedscope.json`.

Measured connection work now selects the implementation: this chat owns
`infrastructure/sqlite/database.py` (session lifetime documentation),
`runtime/run_driver.py`, `runtime/supervision.py`, `runtime/agent_runtime.py`,
`tests/storage/test_connection_sessions.py` and this record. Reuse existing
thread-bound idle read/write sessions inside retained Run/supervisor tasks and
the original preparation worker; independent transactions, FULL durability,
identity checks and cancellation/drain ownership remain unchanged.

Strict mypy and compilation pass for changed production modules. Fifteen storage
session tests pass (11.817s), covering fresh external commits, distinct transaction
identities, cross-task reuse, cancelled scope closure and delayed inherited tasks,
cancelled BEGIN, cursor lifetime and thread isolation. Six runtime regressions
pass (86.403s): repeated cancellation joins preparation, stop cannot commit or
drain early, revoked Provider is rechecked, failed commit rolls back and faults,
Owner retains its claim through transport cleanup, and paused-service capture.

The unchanged offline four-role consumer passed once with four responses/80
tokens, formal success, four original HTTP closes and released workspace claim.
Source diff/probe hashes remained unchanged. No concurrent test/build was started;
host load remains uncontrolled. Same extended timers on both samples:

| Measurement | Before Sessions | After Sessions |
| --- | ---: | ---: |
| Test runner total | 170.624s | 110.842s |
| Owner execution | 155.490s | 95.695s |
| Finalization | 5.293s | 4.508s |
| Wrapper CPU | 148.250s | 106.438s |
| Connection opens / accumulated time | 2,133 / 40.333s | 677 / 12.197s |
| Commits / accumulated time | 774 / 22.041s | 648 / 3.908s |
| Transaction BEGIN / accumulated time | 1,355 / 7.317s | 1,259 / 1.885s |
| Owner storage checks / accumulated time | 3,108 / 13.276s | 2,604 / 11.281s |

Report interval including bookkeeping: 110.946s; wrapper wall: 113.578s.
Accumulated method times span threads and are not a partition of elapsed time.
These single diagnostic samples show reduced repeated connections; they do not
establish stable performance or isolate every cause of the wall-time difference.
Evidence: `.local/delivery-r1b-owner-attribution/{report,attribution}.json` and
`.local/delivery-r1b-connection-sessions/{report,attribution}.json`. Reproduce with
`.venv/Scripts/python.exe .local/delivery-r1b-attribution.py --extended --output <new-directory>`.

Maximum sampled method-notification delay remains 2.681s; reporter decision load
takes 2.695s and completion staging 1.858s. These are method samples, not a complete
loop-lag or public control-latency measurement. R1b and R2 remain blocked by the
previously stated exits. Next bounded investigation: identify the callers of the
remaining 677 connection opens and 2,604 Owner storage checks before changing
their lifetimes. No authority checks may be cached or omitted.

Caller attribution on clean `6c4e3bc` passed in 117.195s (report 117.292s,
wrapper 119.889s, CPU 111.500s). Source identity was unchanged; all four HTTP
clients closed and the workspace claim was released. Extra caller instrumentation
makes this a diagnostic sample, not another performance-acceptance repetition.
The 677 connection opens took 11.768s. Of 2,672 Owner storage checks (12.364s),
1,981 originated in supervisor activity checkpoints (9.417s). The dominant chain
is `RunSupervisor._checkpoint -> RunActivityService.checkpoint_in ->
RunActiveTime.snapshot/_checkpoint -> BackendOwner.require_current`.
Repeated before/after snapshots within each synchronous checkpoint transaction
are the next inspection target; changes must retain accounting notifications,
active-time limits, original ownership and durable commit boundaries.
No further production change was made in this attribution package. Evidence:
`.local/delivery-r1b-connection-callers/{report,attribution}.json`; reproduce by
adding `--callers` to the extended diagnostic command above.

## Activity Checkpoint Result Reuse

Completed source package baseline `c21b2fc`; sole writer this chat. Owned files:
`runtime/active_time.py`, `runtime/activity.py`,
`tests/runtime/test_active_time.py`,
`tests/integration/test_active_time_boundaries.py`, and this record. Return the
version comparison already available inside the synchronous ledger checkpoint,
so activity notification does not require two additional complete snapshots.
The original pre-write identity/claim checks and post-write verified snapshot
remain; no mutable authority is cached.

Three new boundary tests passed (13.542s): no-change/closed interval behavior,
rollback with later retry, post-write lease refusal, and atomic notification/time
updates. Twenty existing regressions passed (79.042s), including budget limits,
unbounded timing, projection failure, ownership loss, pause/freeze, supervision
fault broadcast and retained streaming cleanup. Strict mypy passed for both
production modules; `git diff --check` passed.

The original four-role consumer passed once in 110.066s (report 110.167s), with
unchanged source identity, four responses/80 tokens, four original HTTP closes,
formal success and released workspace claim. No concurrent test/build was run.
Same extended caller instrumentation, host and uncontrolled host-load caveat:

| Measurement | Before | After |
| --- | ---: | ---: |
| Test runner | 117.195s | 110.066s |
| Owner execution | 101.657s | 95.129s |
| Wrapper CPU | 111.500s | 105.141s |
| Supervisor Owner checks / accumulated time | 1,981 / 9.417s | 995 / 4.510s |
| All Owner checks / accumulated time | 2,672 / 12.364s | 1,644 / 7.156s |
| SQL execute calls | 72,657 | 66,521 |
| Maximum sampled method notification delay | 3.035s | 3.084s |

These single samples demonstrate reduced repeated checkpoint work, not stable
end-to-end performance. Remaining connection opens are still 677 (11.986s).
Decision loading still takes 3.096s and completion staging 1.952s; response
targets remain unpassed. Evidence:
`.local/delivery-r1b-activity-checkpoint/{report,attribution}.json`, using the
same `--extended --callers` diagnostic command. No installed desktop or real
Provider acceptance is claimed.

Next bounded inspection: the remaining decision/source replay path.
`GenericContextSourceService._load_assembly` still runs 999 times (38.395s
inclusive, overlapping its children); ModelOutput validation runs 532 times.
Determine why a four-response conversation reloads this evidence before changing
call structure or introducing any further reuse. Startup remains deferred;
R1b and R2 exits remain as recorded above.
