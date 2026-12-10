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

## Measurement Rules

Fixed diagnostic: original offline four-role success consumer, four responses/80
tokens, no artificial model delay, original 360s scenario deadline/assertions.
A successful report includes formal success, four original HTTP closes, released
workspace claim and unchanged source identity. These checks do not prove desktop
or real Provider acceptance.

Host: Windows 11, Python 3.13.9, Intel family 6/model 154, 20 logical CPUs.
Other host load is uncontrolled. Recent before/after samples were run without
concurrent tests/builds from this chat. Accumulated method times overlap across
threads and call stacks; they are not a partition of elapsed time. Sampled method
notification delays do not cover every loop stall or public control latency.
Single diagnostic samples are not acceptance repetitions or percentile estimates.

Reproduction: `.venv/Scripts/python.exe .local/delivery-r1b-attribution.py --extended --callers --output <new-directory>`.
Older metadata diagnostics omit `--extended --callers`; do not compare different
instrumentation as if identical. Raw reports and timers remain under `.local/`.

## Earlier Source Checkpoints

Detailed earlier verification is retained in this file's Git history at
`df32d4d`; the table keeps the source/evidence mapping and material limits.

| Source | Change And Evidence Under .local/ |
| --- | --- |
| `2fbdc14` | Bounded agent decoding with copy isolation and per-call binding. `delivery-r1b-decoding/`: 185.035s; concurrent regressions prevent isolated timing comparison. |
| `487369c` | Assembly verification reuse in an unchanged synchronous transaction/time/thread/revision scope. `delivery-r1b-assemblies/`: 209.900s, 999 full loads/390 hits. |
| `15e6496` | Compiled Unicode surrogate scan. `delivery-r1b-unicode/`: 218.228s. Exhaustive scalar/surrogate and error tests; 42 schemas/18 baselines/238 tests passed. |
| `3b94a8e` | Evidence interpretation correction; no production change. |
| `fac8f82` | Exact-byte context metadata decode reuse, 128 entries of at most 64 KiB per v1/v2 cache, deep-copy returns. `delivery-r1b-context-metadata/`: 145.586s; 25 context and 13 runtime boundary tests plus strict mypy passed. |
| `362b563` | Pure attempt-envelope validation reuse, 128 entries of at most 64 KiB; strict JSON types and request binding remain per-call. `delivery-r1b-attempt-metadata/`: 178.281s, not an overall speedup. 42 schemas/18 unchanged baselines/243 tests, 9 Provider/Gateway regressions and strict mypy passed. |
| `6c4e3bc` | Thread-bound idle connection sessions in retained Run/supervisor tasks and preparation workers. `delivery-r1b-connection-sessions/`: 110.842s versus same-timer baseline 170.624s. |
| `c21b2fc` | Caller attribution: 1,981 supervisor Owner checks/9.417s. `delivery-r1b-connection-callers/`: 117.195s; diagnostic-only extra instrumentation. |
| `df32d4d` | Reuse checkpoint version comparison, preserving pre-write and post-write checks. `delivery-r1b-activity-checkpoint/`: 110.066s; 23 related tests and strict mypy passed. |

No cached authority survives SQL/control/schema changes, rollback, a changed
transaction, thread or verification time. Sources, expiry, provider/tool revocation
and pre-commit checks remain enforced. Pure metadata caches do not retain assembly
or historical message bodies. Failed/oversized input bypasses successful reuse.

Older measurements/benchmarks remain in `delivery-r1b-baseline/`,
`delivery-r1b-attribution/`, `delivery-r1b-decode-benchmark.json`,
`delivery-r1b-json-benchmark.json`, `delivery-r1b-attempt-benchmark.{py,json}`.
The old cProfile run exceeded 360s and is hotspot evidence only. Two migration
tests missing `compaction_model_requests`/`compaction_successors` also failed with
baseline decoding; frozen migrations were not changed.

## Connection And Activity Results

Connection sessions retain fresh independent transactions and FULL durability;
failed connections and retained cursors prevent reuse. Closed scopes and copied
contexts on other threads cannot borrow old connections. Fifteen storage tests,
six cancellation/drain/revocation/fault regressions and strict mypy passed.

