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
| B-BUG-004 | Original logical Owner performs long synchronous graph work on its asyncio loop during role processing | Open; preparation repaired, later-role blocking measured in B167 | `b158353` retained worker plus `34017c3`/`5593688` replay reuse; B157 clean consumption retained. B167 actual four-role success1/233.500s measures evaluator result9.456195s, reporter result8.742759s and completion staging5.781585s notification delay; four preparations yield (max0.040408s). All28 other measured calls handle the posted callback only after return. [Exact shared-source evidence and retained failures](session-b-responsiveness.md#b167-full-four-role-notification-measurement). No new repair writer/direct bugfix message. |
| B-BUG-005 | Committed replan replay retains the old graph trigger instead of the original replan reason in the next planner request | Closed for original source replay scope; B157 independently verified committed repair | `b158353`, consumed on clean `36f4aea`: unchanged actual Owner probe1/39.213s and3 rejection cases4.134s/no skips. Original89.206s failure retained; [evidence](session-b-logical-replan.md). Does not establish old-epoch or installed recovery. |
| C-BUG-001 | Electron ESM top-level whenReady await prevents native test startup | Closed; C confirmed actual native window opens | Included in C78 `c98d735`; main() entry fix |
| C-BUG-002 | Native test assertion failure can exit with code zero | Closed; source repair integrated in C82 | [C82 integration](../../desktop/docs/session-c-repair-integration.md); actual staged hidden Electron failure exited 1 through original cleanup; assertions and 120s watchdog retained; native paging excluded |
| C-BUG-003 | Windows native confirmation truncates required digest lines and oversized summaries are not bounded by visible height | Superseded by user; source replacement accepted, installed acceptance pending | C108/C110 use real composer Send and original main/SDK with no generation modal; [source evidence](../../desktop/docs/session-c-logical-send-electron.md). [Original native evidence](bugfix-c78-handoff.md) remains, full pagination was never accepted. |
| C-BUG-004 | Same-Run answer/approval receipts do not bind the original interaction target, revision and submitted decision/values | Closed; source repair integrated in C82 | [bugfix-control-receipts.md](bugfix-control-receipts.md) and [C82 integration](../../desktop/docs/session-c-repair-integration.md); seven old-code failures in 2.9007463s, author 83 cases in 4.0311118s, C isolated 83 cases in 3.078s/no skip |
| C-BUG-005 | Destroying an Electron 45.6.1 open-dialog owner on Windows leaves the original showOpenDialog Promise pending | Mitigated in C93; programmatic dismissal remains open | Two actual 30s watchdog failures; final composition retains the visible parent/modal and joins OS Cancel. No late path is accepted. [C93 evidence](../../desktop/docs/session-c-offline-model-settings.md); current scope is offlineModelPicker.ts and its Electron test. No active external writer; do not add production Win32 automation or force-exit without lifecycle design. |
| C-BUG-006 | Original 20-second backend startup timeout in source Electron and the immutable C111 logical read-only package | Open; C115 sampled concrete startup hotspots, production repair/installed acceptance pending | C110 source: two failures, later complete source passes. C111 package `dadca8660b9c`: two new-consumer launches and the existing packaged regression independently fail with BACKEND_STARTUP_TIMEOUT/SIGTERM, zero sends/secret reads. C113 source question launch also fails before Send. C115 sampled private-runtime CLI Listening17.034s/CPU14.984s; 41/145 samples at connection FULL initialization, plus imports/URI validation. These CLI diagnostics are not installed acceptance. [Installed evidence](../../desktop/docs/session-c-installed-logical-send.md), [source evidence](../../desktop/docs/session-c-logical-send-electron.md), [question attempt](../../desktop/docs/session-c-question-electron.md), [C115 samples](../../desktop/docs/session-c-startup-diagnostic.md). No repair owner assigned; keep20s gate. A95 combined-mode A-BUG-012 remains separate. |

## Current Coordination

- B142 cross-reference to A-BUG-013: on isolated c4aa0cf, the first offline
  compaction-capacity test logged a 10.000s synchronous ModelGateway send
  interval and unknown/MODEL_TIMEOUT followed by completed retry. The combined
  two-test run failed in134.365s (also a separate nonexistent test table).
  After correcting that table and pre-importing installed ChatOpenAI, both
  capacity tests passed in177.020s with the original10s timeout unchanged.
  This is no responsiveness repair or causal attribution; retain the original
  A-owned issue and B-BUG-004 as separate unresolved investigation scopes.
  Evidence: [B142](session-b-compaction-contract.md#b142-oversized-valid-replacement-refuses-successor-registration).
  No new repair writer or direct bugfix-chat message.

- B-BUG-001/002 are committed; no current exclusive repair assignment remains
  for their original reproduction scope. Later distinct defects need new entries.
- B157 independently consumes committed B-BUG-004/005 repairs on clean36f4aea
  in the reused B directory. Original preparation callbacks now run before return;
  wider B004 remains open. The exact committed-replan trigger is restored and
  invalid/stale-without-receipt negatives pass, closing B005's original scope.
  Failed reproductions below remain historical evidence, not current status.
- All generation feature paths and the C-BUG-002/003 repair paths are released
  to C. Send-to-start, API Key integration and conversation approval UI are C's
  feature work, not pending work for the bugfix chat.
- C-BUG-002/004 source integration is completed in C82. No installed rebuild or
  installed acceptance is implied by those source/test closures.
- Native Cancel only proved zero credential reads/uploads. It did not prove
  complete pagination. C110 accepts source Send replacement; installed acceptance
  remains pending. C111 built a new immutable candidate but installed startup
  is blocked by C-BUG-006; C97 remains the previously verified package. No
  production path is reserved for a C-BUG-006 repair and no bugfix chat was sent.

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

## B-BUG-005: Committed Replan Loses Its Trigger On Graph Replay

B124 reproduces a business-commit/checkpoint-write window using the original
logical Owner, real SQLite stores and two offline installed ChatOpenAI calls on
isolated `3f7d770`. The exact actor dispatch node commits one replan and its plan
invalidation without a saver write. Reentering that unchanged checkpoint with
the original coordinator then stores the previous trigger as the next planner
request's `purpose_ref`, instead of the committed replan's `reason_ref`.

The first invocation returns the correct reason. The real ledger also replays
that exact reason and rejects a changed reason, without adding another row.
However, `run_graph.dispatch` checks the fresh decision basis before reaching
`record_replan`; the committed invalidation makes the original basis stale and
the early input-sync return does not restore the committed trigger. The next
role preparation persists the old checkpoint value. This is a reproduced
binding defect, not merely a static possibility.

The final diagnostic failed in 89.206s after verifying two logical steps, two
attempts, 40 tokens, one finished event, typed loop-limit failure/not_run,
released claim, no tool calls, two original transport closes and terminal-owner
release. No third request/context was built: max_loops=2 stops that next planner
before dispatch. Consequently this evidence does not establish a downstream
prompt omission, unsafe action, process-kill recovery or epoch takeover.

This is a complex shared graph/business receipt boundary. B owns the graph and
probe; A owns the replan ledger/facade. No repair writer is assigned, no production
file was edited and no report was sent to the bugfix chat. Repair must distinguish
the exact committed receipt from an uncommitted stale proposal, preserving the
original identity/decision/source binding and current authorization before any
new action. Broadly accepting stale role decisions is not an acceptable fix.
Keep replay idempotency, changed-ref rejection, no duplicate counters and the
ordinary stale-without-receipt case as regression requirements. Full command,
hash, initial weaker pass and subsequent failures are in the linked evidence.

## C120: Named-Tool Startup Follow-Up

### C122 Current Committed Package

Clean committededb19d11e964b35c73af9632618c9db294538810/tree
20a2de2d3da2683c8bb3c87e5c50b3d3a5d33e2e builds a new precompiled unsigned
20,822-file package, payloadfc72f559c69207407906b5ea2403550149e7448f96d4853765279372e764ace9.
Full desktop/contracts/package verification passes. One original installed
consumer still fails at unchanged20s BACKEND_STARTUP_TIMEOUT/SIGTERM before
readiness/Send, with reads0/confirms0/no SDK connection. Failure reporting starts
85.002s after the post-inventory timer including copying/launch. The original
assertion now survives diagnostics; failure screenshots succeed and were inspected.
Fixture %TEMP%/devflow-installed-send-Vh9HOk and zero-count exit.json retained;
test-owned processes ended. Exact evidence:
[C122](../../desktop/docs/session-c-installed-logical-send.md#c122-current-committed-candidate).
Newly inspected02d0d92 smoke covers a zero-Run backend adapter, not this packaged
workflow; 618a738/41a1cc7 storage/validation commits are included without claiming
they repair startup. No identical candidate repeat or direct bug-chat message.
The same blocker has persisted through three resumed C turns; full C is blocked,
not complete, pending relevant stable change and the other documented inputs.

### C121 Installed Follow-Up

C121 additionally consumes committed `41608a7` packaged checked-hash bytecode,
which the source bridge did not exercise. Exact backend/desktop0afdb7a and
test treedeaf130e66669b30ceb6041b76e609d3a3327167 build a new unsigned20,815-file
named-tool package, payload51bba0c9b1523b71c48502158c4d7b52895dd944d79a3ec664775d87bd697416.
Full build/contracts/inventory pass. One actual relocated installed launch still
fails at original20s BACKEND_STARTUP_TIMEOUT/SIGTERM before readiness/Send,
reads=0/confirms=0/no SDK connection. Failure reporting starts80.665s after its
post-inventory timer, including copy/launch. The later screenshot15s timeout is
a separate diagnostic failure, now guarded in the consumer without another
product run. Fixture processes ended; no repeated candidate launch or bug-chat
message. Both original startup scopes remain open, not a proven common cause.
[C121 evidence](../../desktop/docs/session-c-installed-logical-send.md#c121-precompiled-named-tool-candidate)
retains the package/interpreter/lock identities and exact failure fixture.

### C120 Source Attempt

2026-12-09. New normal combined CLI `3534236`, telemetry startup-order fix
`8fc415a`, portable catalogs `bd9a402` and CSP question fix `0afdb7a` are committed.
C120 consumed exact backend/desktop `0afdb7a` in isolated test tree
`956f7ea911aa4985babc9287c011468d58d90dd4`; full desktop build/contracts passed.
One actual Electron question attempt still exited1 at original20s
`BACKEND_STARTUP_TIMEOUT`, with original child SIGTERM, zero Send/credential
reads/uploads/SDK calls. Import timer9.376s, database end10.286s, combined
`prepare_desktop_agent` start10.510s; no end/composition/Listening followed.

This is a new baseline and normal named-tool mode, not a retry of C111's unchanged
readonly package. Track its original initialization interval with A-BUG-012;
the common cause with C-BUG-006 remains unproved. Both stay open. The telemetry
repair does not close cold-start reliability. No repair writer was assigned,
no repeated identical launch or timeout change occurred, and no bugfix-chat
message was sent. Full source fixture/screenshot/limits are in
[C120 question evidence](../../desktop/docs/session-c-question-electron.md#c120-published-named-tool-baseline).

## C-BUG-006: Installed Startup Follow-Up

C111 archives `a7c646df74eaab97674816ebc97646f2047e1597`, stages the locked private
runtime and builds an unchanged ASAR application with payload
`dadca8660b9cd8fd16d8141e5c0c7ba4e827c1e7a9ed48273f50aa018252d018`.
Two relocated new-consumer launches fail at the original main 20-second
BACKEND_STARTUP_TIMEOUT gate, before any Run/credential work. An independent
run of the existing packaged-application test, without new probes, fails at the
same gate. All three commands exit 1 and their original children exit SIGTERM.
No backend or launcher source was modified and the timeout remains unchanged.

Reproduce from `.local/c111-source/desktop` with
`node tests/packaged-application.electron.mjs <absolute-release-directory>`;
the full path, build hashes, new consumer, retained fixtures and screenshot are
in [C111 evidence](../../desktop/docs/session-c-installed-logical-send.md).
The existing test verifies the original package before launch and does not read
a credential or send a task. This avoids relying on the newer test's probes.

A bounded diagnostic on that package's private Python reaches Listening in
16.531s, with imports9.562s, read-only preparation5.328s, execution composition
0.828s and398 total SQLite connections. It then performs original safe shutdown.
This separate diagnostic did not use the relocated Electron startup path, so it
does not close the bug. Cold filesystem scanning, import/validation cost and
host contention remain unseparated. The evidence does not establish a common
root cause with A95's different combined-mode A-BUG-012. No repair assignment or
startup-policy change is implied; source/installed acceptance remains distinct.

### C113 Source Question Follow-Up

The opt-in question consumer against immutable A91 backend and verified C112
desktop build also fails before Send with BACKEND_STARTUP_TIMEOUT/SIGTERM.
It performs zero credential reads/uploads/question commands. The preserved
`devflow-electron-send-DB2GD3` fixture records imports10.672s, initialization
end11.485s and read-only preparation11.781s to16.625s; no composition/Listening
stage was recorded. The original20s gate remains unchanged. One failed attempt
is retained; there was no equivalent retry solely to obtain a pass. Static
consumer corrections and an offline SDK/schema fixture check do not close the
startup bug or establish question acceptance. Full command, source trees and
failure screenshot are in the linked C113 evidence. No new repair assignment
or direct message to the bugfix chat occurred.

### C115 Startup Sampling Follow-Up

One bounded test-owned sampling entry ran the exact C111 package's private
Python/application and original fd3/HMAC, preserving the20s gate. It reached
Listening17.034s and original safe shutdown/exit0; complete package hashes were
unchanged. Python duration16.968s included14.984s process CPU and145 samples.
Forty-four sampled main-thread frames were in SqliteDatabase._connect;41 were
at installed line100 `PRAGMA synchronous = FULL`. Thirty-nine connect stacks
included prepare_desktop_readonly and four included compose_desktop_execution,
through repeated catalog registration/publication/artifact snapshot reads.
Another40 samples were Python import path stat and22 were rfc3987.match through
jsonschema URI-reference checking. These are concrete investigation targets,
not a proof that durability/validation may be removed or cached without bounds.

The maintained diagnostic and raw report/hash paths are in the linked C115
evidence. It uses a sampling wrapper and verifies all installation files before
launch, so it is neither cold relocated Electron startup nor a repair. No
identical acceptance run was retried, no production source changed and no writer
was assigned. Preserve C110/C111/C113 failures and the20s gate. Any optimization
must retain original transaction and source/catalog validation semantics; the
original installed/question consumers still need acceptance after a real repair.
