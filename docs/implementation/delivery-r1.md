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

Next bounded R1b work: reduce repeated assembly/lineage verification within an
unchanged transaction and explicit validation time, retaining revision/rollback,
source revocation, identity and commit checks; then address remaining owned
synchronous work. Do not run the three acceptance repetitions until the measured
fixed scenario can plausibly meet its target. R2 remains dependent on ordinary
question completion and the required real Provider authorization/verification.
