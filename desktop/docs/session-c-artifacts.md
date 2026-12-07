# Artifact list consumer (Round 57)

Date: 2026-12-07 (Asia/Shanghai). This implements the C4/C5 consumer of the
existing frozen v2 listArtifacts/ArtifactPage and desktop-v1 projection.read.
A confirmed the independent capability name artifacts.read. CurrentValidation
will use the separate validation.read capability in a later increment. Neither
capability is published by the current backend bootstrap.

## Binding And Ownership

ApplicationBackend exposes its existing authenticated transport for this operation
only when the actual handshake declared artifacts.read and the original backend
is ready, observed, alive and not stopping. run.observe alone is insufficient.
The persistent workbench shows the tab only with that declared capability. No
schema, backend producer, raw-file method or general-purpose IPC was added.

The existing readRunPage IPC now accepts the artifacts collection. Main owns its
cursor and requires an explicit first-page read before advancing. Each fixed
listArtifacts request asks for at most 50 items and rechecks getRun against the
original Run/Session/Workspace, version and event sequence before delivery. The
current observation selection instance is retained as well, preventing a late
response from an old observer entering a reopened identical Run. This additional
ownership check also covers the existing collection pages.

Every response passes the frozen codec. The consumer rejects restricted_raw,
foreign Run ownership, duplicate IDs, more than 50 entries, same source/display
identity, malformed hash/size/rule metadata and schema extensions. First-page
refresh retires its prior main cursor even on failure. Next-page requests retain
the existing page-number check; repeated cursors cannot advance. Navigation,
capability withdrawal, changed observations and invalid senders suppress late
deliveries. Artifact requests share the existing two-read maximum, one-per-
collection limit and 15-second deadline. The Run recheck does not claim that the
artifact collection and filesystem form one atomic snapshot.

## Display

The tab holds one list page with first/next/refresh actions. Each entry shows its
display name or kind, size and expandable source ID, content hash, rule version
and timestamp. Content is loaded only after explicit selection, with one preview
open at a time. The existing bounded Unicode viewer now also checks the list's
projection rule version on the first page, in addition to Run, artifact, hash and
size. All content remains escaped text. Source IDs are metadata, never raw-read
links. Changing pages, tabs, Run revision, stale state or capability retires the
preview. Error/retry and empty states remain distinct.

This can display producer-published log or evidence projections, but does not
infer a display reference from ToolSummary.result_ref or ValidationRecord.result_ref.
It does not turn generic text into a verified Diff or machine validation result.
Detailed Diff and current workspace applicability remain separate work.

## Verification

```powershell
cd desktop
npm run build:desktop
node --test tests/artifact-pages.test.mjs tests/run-pages.test.mjs tests/projection-content.test.mjs tests/run-observation.test.mjs
$env:DEVFLOW_PLAYWRIGHT_MODULE='D:/CodexDownloads/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright'
$env:DEVFLOW_BROWSER_CHANNEL='msedge'
node tests/run-artifacts.browser.mjs
node tests/run-facts.browser.mjs
node tests/workbench-installed.mjs de06033
```

The final 51 Node tests passed in 4.325s with no skips. They include authenticated
real loopback HTTP for the frozen list route and getRun recheck, capability and
sender checks, private cursor ownership, malformed/foreign/raw metadata refusal,
oversized pages, revocation, navigation, failed refresh and original collection/
preload regressions. Build, TypeScript and all contract freshness checks passed;
Vite retains its non-failing chunk-size advisory.

The new production-build browser consumer passed explicit capability gating,
first/next/reset pages, lazy single preview, astral-character paging, escaped
markup, metadata display, initial rule mismatch, retry, delayed content/list
responses and stale/revoked selection. Desktop and 375px screenshots were
inspected without text overlap. Existing Run facts browser coverage also passed
budgets, message/input pages, formal-result identity, source provenance, separate
tool/change/validation facts, keyboard tabs, translated/dark and narrow layouts.

An immutable de0603307940bb34cfc7a6630d4f6df369630641 backend installation
passed the ApplicationBackend nine checks and Electron workbench thirteen checks,
now explicitly verifying that the real run.observe handshake leaves artifact
transport and renderer IPC unavailable. Creation, paging, shutdown/restart,
foreign-window rejection and drafts/history remain correct. This is actual
installed capability refusal, not positive end-to-end artifact publication. The
positive producer is still a contract-validated fixture; A's producer is pending.

The first HTTP test passed its request/assertion work but its finally block called
nonexistent transport.close(). It was corrected to disconnect(); the confirmed
test-owned child was stopped to release the stranded HTTP listener. The complete
rerun passed. The first existing Run facts browser attempt timed out during Vite
automatic dependency discovery. Its runner now uses explicit existing dependency
entries and disables watching; the retry passed at the unchanged 20-second
navigation timeout. Neither correction altered product behavior.

Installed wheel SHA256:
330bbf27682cdfb2a98ea5d835efbc85936c87aeaa58192cc03c04cbb422fe27.
Python SHA256:
1a967738a234a3bd90e8fa8b925e20a994326e1eb8b74913026a9449a933e6db.
Lock SHA256:
3baa02f8b7f200dec8b2a8ddbde4e2aef9cbacdd2c1dcf6787a81aeb37414977.
Desktop main SHA256:
d18870857eec1a1a9a4c601698d71a53d59e38b558e999cdc77d3a1fd282a29e.
Renderer index-DXKNVN75.js SHA256:
4372dd1b5a4eabb36328bc5477a472ce7518b2614390ed58357e4995a71cd157.
The final page IPC adds the 50-item response guard after the installed refusal
run; it passed the final Node suite and build. Its SHA256 is
55a86937efc1d5ae47dd7420b34499e33e4fa34c476e8c0e2713f267dcbf0cb2.

All test processes, profiles, servers and isolated runtime directories exited or
were removed. Shared distribution/runtime remain unchanged. A51 retained-driver
work is still in progress, and B66 2918cb3 adds an internal continuation proof.
No Run creation/control, generation grant, paid call, actual artifact publication,
active installed shutdown, restore/upgrade or G3/G4 completion is claimed.
