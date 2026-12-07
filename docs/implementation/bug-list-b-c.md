# B / C Bug Intake

## Write Ownership

Created by the bugfix chat at the user's request on 2026-12-07. After this
initialization, only chats B and C may edit this file. A1, A2 and the bugfix chat
read it without modifying it. B and C coordinate edits to avoid concurrent
writes. This is an intake list, not permission to change another owner's code.

The bugfix chat records its work in [bugfix-tracker.md](bugfix-tracker.md).
Reporters update this list from the linked evidence after accepting a fix.
Use stable IDs and record reproduced behavior separately from static findings.
Include authorized paths, current writer, exact verification and final commit;
preserve failed runs rather than replacing them with later successes.

C workflow update from the user on 2026-12-07: C fixes simple bugs directly and
records complex bugs in this list, without directly messaging the bugfix chat.
The previous C-BUG-002/003 writer has released its paths to C. The user's later
Send-to-start requirement supersedes native generation confirmation. C owns the
replacement feature; the bugfix chat continues only defect repairs.

## Items

| ID | Defect | Status | Implementation Owner / Evidence |
| --- | --- | --- | --- |
| B-BUG-001 | Pause after verify_tool_group returns interrupts original observation accounting and leaves an unknown graph segment | Closed; A2 committed and verified | `34fce81`; [bugfix-observation-pause.md](bugfix-observation-pause.md); original failures 71.351s / 139.326s and narrow 38.027s preserved; real Driver regression 181.541s passed |
| B-BUG-002 | Retry decision does not bind its supplied step/outcome to the actual active retry_gate checkpoint | Closed; A1 accepted in A65 | `e0d9278`; [model-retry-resolution-status.md](model-retry-resolution-status.md) and [bugfix-a1-a2-results.md](bugfix-a1-a2-results.md); original active adapter/coordinator proof and exact transaction comparison verified |
| B-BUG-003 | Corrupt internal input receipt JSON escapes as caller ContractError / HTTP 422 | Closed; A1 accepted | Included in A64 `48f163b`; original duplicate-key probe took 11.408s; source faults now retain storage classification |
| B-BUG-004 | Original logical Owner performs long synchronous graph work on its asyncio loop during a one-read/five-request task | Open; B121 reproduced ready-notification delays and CPU hotspots, production repair/control acceptance still pending | B119 `43edb99`: preparation 92.812s and 600s observation timeout. B121 `ccf3c8a`: bounded two-step probe, actor ready-notification delay 5.771s without profiler; repeated contract/replay checks measured. [Diagnosis](session-b-responsiveness.md). No fix assigned or production edit. |
| C-BUG-001 | Electron ESM top-level whenReady await prevents native test startup | Closed; C confirmed actual native window opens | Included in C78 `c98d735`; main() entry fix |
| C-BUG-002 | Native test assertion failure can exit with code zero | Closed; source repair integrated in C82 | [C82 integration](../../desktop/docs/session-c-repair-integration.md); actual staged hidden Electron failure exited 1 through original cleanup; assertions and 120s watchdog retained; native paging excluded |
| C-BUG-003 | Windows native confirmation truncates required digest lines and oversized summaries are not bounded by visible height | Superseded by user; source replacement accepted, installed acceptance pending | C108/C110 use real composer Send and original main/SDK with no generation modal; [source evidence](../../desktop/docs/session-c-logical-send-electron.md). [Original native evidence](bugfix-c78-handoff.md) remains, full pagination was never accepted. |
| C-BUG-004 | Same-Run answer/approval receipts do not bind the original interaction target, revision and submitted decision/values | Closed; source repair integrated in C82 | [bugfix-control-receipts.md](bugfix-control-receipts.md) and [C82 integration](../../desktop/docs/session-c-repair-integration.md); seven old-code failures in 2.9007463s, author 83 cases in 4.0311118s, C isolated 83 cases in 3.078s/no skip |
| C-BUG-005 | Destroying an Electron 45.6.1 open-dialog owner on Windows leaves the original showOpenDialog Promise pending | Mitigated in C93; programmatic dismissal remains open | Two actual 30s watchdog failures; final composition retains the visible parent/modal and joins OS Cancel. No late path is accepted. [C93 evidence](../../desktop/docs/session-c-offline-model-settings.md); current scope is offlineModelPicker.ts and its Electron test. No active external writer; do not add production Win32 automation or force-exit without lifecycle design. |
| C-BUG-006 | Intermittent original 20-second startup timeout in C110 source Electron harness on immutable A91 read-only mode | Open investigation; later source runs passed, root cause unverified | Two starts failed before Send; exact BACKEND_STARTUP_TIMEOUT/SIGTERM captured, zero secret reads. Later instrumented Listening15.469s and complete flow73.599s. [Evidence](../../desktop/docs/session-c-logical-send-electron.md); no repair owner assigned. Test injection/host load/import cost remain possible; this does not prove the separate A95 combined-mode A-BUG-012 has the same cause. Keep20s gate. |