| Same Extended Timers | Before Sessions | After Sessions |
| --- | ---: | ---: |
| Runner / Owner execution | 170.624s / 155.490s | 110.842s / 95.695s |
| Connections / accumulated time | 2,133 / 40.333s | 677 / 12.197s |
| Commits / accumulated time | 774 / 22.041s | 648 / 3.908s |
| Wrapper CPU | 148.250s | 106.438s |

Evidence: `delivery-r1b-owner-attribution/{report,attribution}.json` and
`delivery-r1b-connection-sessions/{report,attribution}.json`. The preceding
50Hz profile had 3,800 GIL-held samples without sampling errors; raw file
`delivery-r1b-owner-profile.speedscope.json`. Inclusive samples overlap and omit
non-GIL waits.

Activity checkpoint change detection removed two additional snapshots per tick.
Its tests cover atomic time/event updates, no-change intervals, rollback/retry,
post-write lease refusal, budget exhaustion, unbounded timing, pause/freeze,
lost original clock, storage-fault broadcast and retained streaming cleanup.

| Same Caller Timers | Before Activity Change | After |
| --- | ---: | ---: |
| Runner / Owner execution | 117.195s / 101.657s | 110.066s / 95.129s |
| Supervisor Owner checks / time | 1,981 / 9.417s | 995 / 4.510s |
| SQL execute calls | 72,657 | 66,521 |
| Max sampled notification delay | 3.035s | 3.084s |

## Historical Assembly Reuse

Current package baseline `df32d4d`; sole writer this chat. Owned files:
`runtime/sources_v2.py`, `tests/runtime/test_replay_sources.py`,
`tests/runtime/test_sources_v2.py`, and this record.

Caller attribution found 497 loads directly from historical replay binding;
including other historical paths gives 509 of 999 loads. Current validation
contains all historical assembly facts plus execution eligibility. A successful
current result can now serve historical reads within the existing exact
basis/time/transaction/thread/revision scope. Historical success cannot serve a
current execution check. No new cache, changed timestamp or authority bypass.

Five assembly-scope tests passed (66.405s), expiry testing passed (16.392s), and
seven ancestor/input-change regressions passed (233.302s). They cover isolated
returns, full basis, mode direction, time/transaction changes, source/provider/tool
revocation, savepoint rollback, writes during validation, cycles, original parent
revocation and historical input changes. Strict mypy passed for the production
module; diff checks passed.

The full original consumer passed once, with unchanged source identity, formal
success and original resource release. Evidence:
`.local/delivery-r1b-assembly-callers/{report,attribution}.json` (before) and
`.local/delivery-r1b-historical-assembly/{report,attribution}.json` (after).
Both use the extended caller timers including assembly callsites.

| Measurement | Before | After |
| --- | ---: | ---: |
| Runner total | 112.809s | 118.307s |
| Owner execution | 96.300s | 98.160s |
| Wrapper CPU | 108.328s | 104.750s |
| Assembly loads | 999 | 905 |
| Historical assembly loads | 509 | 415 |
| SQL execute calls | 66,689 | 64,165 |
| Commit accumulated time | 4.370s | 11.361s |

After report interval: 118.460s; wrapper wall: 121.499s; maximum sampled method
notification delay: 2.560s. Reporter decision load: 2.577s; staging: 1.899s.
This establishes reduced repeated assembly work, **not an overall speedup**.
Commit time also increased; no causal explanation is inferred from one sample.
ModelOutput schema validation still runs 532 times; connection opens remain 677.

## Remaining Exit

Current P0 validation audit and compiler reuse are recorded in
[validation performance audit](validation-performance-audit.md). The 532 output
entries are top-level checks, including 509 persisted-history rechecks; live SSE
does not validate a complete ModelOutput on every chunk. Tool compiler reuse
removes rebuilds without a demonstrated end-to-end speedup. P1 must target the
repeated history/parse boundaries before considering a native validator engine.

R1b remains incomplete: <=15s fixed offline total and <=200ms maximum loop lag
are unpassed. Three final controlled samples, normal desktop question flows,
visible failure/cancel feedback and an authorized real Provider remain required.
No desktop rebuild, paid model request, push or publication occurred here.
R2 is not unlocked. Startup slowness remains deferred by the user.

