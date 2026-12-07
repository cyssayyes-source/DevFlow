# C93 Local Model Settings

Date: 2026-12-08 (Asia/Shanghai).

C92's original local-file verifier is now available from Settings / Tools.
The user can select a directory or ONNX weight file, see byte/file progress,
cancel verification, reverify the saved location or forget its metadata.
The existing six-file manifest, hashes and native-use boundary are unchanged.

## Ownership And Persistence

`OfflineModelSettings` composes C92's `OfflineModelSelection` with the existing
bounded encrypted atomic journal. A single saved record contains only an opaque
ID, directory, manifest SHA256 and prior verification time. Electron safeStorage
protects this metadata. Startup loads metadata only and marks it unverified;
there is no automatic model read, workspace scan, inference or network request.
Explicit reverify reads the original main-held directory, never a renderer path.

`OfflineModelIpc` exposes five fixed channels. The original main window/frame,
renderer document, argument shape and original operation ID are checked. At most
eight requests can be pending; selection/verification/saving serialize. Navigation
invalidates pending results. Cancellation and close join the original task.
Saving is the explicit commit boundary: once started, atomic persistence completes
before resources are released. A failed replacement preserves the saved selection.
Rechecking immediately clears the earlier verified indication; a failed check
marks it failed. Corrupt metadata requires explicit Forget before replacement.
Forget only updates the metadata file and never deletes the chosen model.

The settings panel separately displays file verification, disabled semantic
search and disconnected workspace index. No setting claims that a file observation
is a use-time lease. Backend `locked_model` and A's configuration/index/Gateway
assembly are still required. No backend route/capability or shared manifest changed.

## Native Picker Limitation

The first Windows implementation used a private hidden dialog owner and attempted
to destroy it on cancellation. Two real Electron 45.6.1 tests reached that step
and hit their 30-second watchdog: `showOpenDialog` never settled after destruction.
This is recorded as C-BUG-005 in `docs/implementation/bug-list-b-c.md`.

Final composition uses the visible original workbench parent. Invalidation marks
the result unusable but retains the native modal and awaits its actual OS Cancel.
It does not destroy the parent, accept a late path, release verification early,
or claim programmatic dismissal. The user closes the picker with its standard
Cancel button before exit can complete. A test-only Win32 helper targets the exact
test PID, original parent HWND and native dialog class to exercise OS Cancel;
none of that automation is included in production. Autonomous OS dismissal remains
an open platform improvement, with no active writer in another chat.

## Verification

The independent index/source at `.local/c93-staged-source` excludes shared A/B/L
work and the superseded generation-dialog edits. Final tested source tree:
`1274a5d822d6f44a44ec885a396a5c2b326369dc`. Its node_modules is a junction;
do not recursively delete through it.

```text
npm run build:desktop
  Renderer/main/preload compilation, eight contract bundles and model manifest pass.
node --test tests/offline-model.test.mjs tests/offline-model-settings.test.mjs
  Initial 22 passed in 0.471s; final 24 passed in 0.648s, no skips.
node tests/offline-model-settings.browser.mjs
  5.534s; choose/progress/cancel/reverify/forget and 1280/640/390 layouts pass.
node tests/provider-settings.browser.mjs
  Existing settings and provider CRUD/probe/vault-reference flows pass;
  390/320 layouts and zh-CN/en pass, zero page errors.
node tests/offline-model-settings.electron.mjs <existing pinned model directory>
  Final two-process test 7.557s, exit zero.
```

The real Electron consumer loads production main/preload, validates the existing
252139978-byte model, writes Windows-encrypted metadata, refuses another window,
opens the actual native picker and retains it until OS Cancel. A second process
restores the original ID/directory as unverified, explicitly rechecks and forgets.
The successful path selection is a deterministic dialog return; the actual native
window check covers cancellation, not a user navigating through a positive picker.
No installed package was rebuilt. No model file was modified, no real credential
or paid endpoint was used, and no inference/index build occurred.

Two earlier Playwright Electron launches timed out at 30s before application code;
direct Electron startup displayed the window. The final permanent consumer uses
direct Electron processes and actual webContents/preload IPC, without that debugger
launcher. Those failures and the two native-owner failures are not counted as
success. Existing safeStorage deprecation warnings remain. The test-only foreign
window also emits expected BACKEND_STATUS_UNAVAILABLE rejections. No claim of
installed active backend shutdown is made from this metadata test.

Screenshots at 1280 and 390 were inspected: long directories wrap, controls fit and
status does not overlap. The fake interactive preview is
`http://127.0.0.1:52154/tests/ui/offline-model-settings.html`; it cannot access files.
All test commands ended. No independent agent review was obtained: the previously
spawned settings agent received empty payloads and made no changes. No other chat
was messaged. Explicit model download/atomic installation, backend index activation,
published loop-only creation/observation and full C/G3/G4/G5 remain unfinished.
