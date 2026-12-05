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
