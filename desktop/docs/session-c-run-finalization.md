# Actual formal-result consumption (Round 33)

C consumes A's stable `6df41b6` finalization fixture through its existing
read-only desktop boundary. No production DTO, capability, finalizer or UI
behavior changes in this round. A explicitly approved the existing
`FinalizationTests.ready()/finish()` signatures for this consumer test.

`tests/run-finalization-producer.py` drives the actual four-role graph to a
completion candidate using offline SDK HTTP responses, with real business and
checkpoint SQLite stores and artifact files. Before finalization the public
snapshot remains running and has no result message identity. An injected
`run.finished` transaction failure leaves the complete snapshot unchanged.
Successful finalization publishes the unique registered redacted result and
releases the claim; validation remains `not_run`. Replaying finalization adds no
message, event, attempt or artifact rows. A fresh database/query instance reads
the identical terminal snapshot.

The producer obtains snapshots and persisted SSE frames from `ObservationApi`,
and reads the actual registered result with `ProjectionContentService`. Raw
report, foreign-Run and wrong-digest reads are refused. The display text is
`[redacted] complete`, with the fixture secret absent and the original Message
digest and complete character count preserved.

`tests/run-finalization.test.mjs` validates these facts with C's frozen codec,
then relays the actual snapshots/frames through an authenticated Node HTTP/SSE
server into `BackendHttpTransport` and `RunStore`. A terminal event triggers an
authoritative snapshot read; the client does not infer success from the
candidate. A new store loads the same result without opening another terminal
stream or adding a duplicate message. `ProjectionContentModel` consumes the
actual K6 pages and verifies the original digest/length.

Verification, from `desktop/`:

```powershell
npm run build:desktop
node --test tests/run-finalization.test.mjs tests/run-store.test.mjs tests/projection-content.test.mjs
$env:DEVFLOW_PLAYWRIGHT_MODULE='D:/CodexDownloads/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright'
$env:DEVFLOW_BROWSER_CHANNEL='msedge'
node tests/run-finalization.browser.mjs
```

Build and all 40 focused Node cases pass without skips. The first Node run
incorrectly expected a null `result_message_id`; the actual frozen projection
omits that optional field until finalization. The assertion now checks absence.
Two Edge navigation attempts timed out during Vite's cold dependency scan/bundle
before business assertions. The harness now explicitly prebuilds its dependency
set before navigation and scopes message-body interaction to the formal result.
The next run exposed a test assumption of one read: React StrictMode intentionally
cleans up and remounts the reader. The assertion now allows at most two reads,
all bound to the same original Run/artifact/hash/offset.

The complete final Edge run passes: candidate/rollback remain active, committed
success retains `not_run`, the redacted body opens through both result and
message views, and remount/reopened facts preserve identity. Desktop (1365x1050),
mobile (375x812), English/Chinese and dark theme checks pass without page errors
or document overflow. The three inspected screenshots are
`output/playwright/run-finalization-{desktop,mobile,dark-mobile}.png`; text and
controls do not overlap. Browser/server cleanup completed with exit code zero.

This evidence uses actual A graph/finalization/data components, offline model
responses, a controlled HTTP/SSE relay and a React preview. It does not establish
public production Agent/control integration, installed Electron consumption of
this new finalizer, independent task validation, or a fixed-build G3 result.
The installed runtime and distribution were not rebuilt with A's in-progress
0023/0024/0025 work. Discovery/creation/control, recovery evidence, detailed Diff
and validation bodies, active-Run shutdown and installer/upgrade remain open.

## Round 36: actual cancellation result consumption

A approved consumption of the stable internal RunCancellationService 43bbe37
and AgentRuntimeFixture construction. The new run-cancellation-producer.py
opens the actual production root graph with business/checkpoint stores and
registered artifacts, records an unapplied guidance entry, then accepts the
original cancellation request. No Provider or credential read is performed.

Intent acceptance exposes cancelling without a formal result. Injecting a
run.finished transaction failure leaves that entire snapshot unchanged and the
claim retained. Retrying the same settlement publishes one authoritative
cancelled result, releases the claim and marks the original guidance not_applied
with RUN_CANCELLED while preserving applied_input_seq=0/received_input_seq=1.
Validation remains not_run. Original request/settlement replay adds no messages,
events, model attempts, artifacts or receipts; fresh queries read identical facts.

Both success and cancellation now use the same Node consumer assertions and
browser harness. For cancellation, actual intent events refresh the streaming
store to cancelling; subsequent committed terminal events refresh it to the
complete cancelled snapshot and close the subscription. Reload does not reopen
a terminal stream. All transport requests are GET. Actual K6 content preserves
the formal Message Run/artifact/hash/character-count binding; raw retirement
evidence, foreign-Run and wrong-hash reads are rejected.

Verification from desktop:

```powershell
npm run build:desktop
node --test tests/run-finalization.test.mjs
$env:DEVFLOW_PLAYWRIGHT_MODULE='D:/CodexDownloads/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright'
$env:DEVFLOW_BROWSER_CHANNEL='msedge'
node tests/run-finalization.browser.mjs --cancelled
node tests/run-finalization.browser.mjs
```

