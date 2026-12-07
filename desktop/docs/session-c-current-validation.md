# Current validation consumer (Round 58)

Date: 2026-12-07 (Asia/Shanghai). C5 consumes the unchanged frozen v2
getCurrentValidation/CurrentValidation contract. A confirmed validation.read
as an independent capability and explicitly confirmed that each response may
have a different as_of, status and fingerprints. Current bootstrap does not
publish this capability; there is no production producer integration yet.

## Main Boundary

ApplicationBackend exposes validationTransport only with validation.read and
the existing ready/alive/not-stopping run.observe transport. The renderer
cannot supply a connection, cursor, limit, observation timestamp or fingerprint.
The existing readRunPage IPC accepts currentValidation and shares the original
two-request limit, one-per-collection limit and 15-second deadline.

Main requests GET /api/v2/runs/{id}/validation?limit=50, validates the frozen
response, rejects foreign owners, duplicate records and more than 50 records,
then rechecks getRun for the original Run/Session/Workspace, version and event
sequence. The retained original observation selection must still match. Sender,
navigation, capability and connection are rechecked before delivery. First-page
reads retire the old cursor even on failure, next pages require an original
first page, page indices must match and repeated cursors cannot advance.

The cursor stays in main. Renderer IPC receives one page of records and that
page's applicability metadata. All four frozen statuses remain distinct.
Schema requirements for passed/failed are enforced without inventing extra
relationships between the current status and historical record results.
No public schema, backend producer, general IPC or generation grant changed.

## Display Semantics

The tab appears only after the actual validation.read declaration. Historical
run.validation_status is explicitly labeled and remains unchanged. Current
status, as_of, scope/environment hashes, reasons and evidence records belong
to exactly one response. Next/first/refresh replaces the entire page; records
from different observation times are never aggregated into a single conclusion.
The Run recheck does not claim filesystem and SQLite atomicity.

Loading hides the prior applicability. Failed reads clear it and retire the
renderer model's initialized state; retries begin with the main-owned first
page. Stale observation, changed selection, navigation and capability withdrawal
also remove it. Unavailable/error/empty/not_run are distinct. Reason strings
remain escaped text. ValidationRecord.result_ref is not shown as a content link
and never authorizes a projection read. Registered artifact metadata remains
the separate path for actual producer-published display evidence.

## Verification

```powershell
cd desktop
npm run build:desktop
node --test tests/current-validation.test.mjs tests/artifact-pages.test.mjs tests/run-pages.test.mjs tests/run-observation.test.mjs
$env:DEVFLOW_PLAYWRIGHT_MODULE='D:/CodexDownloads/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright'
$env:DEVFLOW_BROWSER_CHANNEL='msedge'
node tests/current-validation.browser.mjs
node tests/run-facts.browser.mjs
node tests/run-artifacts.browser.mjs
node tests/workbench-installed.mjs de06033
```

All 49 selected Node tests passed in 3.273s with no skips. Nine new cases cover
independent capability, fixed inputs, cursor ownership, per-page applicability
changes, all statuses, malformed/foreign/oversized responses, retired owners,
revocation, cancellation/concurrency, failed refresh and renderer failure/late
delivery. The HTTP case uses the real authenticated frozen transport and getRun
recheck. Existing artifact/page/observation/preload cases pass.

Build, TypeScript and contract freshness checks passed. Vite retains its
non-failing 506.11 kB chunk-size advisory. The production-build browser consumer
passed historical/current separation, replacement of timestamps/fingerprints/
records, escaped markup, no result_ref reads, first/next/refresh, failed/empty/
loading/stale/revoked states and translated narrow layouts. Desktop, 375px light
and 375px dark screenshots in output/playwright/current-validation-*.png were
inspected without text overlap or horizontal document overflow. Existing Run
facts and artifact browser consumers also passed.

The first browser attempt used the incorrect expected English empty-state text
"No validation records yet". The existing translation is "No validation records";
the assertion was corrected and the complete rerun passed. Product behavior and
timeouts were unchanged. Before execution, source review also corrected a test
variable typo (window.evaluate to page.evaluate) in the installed assertion.

Immutable backend de0603307940bb34cfc7a6630d4f6df369630641 was staged in a
private temporary installation with the current desktop build. ApplicationBackend
passed its nine recorded checks and Electron workbench passed its thirteen,
including explicit validation transport/IPC refusal under the real handshake.
Creation, paging, foreign-window rejection, original shutdown/restart and local
draft/history behavior remain valid. This proves installed capability refusal,
not production current-validation publication. All test resources and commands
exited; the shared distribution and in-progress A51 sources were not packaged.

Installed wheel SHA256:
01abc71711f9888293d9ebfb63a16d8def0b19f4fc8aa7a8dd86aa0b50f07f50.
Python SHA256:
1a967738a234a3bd90e8fa8b925e20a994326e1eb8b74913026a9449a933e6db.
Lock SHA256:
3baa02f8b7f200dec8b2a8ddbde4e2aef9cbacdd2c1dcf6787a81aeb37414977.
Desktop main SHA256:
269d985fc85dbfe70ff787c487803cceb50c891741f34363f66f4f70424b8118.
Page IPC SHA256:
9e44232350ebb7de7cc4976b18a122540d336d202b12e8d0249b197829fd706a.
Renderer index-jwqGPBL1.js SHA256:
74651f698b47b071f3120b7b687d4c4021c44ec0ae46769ee514fb8c15ac6344.

## Remaining Scope

A must publish the actual producer, deterministic cursor semantics and handshake
before positive installed integration. Artifact publication is also pending.
Detailed Diff, trusted generation configuration, public Run creation/control,
installed active shutdown, restore/upgrade and remaining C/G3/G4/G5 work remain
open. A51's retained owner pump is not yet stable; B66 2918cb3 remains an internal
continuation proof. This round does not claim those gates are complete.