## Current Coordination

- B-BUG-001/002 are committed; no current exclusive repair assignment remains
  for their original reproduction scope. Later distinct defects need new entries.
- All generation feature paths and the C-BUG-002/003 repair paths are released
  to C. Send-to-start, API Key integration and conversation approval UI are C's
  feature work, not pending work for the bugfix chat.
- C-BUG-002/004 source integration is completed in C82. No installed rebuild or
  installed acceptance is implied by those source/test closures.
- Native Cancel only proved zero credential reads/uploads. It did not prove
  complete pagination. C110 accepts source Send replacement; installed acceptance
  remains pending. C-BUG-006 preserves the separate startup investigation.

## B-BUG-004: Logical Owner Event-Loop Blocking

Observed on the immutable 43edb99 worktree (A90 ea341fe plus B118), with installed
ChatDeepSeek streaming over offline MockTransport, real SQLite/Windows native
read and original Owner. The test has five bounded fixture model responses and
one read of a 22-byte file; no paid endpoint or deliberate transport delay is
involved. asyncio debug output reports individual RunnableCallable task steps
of 22.421s, 56.125s and 92.812s returning logical-model preparation. Other graph
steps report 40.500s, 50.782s and 60.453s. A 600s passive result wait expired
after reporter response (whole test 615.822s); original cleanup completed.
The final run independently observed preparation steps of 22.750s, 58.704s and
93.406s; it passed the functional assertions in 795.052s under a longer passive
observation bound. The functional pass does not close this issue.

`agent/model_call.py:prepare` awaits the ordinary runtime port, while
`runtime/agent_runtime.py:prepare_logical_model_step` calls the synchronous
`_prepare_model_step` directly on that loop. This is a concrete unyielding-work
path. The debug durations establish observed loop blocking, not a CPU profile:
time spent in schema/lineage checks, SQLite, artifact reads and host contention
has not yet been separated. Cancellation/HTTP notification latency has not been
measured and no data-loss or false terminal result is claimed.

This needs a scoped profile plus a heartbeat/control-latency reproducer before
choosing a repair. Any off-loop work must preserve original lifecycle admission,
transaction/thread ownership, source freshness, cancellation retention and
cleanup; caching must not weaken identity/hash/lineage validation. Raising a
test observation timeout supplies no responsiveness fix. No source path is
currently assigned or reserved for repair; no message was sent to the bugfix
chat. B119's semantic result is recorded separately in session-b-progress.md.

### B121 Diagnostic Follow-Up

A bounded original logical Owner probe on isolated `ccf3c8a` completes one
offline planner response, prepares the actor and then cancels its actual request.
Final unprofiled preparation took 1.884s/5.801s, with 1.656s/4.953s loop-thread
CPU. Another thread's posted notification could run only after those calls
returned, delayed by 1.879s/5.771s. Original cancellation then completed with two
HTTP closes, retired attempts, one cancelled/not_run result and released claim.
These are ready-notification measurements, not public control-latency results.

The separately perturbed actor cProfile counted 1395 contract validations,
117 primitive/324 total replay `_stored` calls and 32 `_binding` calls for the
only prior accepted model step. Contract validation consumed 9.224s cumulative
inside the 15.298s profiled preparation; replay/source paths overlap that cost.
This identifies substantial synchronous validation/replay CPU without proving
exponential growth or accounting for the full earlier late-history workload.

The optional diagnostic and its cancellation regressions are B-owned. Two
probe-retention/baseline-reporting P2 issues found in static review were locally
fixed and tested; they do not close the production bug. Full metrics, exact
hashes, reproduction commands and repair constraints are recorded in
[session-b-responsiveness.md](session-b-responsiveness.md). No A production file
was changed, no new repair writer was assigned and no bugfix chat was messaged.
