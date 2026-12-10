# R1 Delivery

2026-12-10. Writer: this delivery chat, original worktree only.
Queue: [delivery reset](delivery-reset-plan.md). Baseline: `ff458b1`.

## User-Directed Startup Deferral

The user requested measurement without the 20-second deadline, then explicitly
deferred startup slowness and authorized proceeding to subsequent work.
R1a has not passed its original gate. The product timeout remains unchanged;
subsequent desktop diagnostics may disable startup deadlines with an explicit
diagnostic identity. This is not release acceptance.

The R0 backend is unchanged. Only the temporary Electron archive disables its
startup and handshake timers and records process timing. No profiler was active.
Diagnostic payload: `1d59a03cdc0cd43005c8627f8bdafc517fbcfff8ae8c3a7fcb70fc9f4fa21c24`.

| Sample | Backend Listening | Backend Ready | Desktop Launch To Ready |
| --- | ---: | ---: | ---: |
| First isolated backend data | 21.396s | 21.618s | 22.762s |
| Retained data restart | 32.592s | 33.247s | 34.547s |

Both backend processes exited with code 0; no diagnostic processes remain.
The restart screenshot shows the workbench and local service ready. No workspace
or model was configured, so this does not prove conversation input or old-profile
compatibility. These are two samples with ordinary OS caches and uncontrolled
host load, not cold-cache or percentile measurements.

Evidence: `.local/delivery-r1a/no-deadline-1796867904894/` contains timing results,
the exact diagnostic edits, screenshots and backend exit records. The first
diagnostic runner wrongly treated `BACKEND_NOT_STARTED` as terminal and closed
the loading window; it was corrected before the measurements above. A later
Playwright process lookup after closure failed; the backend exit file independently
confirms code 0. The restart retained the process handle and completed cleanly.

## Current Bounded Package

User result: ordinary questions return a formal answer with responsive controls
and attributable local waiting. Reuse the original graph, Owner, source validation,
four-role success consumer and existing conversation UI.

First action: measure `tests.agent.role_responsiveness_probe` against current
committed source and inspect its actual hot paths before changing runtime code.
First implementation ownership: `backend/src/devflow/agent/agent_documents.py`
and `tests/agent/test_agent_documents.py`. Reuse bounded structural decoding of
identical bytes only, return independent copies, and retain per-call expected
role/type/basis/requirements checks. No source or authorization result is cached.
Only this chat writes this record, the queue amendment and subsequently registered
runtime/test files. No other chats are resumed and no new worktree is used.

Acceptance remains the R1b fixed offline scenario (three reported runs, <=15s total,
<=200ms maximum loop lag), normal desktop question flows, explicit failure/cancel
feedback, and authorized real Provider verification. Paid requests remain prohibited
without the required authorization; controlled results do not substitute for them.
Startup optimization is deferred, not repaired. R1b and real-model acceptance
remain incomplete.

## Structural Decoding Result

The structural decoder now retains up to 128 successfully decoded documents of
at most 64 KiB each. The byte key covers the entire envelope; changed bytes must
be validated again. Larger inputs use the original uncached path. Every caller
receives a deep copy and still supplies its current expected type, role, basis
and plan requirements. Registry/schema versions remain fixed for the process,
as with the existing contract-validator cache. No SQL, expiry, source, model
adoption, authorization or transaction result enters this cache.

Pure decoding comparison against `git show ff458b1:backend/src/devflow/agent/agent_documents.py`,
33 document kinds repeated 20 times per sample, fresh cache per changed sample:

| Sample | Original Wall / CPU | Changed Wall / CPU |
| --- | ---: | ---: |
| 1 | 4.229s / 4.125s | 0.329s / 0.297s |
| 2 | 4.377s / 4.266s | 0.279s / 0.266s |
| 3 | 4.646s / 4.563s | 0.245s / 0.219s |

This confirms a local decoding improvement only. The original four-role offline
consumer passed in 185.035s, with four responses/80 tokens, one formal successful
result and original cleanup. Maximum sampled method-notification delay was 8.225s.
Reporter preparation remained 25.973s, first reporter decision load 8.239s and
stage completion 5.590s. The source hash was unchanged during the run. Other
regression tests ran concurrently, so this is functional/diagnostic evidence,
not an isolated performance comparison or final R1b acceptance.

The committed baseline's cProfile run exceeded its unchanged 360-second wait and
ended after cleanup at 377.438s. It identifies repeated assembly/schema validation
but cannot serve as the unprofiled before value. Historical B167 also has a
different source/load. No overall speedup percentage is asserted.

Verification: agent document/instruction/output regressions, strict mypy for the
changed module, and 42 schemas/18 baselines/236 contract tests pass. Ten of twelve
source/replay/adoption regressions passed, including ancestor revocation,
transaction/time/schema invalidation and corrupted replay checks. The two old
migration tests fail on absent `compaction_model_requests`/`compaction_successors`
tables; replacing the decoder in memory with committed `ff458b1` reproduces both
failures. No production migration or frozen compaction feature was changed.

Raw evidence stays in `.local/delivery-r1b-baseline/`, `.local/delivery-r1b-decoding/`
and `.local/delivery-r1b-decode-benchmark.json`. This source checkpoint has not
been rebuilt into the R0 desktop package. No paid model call or push occurred.

