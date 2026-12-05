# Complete approval display consumer (Round 26)

C consumes A's committed approval-display-v1 domain from `19c3482`, included in
release 2.2.0. The generated bundle hashes both the formal schema and Python
semantic codec; desktop contract checks reject stale output. Frozen HTTP/event/
HITL and desktop-v1/v2 definitions are unchanged. The shared JSON decoder keeps
its normal limits and accepts larger trusted limits only for this bounded
8 MiB/65,536-node display document.

`ApprovalReviewIpc` is bound after real readiness and negotiated run.observe.
The owned backend already requires projection.read. Its sole fixed method accepts
the selected Run/approval/revision/version/binding identity, with no path, route,
artifact substitution or renderer-provided verified flag. Main derives the
artifact reference from the current fresh approval. A single 60-second operation
reads 16,384-code-point K6 pages, checks immutable page metadata and final byte
length/SHA-256, then validates the complete tree, original arguments hash and
redaction-policy version. Size, missing pages, duplicate keys, orphan paths,
hidden children, array gaps, unsafe numbers and changed approvals fail closed.

Main records only the exact current approval fingerprint as a verified display
fact. Navigation/process loss aborts reads and clears this fact. The control
broker checks that fact again immediately before a new reference approve command;
deny remains independent of display loading. Retrying an already dispatched
unknown command retains its original idempotency key/body to resolve the original
intent, including after verification is revoked.

The React consumer displays a deterministic preorder tree with escaped pointer
paths, explicit object/array counts (including empty containers), numeric array
order, every leaf and whole-value redaction markers. It loads the complete
verified document and retains it within the domain limit, while rendering 100
items at a time. Long values scroll without truncation. All values are React text
nodes. Remount or approval changes revoke its local button gate. This renderer
state cannot grant main-process authority.

Verification:

```powershell
npm run build:desktop
node --test tests/approval-review-ipc.test.mjs tests/approval-display-codec.test.mjs tests/approval-display-rows.test.mjs tests/run-control.test.mjs tests/run-control-ipc.test.mjs tests/human-interaction.test.mjs tests/projection-content.test.mjs tests/backend-codec.test.mjs
node tests/human-interaction.browser.mjs
node tests/run-observation.electron.mjs
```

Build and 96 focused tests pass without skips. The cross-domain test uses the
actual A ApprovalDisplayService, real temporary SQLite/artifact registration and
ProjectionContentService pages. C verifies a complete 40,000-code-point Unicode
patch, empty array and credential marker against original source/policy bindings.
Semantic parity includes bare-newline pointer rejection, valid newline object
keys, float underflow/precision-loss rejection and equivalent decimal spellings.

Actual Edge validates failure/reload, ordered paging, unavailable controls,
remount revocation, escaped HTML, Chinese/English and desktop/mobile/dark layouts.
Screenshots under ignored `output/playwright/approval-review-*` were inspected.
The first browser run timed out while Vite rebuilt its dependency cache; the
completed rerun passed. Real installed Electron validates the new preload method,
foreign-window rejection, missing selected approval and renderer reload; tokens,
paths and arbitrary backend operations remain unavailable to the renderer.

This does not publish run.control or connect fabricated Run data to Workbench.
Main still leaves the control IPC owner unbound, so actual command calls return
BACKEND_UNAVAILABLE. Product discovery/creation/control, full production approval
policy assembly, detailed Diff, active execution shutdown and installer/upgrade
gates remain open. The installed backend and older distribution were not rebuilt
or replaced by this consumer round.