Build and all six Node cases across two suites pass in 53.688s with no skips.
The actual Edge cancellation scenario passes intent/rollback/terminal display,
result/message tabs, unapplied guidance, bound body reads, remount/fresh queries,
English/Chinese and desktop/mobile/dark checks. The initial Vite/Edge startup
was slow but completed without test failure. The three inspected screenshots
are output/playwright/run-cancellation-{desktop,mobile,dark-mobile}.png; there
is no document overflow or overlapping content. Browser and server exited.
The shared browser harness's original success scenario also passed after the
change. Its desktop/mobile/dark screenshots were inspected again, without
overflow or overlap. Both test servers and browser children exited normally;
node --check and git diff --check pass.

This is consumption of actual internal cancellation facts through ObservationApi,
K6, a controlled authenticated HTTP/SSE relay and React. It does not expose a
public cancel route or establish installed active-Run shutdown, old-owner recovery,
machine validation or G3. The cancellation fixture stops before model dispatch;
B's inflight SDK cancellation and A's process/graph drainage are separate
evidence. No production UI/DTO/capability or distribution is changed.

## Round 37: terminal transaction fault boundary

A's pending shared terminal writer moves cancellation's final run.finished
event outside cancellation.py. The consumer's earlier private _event patch
would no longer inject a terminal failure after that refactor. Both actual
success/cancellation producers now inject StorageError immediately after the
real MessageRepository.create stages the current Run's formal result.

The fault callback verifies that the expected terminal status and Message row
are visible inside the original transaction, then raises. After rollback the
new Message cannot be read and the entire authoritative snapshot matches its
pre-terminal value. The existing retry/replay, claim, input-disposition, K6,
codec and HTTP/SSE assertions remain unchanged. This uses the established
message repository boundary and does not depend on a private event helper's
module location.

node --test tests/run-finalization.test.mjs passes all six cases in 63.262s,
without skips. git diff --check passes. No renderer, transport, DTO or production
implementation changed, so the previous browser evidence remains applicable;
the browser was not rerun for this test-only fault-injection change. Actual
failed-result consumption still awaits A's stable failure-service handoff.

## Round 38: actual capacity-failure result consumption

A's stable 682018e RunFailureService and RunFailureTests fixture now supply the
third scenario in the same C consumer suite. The actual configured root reaches
the mandatory-capacity refusal before credential, transport, model or tool I/O.
The failure intent is obtained from the original coordinator's captured cause;
the consumer does not pass an error code to authorize termination.

The actual ObservationApi snapshot transitions from running to recovering with
no formal result. A test-only fault after record_terminal_retirement has written
the original transaction verifies that the failed Run status, Message and 0026
retirement proof are staged together. Raising StorageError rolls all of them
back: the snapshot remains recovering, the Message/proof are absent, the claim
remains held and the guidance entry remains received.

Successful settlement commits failed with stop_reason=CONTEXT_LIMIT_EXCEEDED,
no cancel timestamp and validation=not_run. The original unknown graph segment
is unchanged; exactly one terminal retirement row binds its evidence and formal
Message. The pending guidance becomes not_applied/RUN_FAILED. Replaying the
original intent and settling through a rebuilt service with the same owners
adds no messages/events/artifacts/receipts/retirement rows or checkpoint writes.
Fresh queries return the identical authoritative snapshot.

The shared codec/HTTP/SSE/store consumer verifies recovering is not terminal,
then loads the complete failed snapshot and closes its stream. K6 serves only
the registered plain-text projection with the original Run/artifact/hash/length;
raw retirement evidence, foreign-Run and wrong-hash reads are rejected. The
renderer opens that same body from the result and Messages views and preserves
it after remount and fresh queries. Unapplied input and not_run remain explicit.

Verification from desktop, reusing the unchanged compiled C production modules:

```powershell
node --test tests/run-finalization.test.mjs
$env:DEVFLOW_PLAYWRIGHT_MODULE='D:/CodexDownloads/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright'
$env:DEVFLOW_BROWSER_CHANNEL='msedge'
node tests/run-finalization.browser.mjs --failed
```

All nine Node cases across success/cancellation/capacity-failure pass in 62.632s
without skips. Actual Edge failure checks pass at 1365x1050 and 375x812, including
English/Chinese and dark theme. The three inspected screenshots are
output/playwright/run-failure-{desktop,mobile,dark-mobile}.png; no overlap,
document overflow or browser errors occurred. Node syntax and diff checks pass.
The browser, temporary server and producer processes exited normally.

This is actual internal-service and read-only consumer evidence for one local
capacity-refusal fixture, with zero Provider I/O. It does not open public Run
controls, establish installed lifecycle handling or satisfy the fixed G3/E10
matrix. Production code, schemas, renderer behavior and distribution are
unchanged; A/B's in-progress pause/context changes remain outside C's commit.