The next assembly verification package is recorded below. Do not run the three
acceptance repetitions until the measured fixed scenario can plausibly meet its
target. R2 remains dependent on ordinary question completion and the required
real Provider authorization/verification.

## Assembly Verification Result

Sole writer: this chat. Files: `runtime/replay_sources.py`,
`runtime/sources_v2.py`, `infrastructure/sqlite/database.py`,
`tests/runtime/test_replay_sources.py`, `tests/storage/test_sqlite.py`, and this
record. Source baseline: `2fbdc14`. Successful assembly checks are reused only
within the existing synchronous verification scope, bounded to 128 entries.
Complete basis, historical/current mode, transaction, thread, time and revision
identity are preserved. Callers receive independent copies. Non-SELECT statements
conservatively invalidate reuse, including savepoint rollback and pending
`RETURNING` writes that SQLite `total_changes` alone cannot detect.

Verification: 42 storage/scope tests and 29 original source/history/acceptance
tests passed. After extending invalidation to pending `RETURNING`, 17 affected
tests were rerun and passed; these are overlapping rechecks, not extra coverage.
Strict mypy passed for all three production modules. Covered boundaries include
ancestor/provider/tool revocation, rollback, changed basis/time/transaction/schema,
historical versus current authority, copy isolation, recursive lineage and writes
during validation. External artifact reads and commit checks remain at their
original boundaries.

The unchanged offline four-role consumer passed once in **209.900s** (test runner;
report interval 210.115s), with four responses/80 tokens, formal success and original
resource cleanup. Maximum sampled method-notification delay was **6.145s**.
Assembly verification was requested 1,389 times and fully executed 999 times;
390 requests reused verified results. Replay loads: 2,448; lineage visits: 1,416.
The 32 measured method intervals sum to 89.582s. Counter-wrapper wall/CPU were
211.987s/186.234s, including harness setup. Host: Windows 11, Python 3.13.9,
Intel family 6/model 154, 20 logical CPUs. No concurrent tests/builds were started
by this chat; other host load was uncontrolled. No profiler or artificial model
delay was added. Source identity remained unchanged throughout the probe.

This does **not** establish an end-to-end improvement: the previous differently
loaded sample took 185.035s, and both fail the 15s/200ms target. These notifications
also do not measure all event-loop stalls. Evidence and counter script:
`.local/delivery-r1b-assemblies/`, `.local/delivery-r1b-assembly-probe.py`.
This is a source checkpoint, not desktop or real-Provider acceptance.

Next bounded package: attribute the currently unmeasured harness/setup, Gateway
and finalization intervals and isolate the dominant repeated validation path
before adding further caching or moving work to workers. Do not repeat an
unchanged acceptance matrix. R1b remains incomplete; startup stays deferred.

## Attribution And Unicode Validation

Writer: this chat; baseline `487369c`. Files: `contracts/validation.py`,
`contracts/tests/test_validation.py`, this record and untracked measurement scripts.
Lightweight nested timers retain original results, deadlines and cleanup. Before
the change, 59,479 strict JSON decodes took 23.312s; fixture setup took 11.208s
and actual Owner execution took 221.777s. The earlier function profile confirms
Python per-character surrogate checks as the largest self-time entry.

Replace that character loop with a compiled surrogate-range search. No cache,
schema, authorization, JSON acceptance rule or depth boundary changes. Tests
cover every Unicode scalar and every surrogate, nested keys/values, escaped
surrogate pairs, long strings, depth limits and non-echoing errors. Strict mypy
and 42 schemas/OpenAPI/18 unchanged release baselines/238 contract tests pass.

Same 34-document JSON corpus, 200 repetitions, baseline/changed wall times:
0.765/0.166s, 0.763/0.167s, 0.904/0.428s. The original offline four-role consumer
also passes after the change with unchanged source identity, four requests,
80 tokens, one formal success and original cleanup.

| Instrumented Sample | Runner Total | Owner Execution | Finalization | Strict JSON Decode | Process CPU |
| --- | ---: | ---: | ---: | ---: | ---: |
| Before Unicode scan change | 239.567s | 221.777s | 10.775s | 23.312s / 59,479 calls | 206.969s |
| After Unicode scan change | 218.228s | 200.656s | 8.383s | 8.472s / 59,879 calls | 191.438s |

These are single diagnostic samples on the same host with identical timer
instrumentation, no concurrent test/build, uncontrolled other host load and
offline transport. They are not interchangeable with earlier uninstrumented
samples or percentile acceptance. Maximum sampled method-notification delay
remains 7.003s. R1b still fails 15s/200ms; no desktop rebuild or paid call occurred.

Raw evidence: `.local/delivery-r1b-attribution/`, `.local/delivery-r1b-unicode/`,
`.local/delivery-r1b-json-benchmark.json`. Scripts:
`.local/delivery-r1b-attribution.py` and `.local/delivery-r1b-json-benchmark.py`.
Selected synchronous spans cover only 92.728s after the change, so remaining
time cannot all be assigned to the measured schema calls. Next package: measure
graph/checkpoint codecs and coordinator boundary checks, then address the largest
remaining repeated path. Preserve the original authorization and durability gates.