Next bounded work must address the remaining local execution/validation cost and
long synchronous decision calls. Do not repeat an unchanged acceptance matrix,
add another cache without attribution, relax timeouts, weaken source/authorization/
durability checks, or treat worker offloading as proof of reduced total work.

## Historical Selection Batch Package

2026-12-10: user-approved first architecture package implemented in the original
worktree. Same-snapshot 16/64/100/500/1000-message tests reduce each coherent
selection read/hash/parse from N to one; 500/1000 are storage stress fixtures,
not an expansion of the 100-message production selection limit. At 100 messages,
context acquisition/build/publication/registration/check takes 2.841-2.996s
versus 6.111-6.477s in three paired samples. Temporary index memory increases.

The fixed four-role consumer with 16 selected messages succeeds before and after:
one sample each, 168.471s -> 116.632s test body, CPU 135.875s -> 98.047s. Maximum
loop delay is still 4.660s, so R1b remains incomplete. Full comparison isolates
this package from concurrent shared-worktree edits using temporary non-Git test
fixtures. Final targeted tests: 49 passed, one host symlink skip; strict mypy
passes for four production modules. No paid model or desktop/build release.
Details, exact counts/memory and Runtime/Audit invariant review are in the
[package record](validation-performance-audit.md#package-1-batch-historical-selection).

## Replay Material Handoff Package

2026-12-10: selected replay history and its artifact material now resolve from
one final-bundle traversal. The exact immutable bytes are reused during context
build and publication; source, dispatch, expiry and revocation checks remain
live at publication. Seventeen focused tests passed: 3 replay materialization, 7
context materialization, 5 lineage-scope and 2 adopted-replay tests. They cover
forged/split/duplicate groups, revocation during reads/build, same-transaction
ancestor revocation, changed basis and cache scope boundaries. Strict mypy and
`git diff --check` passed. The fixture shows `_materialize_stored` calls fall
from 3 to 2 for this path, with no claim of end-to-end speedup. Full consumer
performance and event-loop exits remain open.

## Replay Materialization And Reference Index

2026-12-10: a verification scope loads adopted replay source IDs once per Run;
the index expires with the transaction/thread/time/validation-revision scope.
An LRU retains at most 64 parsed documents and 16 MiB of serialized source
bytes. Its key includes a materialization rule version, Run and replay identity,
binding hash, and SHA-256 of the exact stored document bytes. Cached mutable
documents are copied at the boundary. The cache reuses only immutable embedded
structure parsing; current binding, source versions, artifact references,
expiry, authorization and ancestor revocation still run on each applicable
read. Releasing the Run clears its retained documents.

The common source path now carries `server_now` through `_fact`, so replay
lineage validation receives the current time without a duplicate `_current_source`
probe. A regression caught the earlier attempt to remove that override without
preserving the time argument; the corrected path passes the current revocation
tests. Eight replay/current-source tests passed; strict mypy passed for all five
changed production modules; `git diff --check` passed.

The same fixed four-response offline probe succeeded in both samples: 122.714s
before and 79.078s after. Notification delay P50/P95/P99/max changed from
185/2147/2654/2654ms to 102/950/1067/1067ms. These are single diagnostic runs
from different tracked working-tree revisions, so they show a useful direction
but do not isolate causality or meet the R1b targets. The current 79.1s total and
1.07s maximum remain above 15s and 200ms. Reports:
`.local/delivery-history-current-after-index/report.json` and
`.local/delivery-history-materialized/report.json`. Next, profile the current
assembly/lineage path before choosing another bounded change.

## Replay Materialization Cache

2026-12-10: repeated immutable replay parsing now uses a bounded process-local
cache keyed by the exact persisted document digest and its SQL binding fields.
The cache holds at most 64 documents and 16 MiB of serialized source bytes, and
the Execution Owner clears a Run's entries when it releases that terminal Run.
Changed bytes or row bindings miss the cache and undergo full structural
validation again.

A cache hit reuses only parsed immutable replay content and reconstructed
messages. Each read still reloads the replay row and verifies the current model
attempt/binding, source and ancestor validity, expiry and Artifact references.
Changed verification time, database write, another transaction, process restart
and Run release cannot reuse an authorization result. This reduces repeated
content materialization without granting action authority.

The generic source path now passes operation time through one `_fact` dispatch,
removing the non-replay Artifact's second replay probe while keeping the original
ancestor check. Twenty-one replay-scope, historical-source and generic-source
tests passed, including cross-transaction reuse, revoked-ancestor rejection,
changed-byte revalidation, Run-release cleanup and one-probe behavior. Strict
mypy passed for the five affected runtime modules; compile and diff checks
passed. No full Harness before/after sample was run, so this records a focused
reduction in materialization calls, not product-wide latency or R1b completion.

## Current Harness Attribution

The full profile after cache integration completed the same four-response
consumer with unchanged source identity. Across 32 instrumented methods, it
recorded 612 calls to `_verified_assembly`, 815 to `_lineage`, 579 to
`_load_lineage`, 561 to `_load_assembly`, and 22,597 calls through
`jsonschema.iter_errors`. These inclusive totals overlap and are attribution,
not additive wall time. Synchronous notification delays still peaked at
1.09s in `load_role_decision`, 0.98s in `completion_ready`, 1.74s in
`stage_completion`, and 0.78s in `accept_step`. Reports and `.prof` files:
`.local/delivery-history-materialized-profile/`.

A trial moving only `AgentRuntimeService.load_role_decision` to a worker reduced
notifications during that method to 0-47ms in observed samples, but the full
consumer requested Reporter twice and failed its four-response contract. The
trial was reverted. The same probe after revert passed with four responses in
51.182s; maximum notification delay was 1.091s. The worker trial shows that this
work blocks the loop, while its failed response contract shows that moving an
isolated facade method can change execution ordering. The next bounded package
must preserve decision loading and acceptance as one owned transition, with the
single-response/idempotency contract verified end to end.

## Owned Role Decision Worker

2026-12-10: `load_role_decision` now runs candidate materialization and ledger
registration together in one lifecycle-retained worker. Its read/write sessions
are created and closed on that thread; individual transactions keep their
existing commit boundaries. Repeated caller cancellation waits for worker exit
before propagating. This is not one new atomic transaction or a grant of fresh
authority: registration retains current owner, basis, source and adoption checks.
The existing synchronous role implementation remains available through its async
compatibility entry point. No additional cache or validator engine was added.

The fixed offline consumer completed exactly four physical responses, each HTTP
client closed once, one successful terminal result and released workspace claim.
Report: `.local/delivery-history-owned-decision/report.json`. Source identity
was unchanged during the sample (base `b09ce1e`, tracked source diff SHA-256
`28eee9474e8544528ea0f8213567166531cac936b620d7d0e261cf7d3c3da88e`).
Runner time was 41.392s versus the preceding reverted diagnostic's 51.182s;
these single samples do not isolate total-work improvement. Eight role-decision
loads had notification delays of 0.732-4.761ms. Staging still delayed its
notification by 567.854ms. These are method notification samples, not continuous
loop-lag percentiles or public control latency. R1b's 15s/200ms exits remain open.

Two new real-storage/offline-provider tests passed in 15.533s, covering repeated
caller cancellation, lifecycle retention, thread-local session closure, exact
idempotent readback without extra requests, and source revocation between
materialization and registration. Strict mypy passed for both production modules;
compilation and scoped diff checks passed.

The broader three-module test run completed 60 cases in 532.815s: 56 passed and
four cases failed (two subtest failures plus four error records). Both provider
variants of the inherited non-actor exposure test expect a planner exposure
rejection that does not occur; two legacy migration fixtures access absent
`compaction_model_requests` / `compaction_successors` tables. Re-executing those
four cases with both production modules loaded from `b09ce1e` reproduces the same
failures in 25.987s. No working files were reverted, and these existing failures
remain unresolved; this is not a green full-suite claim.

Next bounded package: attribute and reduce the remaining completion/acceptance
lineage work before further worker moves. Preserve real-time revocation and
commit checks; do not generalize this responsiveness improvement into completed
R1b or unlock R2. No paid Provider, desktop rebuild, push or publication.

## R1b Snapshot Scope Reduction

2026-12-10: role-state construction now keeps one replay verification scope for
the plan and evidence selected by one synchronous transaction and one operation
time. Evidence checks receive that operation time instead of sampling the clock
for every candidate. The same scope is also reused by source and acceptance
checks when the caller explicitly keeps the transaction open. A new transaction,
clock value, SQL revision, source revocation, expiry, owner change, or commit
boundary creates a new verification. The change does not reuse authorization
across transactions.

The focused lineage, revocation, and attribution tests passed (7 tests). The
fixed four-response offline benchmark still produced four requests, one final
result, and one close per transport. Two unprofiled runs after the change measured
23.955s and 27.762s from owner submission to terminal completion, with maximum
event-loop lag of 0.795s and 1.391s. Setup was 4.894s and 6.958s. The paired
samples exceed the 15s and 200ms R1b targets, and host variability remains
visible. Reports are `.local/r1b-snapshot-scope-b/report.json` and
`.local/r1b-snapshot-scope-c/report.json`. The benchmark measures a ready local
backend with fixture preparation reported separately.

The diagnostic attribution harness records inclusive async spans and exclusive
synchronous child-subtracted spans per thread. It found source assembly and
lineage work as the largest repeatable application path. cProfile caller graphs
remain unsuitable on this Python 3.13 multi-threaded run and are not used for
the acceptance decision.

After the snapshot scope change, one profiled run recorded 12,170 contract
validations versus 14,994 in the preceding diagnostic and 656 verified-assembly
calls versus 844. Graph execution dominated the remaining path. The graph wrapper
recorded 33 `ainvoke` calls totaling 35.1s with nested calls and 163 `aget_state`
calls totaling 1.0s. These spans overlap with enclosing calls and are diagnostic
only.

## R1b Acceptance Boundary and Remaining Work

The user confirmed the 15s limit starts at send on an already-ready backend and
ends at the formal terminal result. Backend startup and fixture setup have
separate budgets. The fixed four-response benchmark starts at the internal
Owner entry. Its result is sufficient to identify a local bottleneck and the
public preparation, acknowledgement and renderer remain to be measured.

The historical 41.392s was a unittest runner measurement. Its recorded method
spans total 10.684s, including model preparation (4 calls, 5.041s), role decision
loading (8, 2.474s), and graph completion staging (1, 0.579s). Its other 30.708s
cover uninstrumented production work and fixture overhead. The historical
samples cannot apportion those costs. The 568ms notification was sampled inside
completion staging. The new continuously sampled heartbeat measures a different
quantity and includes Owner startup.

The net breakdown from the newer snapshot-scope profile is 7.008s for fixture
setup, 36.576s from Owner entry to driver terminal outcome, and 0.959s for the
remaining runner time (assertions, fixture glue, and cleanup). Module setup was
2.094s outside the runner. The fixed transport has zero configured network or
model wait. One 36.737s unprofiled run on the same host is the timing reference.
Profiler overhead and ambient host contention were not independently isolated.

| Production phase | Calls | Inclusive wall time |
| --- | ---: | ---: |
| Model preparation | 4 | 6.85s |
| Local execution of model requests, including dispatch and settlement | 4 | 8.59s |
| Role decision loading and registration | 8 | 4.18s |
| Plan snapshots, acceptance evidence, and acceptance write | 7 | 2.24s |
| Completion readiness and staging | 3 | 1.74s |
| Formal terminal publication | 1 | 1.52s |
| Checkpoint writes | 85 | 0.92s |

| Synchronous work under those phases | Calls | Inclusive wall | Exclusive wall |
| --- | ---: | ---: | ---: |
| Source lineage loads | 579 | 12.98s | 0.02s |
| Assembly verification loads | 547 | 12.74s | 0.15s |
| Replayed model adoption bindings | 297 | 5.53s | 0.13s |
| Contract validator entry | 12,254 | 9.49s | 9.48s |
| JSON decoding through `contracts.validation.loads` | 26,142 | 2.55s | 2.55s |
| SQLite connect / begin / commit | 216 / 890 / 299 | 3.44 / 2.32 / 2.41s | 3.44 / 2.32 / 2.41s |
| SQL cursor execute | 35,763 | 1.66s | 1.60s |
| Owner storage identity | 977 | 2.81s | 2.81s |
| Artifact verified reads / writes | 188 / 43 | 0.79 / 1.03s | 0.51 / 0.46s |
| Terminal transaction barriers | 2 | 1.35s | <0.01s |

Async phases, recursive sources, and threads overlap. Exclusive time subtracts
instrumented synchronous children on the same thread. The validator count is
entry into the project validator. It excludes recursive schema evaluator calls.
The critical path is prepare, dispatch and settle, and adopt for each role,
followed by plan/evidence acceptance and formal termination. Moving the terminal
barriers can improve loop lag. The barriers' full measured cost is too small to
fill the local wall-time gap.

| Runtime responsibility | Required time and invariant |
| --- | --- |
| Replay materialization and raw Artifact read | At acquisition, reconstruction/import, and when material is read for dispatch. Verify exact output/continuation bytes, artifact ownership and references, schema and original attempt scope. Restore tool groups with exact adopted and retired results or recorded non-execution. |
| Active replay and plan/evidence ancestry | At each new execution admission or adoption transaction, resolve currently authorized dependency heads, expiry, exact versions and original identity. Original history can remain readable after a newer input head, while granting no authority for a new action. |
| Role decision and acceptance | Verify that the decision names an adopted response and current scope, that its evidence still belongs to the plan and step, and that completed dependencies still qualify. Graph routing may inspect a prior committed result. A new acceptance write must still fence revocation and pending input. |
| Formal terminal result | Keep the stopped graph position, drained writers, exact candidate, current evidence, result, workspace release, and receipt bound together. Recheck after external/async work and immediately before the atomic terminal write. |
| Audit and recovery | Reconstruct and verify originals at trust boundaries and for explicit audit. Normal history display uses durable message/result projections. Recovery loads durable state from business tables and LangGraph checkpoints, with append-only evidence available for verification. |

Registered replay now validates the immutable request and result when the
existing materialization is verified. Runtime compares the exact canonical bytes
against the adopted SQL attempt and still checks live ancestry, retirement,
protocol, registered artifacts, and expiry. Its existing materialization version
was bumped because validation responsibility changed. Context registration and
recovery bind the complete exposure reference before doing one current exposure
check. Reported diagnostic counts moved from 1,191 to 634 exposure checks.
The diagnostic's tracked source changed during execution, so its 35.524s and
operation totals are provisional rather than candidate comparisons.

The terminal storage phases run within the original lifecycle operation. The
checkpoint verifier stays on its original loop, and interruption waits for an
active storage phase to finish. The first sample that observes the entire
formal publication measured 1.583s wall with 17ms maximum heartbeat delay in
that phase. The same run still had 1.546s maximum global delay at Owner entry.
Preparation was 6.723s and Owner-to-terminal was 29.934s. Other diagnostic runs
were 36.737s before the change and 34.514s / 32.258s after replay and exposure
work. Ambient load and working-tree differences prevent attributing the entire
change to these patches.

The fixed scenario establishes a functional slice. Desktop submission and the
1s acknowledgement, installed desktop acceptance, and real Provider acceptance
remain open. The fixed timing and global loop gates remain open as well. The
next end-to-end decision concerns grouping repeated model-step and ledger
authority work into one check per transaction while retaining fresh send,
adoption, tool execution and terminal commit fences. Source representation and
historical provenance can be shared inside those operations. Snapshot or
Validator cache expansion alone does not address the measured critical path.

The committed `338b199` source export ran three times with Python 3.13.9 on
Windows 11 and 20 logical processors. The offline transport used identical
model responses and zero configured wait. All three samples report 50 applied
migrations, exactly four requests, one formal result, and one close per
transport. Source identity was stable throughout. Concurrent host test jobs
were observed during this series.

| Run | Setup | Owner to terminal | Whole-run max loop lag | Finalization max loop lag |
| --- | ---: | ---: | ---: | ---: |
| [1](../../.local/r1b-338b199-1/report.json) | 11.372s | 63.242s | 4.181s | 38ms |
| [2](../../.local/r1b-338b199-2/report.json) | 12.413s | 58.452s | 3.968s | 36ms |
| [3](../../.local/r1b-338b199-3/report.json) | 10.725s | 53.249s | 2.810s | 21ms |

The finalization tests covered rollback, one formal result, receipt replay,
pause, intervening input, revocation, and retention through repeated task
cancellation. The fixed scenario passed each functional run. Both local
performance gates failed in all three runs. Detailed attribution from the
development run is available at [the diagnostic report](../../.local/r1b-node-attribution/report.json).

The next trial gives each durable operation one owner for a duplicate runtime
check. The Ledger's existing source callback verifies the selected Basis.
Role adoption verifies freshness before projecting its context from that same
transaction. Model registration validates the newly allocated immutable step
before commit. When the transaction stages a limit receipt without a new step,
it checks the sources before committing the receipt. Reservation, dispatch,
provider retirement and result adoption retain their independent fences.

The same benchmark at lower host load measured 23.233s on `338b199` and
22.127s with the transaction changes. Driver CPU was 18.672s and 17.203s.
Whole-run max lag was 1.367s and 1.368s. A higher-load trial also completed in
52.291s following the 53.249s reference, with 4.171s whole-run max lag. Ambient
load changed between samples. The lower-load pair suggests a roughly one-second
end-to-end improvement and leaves 7.127s to the local wall-time limit even in the
fastest run. Reopen/limit, acceptance revocation, and original role readback tests
and the four-module strict type check passed. [Paired baseline](../../.local/r1b-338b199-paired/report.json)
[Paired trial](../../.local/r1b-transaction-candidate-paired/report.json)

The `1637976` runtime matches the source in the two trial reports. The third
sample ran with empty tracked diff at `1637976`. All three used the same
benchmark and migration set. On the third run the fixture took 12.030s and
Owner-to-terminal took 44.018s. No R1b performance gate passed.

| Sample | Setup | Owner to terminal | Whole-run max loop lag | Finalization max loop lag |
| --- | ---: | ---: | ---: | ---: |
| [High-load trial](../../.local/r1b-transaction-candidate-1/report.json) | 12.692s | 52.291s | 4.171s | 25ms |
| [Paired trial](../../.local/r1b-transaction-candidate-paired/report.json) | 5.904s | 22.127s | 1.368s | 12ms |
| [Committed source](../../.local/r1b-1637976-repeat-3/report.json) | 12.030s | 44.018s | 3.347s | 31ms |

The latest committed-source profile locates 11.90s in local model request
execution, 8.04s in model preparation, and 3.83s in role decision loading.
Four responses still traverse the original SDK and stream parser. The largest
remaining observed loop stalls include Owner startup, synchronous dispatch
factory and reservation, and SQLite writer contention during terminal
publication. Under sampled contention, the profiled finalization heartbeat
also reached 416ms. [Committed-source profile](../../.local/r1b-1637976-profile/report.json)

The remaining performance experiment belongs at the model preparation-to-send
boundary. The current source guard follows original model assemblies recursively
to re-establish provenance during production admission. A narrower runtime
operation would resolve the exact original dependency identities and versions
and perform one fresh query of the live heads, expiry, Provider/tool revisions,
and Run/Owner authority per protected transaction. It would still bind the exact
request and artifact bytes being dispatched. Expanded prompt and evidence
reconstruction remains useful at publication, persistent recovery, and explicit
audit. This needs a direct comparison that injects revocation or pending input
between preparation and send, between send and adoption, and before terminal
commit. Repeated provider measurement contributes 1.22s inclusive in this
profile. Eliminating that repetition alone would leave most of the fastest
observed 7.13s gap.

The authenticated HTTP path on `1637976` reached `recovering` with zero model
requests. The first graph advance raised `AGENT_CONTROL_DISPATCH_MISMATCH`
because the registered desktop profile exposed planner tools while the control
context still required an empty exposure. The independently committed
`dc1f466` contains the fix. In the source export, applying only the planner
role check and matching the fixture's expected tool list let the same public
prepare → confirm → formal result SSE path succeed with four fixed responses.
The sends were timed on a ready backend. Prepare took 2.750s, confirm 12.424s,
and send to the terminal SSE event 66.587s under uncontrolled host load.
The renderer's immediate feedback and the packaged desktop remain unmeasured.
[Failure](../../.local/r1b-1637976-http-diagnostic.json)
[Tightly scoped fix diagnostic](../../.local/r1b-1637976-http-planner-fix.json)

An export of `dc1f466` independently reproduced both desktop build blockers.
`python -m contracts.check` rejects the changed published
`schemas/logical-run-v1/run.schema.json`. The change came from `524ab4e` and
added `automatic.v1` history selection. The generated Electron backend bundle
also fails its freshness check. Packaging depends on settling the published
contract boundary for history selection and regenerating the desktop bundle
from the resulting schema. This build blocker is independent of the measured
R1b latency.
