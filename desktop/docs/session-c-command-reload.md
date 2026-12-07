# Original commands after renderer reload (Round 60)

Date: 2026-12-07 (Asia/Shanghai). C59 is 8e6d7e9. This round fixes a
reproduced composition defect rather than adding another equivalent history
consumer or enabling an unpublished backend capability.

## Reproduction

A single real RunControlBroker retained an unknown submitGuidance request while
two successive RunActionsModel instances represented the renderer before and
after reload. Both submitted identical text. The transport recorded two requests
with before_reload and after_reload keys. Main retained the original fingerprint,
but only rejected reuse of that same key; a new renderer could send another key.
This could duplicate an input when the original HTTP receipt was lost.

## Corrected Behavior

Main retains the original bounded typed command alongside its fingerprint. A
scope includes Workspace/Session/Run and operation; question/approval scopes also
include their exact target, revision and version. While a command is in flight,
a replacement key receives COMMAND_IN_FLIGHT with no additional HTTP request.
For an unknown original, a replacement receives COMMAND_OUTCOME_PENDING and the
original command through the existing fixed IPC result. Different operations,
including independent emergency cancel, are not blocked by unresolved guidance.

The renderer models retain the returned original key/body without dispatching it.
The visible notice distinguishes the original request from the new unsent draft.
Only explicit Retry original request sends the retained body. False, zero and
fractional answers remain unchanged, and an opposite approval decision cannot
replace an unresolved original. Guidance/recovery replacement drafts survive an
accepted original until a fresh authoritative receipt revision permits another
explicit action. No local Run state or verification fact is invented.

When main already knows an accepted receipt but IPC detects that its renderer
owner changed, it marks delivery unresolved. Replacement keys remain blocked;
requesting the original returns the cached accepted receipt without another HTTP
call. Such entries are not evicted as disposable receipts. Returning retained
content also rechecks renderer ownership, so old documents cannot receive it.

Retention remains bounded by the existing 64-command main history and frozen
request limits. No new HTTP route, IPC channel, capability, automatic retry,
localStorage command journal or backend schema is introduced. Main authority and
reference-approval proof remain unchanged. This covers a surviving main owner
and its observed renderer-delivery failures, not durable cross-application
restart recovery or an exactly-once delivery guarantee.

## Verification

```powershell
cd desktop
npm run build:desktop
node --test tests/workbench-control-binding.test.mjs tests/run-control.test.mjs tests/run-control-ipc.test.mjs tests/run-actions.test.mjs tests/human-interaction.test.mjs tests/run-recovery.test.mjs tests/approval-review-ipc.test.mjs
$env:DEVFLOW_PLAYWRIGHT_MODULE='D:/CodexDownloads/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright'
$env:DEVFLOW_BROWSER_CHANNEL='msedge'
node tests/workbench-controls.browser.mjs
```

Build/TypeScript and frozen contract freshness pass. The final combined suite
passes 112 cases in 35.517s with no skips. New cases cover all eight operation
scopes, pending replacement, independent cancel/Run isolation, immutable retained
bodies, IPC reset and renderer-model replacement, opposite approval, numeric
answers, unsent guidance retention after receipt reconciliation, late known
receipts and retained-content delivery rejection. The real HMAC/lifecycle/HTTP
binding test drops a cancellation response, resets IPC, reconstructs the model,
refuses a replacement and accepts only the exact original HTTP retry. Its process
launcher remains the existing explicit test boundary; it is not a live producer.

The complete Workbench browser consumer now routes fixture commands through an
actual persistent RunControlBroker. An actual page reload reconstructs all React
models. New guidance text remains in the textarea and produces zero additional
transport requests; the UI displays the original text/key and explicit retry
matches the first captured request exactly. Existing composition/capability/
navigation/recovery/mobile/dark checks also pass. The 375px reloaded screenshot
output/playwright/workbench-controls-reloaded-mobile.png was inspected; it has
no horizontal overflow or incoherent overlap. The scrollable task view retains
its normal composer boundary. Vite's 663.96 kB chunk advisory remains non-failing.

The first read-only probe incorrectly referenced a nonexistent compiled renderer
module; the corrected existing TypeScript model import reproduced the defect.
The initial 99-case test run had 98 pass and one fixture failure: an approval
fixture retained a non-waiting Run status, so the model correctly refused it.
Setting the fixture's actual waiting_approval status fixed the test. An initial
browser reload occurred at mobile width with its sidebar closed, so the test
could not select a session; it now reloads/selects at desktop width before checking
the narrow layout. No product timeout, capability or approval rule was relaxed.
An intermediate 111-case run and final 112-case run passed; final affected model
changes also passed a 52-case focused run before the final combined verification.

All commands, browser/server handles and temporary test resources exited. C59's
immutable installed refusal/history evidence is reused; no installation or
distribution was rebuilt and no in-progress A/B source was packaged.

Final SHA256 values:

- Control broker: 185d5c483cd31a2acb19ac5b7893cfeb7e2faba77321c7105089b98e085c30c7
- Control IPC: bedcc64b2a9cd639a9538ffd9cfb4da44fdfaa71aba6c569acdcf2e18531730b
- Renderer index-Vdssfr8G.js: c1f2ea9a169c9f1680936abd230a91eb375ac2d760985b936e2d7f23b0e43050

Production run.control remains unpublished. A51's stable original owner and
public producer, trusted generation configuration, detailed Diff/log bindings,
artifact/current-validation publication, active installed shutdown, restore/
upgrade and remaining C/G3/G4/G5 gates are still pending. B68 dcdd294 is a stable
internal consumed-interrupt proof, not public execution authorization.
