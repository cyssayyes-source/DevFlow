# C88: retained Send records in the conversation

## Behavior

The persistent workbench now shows a collapsible Send history for the exact
selected Workspace and Session. It consumes C86's main-held attempt history;
there is no second renderer journal. Up to 256 records are retained with five
rows per page and bounded scrolling. Missing preparation replies remain visible
as unverified records with no invented resolve target or replacement Send.

Explicit resolution uses only the original handle. The controller checks the
original request/Workspace/Session/intent, any known confirmation and the full
immutable creation receipt. Same-instance observations cannot regress or change
at the same sequence. Missing rows, failed reads and capability withdrawal keep
the previous facts. Late replies after unmount or capability loss cannot publish.
StrictMode remount coalesces an explicit reload after the original read settles.

Opening a created task selects its exact ID through the existing run.observe
bridge. The historical queued creation receipt is never assigned as the current
Run snapshot or Session.current_run. Returning to the current task and selecting
another session clear the historical selection. The UI offers no prepare, Send,
confirm, revoke, credential-read or automatic retry action.

History reads require the actual healthy profiles/generation capabilities.
Independent run.observe still controls task observation. Restored historical
records do not grant execution or recovery authority.

## Verification

An independent Git index and isolated source at `.local/c88-staged-source` contain
only C88 changes plus committed dependencies. Shared frontend refresh and B/A/L
work were preserved. Only C88 hunks in PersistentWorkbench and en.json are staged.

- Main TypeScript build, all seven contract bundle checks and renderer types pass.
- 57 model/main-IPC/workbench tests pass in 3.626s, no skips. Six history tests
  include invalid dates, duplicate/overflow/foreign records, changed original
  receipt, capability loss, late replies and explicit reload coalescing.
- The new actual Edge workbench test passes in 9.549s from isolated source. It
  resolves the original handle once, keeps a null-status attempt, checks paging
  and session isolation, reloads without another mutation and opens the original
  queued/version1 receipt through a failed/version77 authoritative observation.
  Capability withdrawal disables query controls while retaining displayed facts.
- Existing workbench-controls browser regression passes, including retained
  unknown commands, page reload, independent recovery gate and emergency cancel.
- Desktop1365x1000 and mobile375x812/light/dark geometry checks pass. Screenshots
  under the isolated `output/playwright/generation-history-*.png` were inspected;
  no horizontal overflow or overlapping row actions was observed.
- The shared working-tree frontend refresh also passed the new browser test
  before isolation; its presentation changes are not included in this commit.

Initial renderer type checking found three diagnostics because created_at is
unknown in the generic Run projection. Local string/date validation fixed them.
The first isolated browser command omitted DEVFLOW_CONTRACT_PYTHON and failed
before launch with ENOENT; the corrected command passed. The existing Vite
greater-than-500-kB bundle advisory remains. No runtime test assertion failed.

```text
npm run build:electron
node node_modules/typescript/bin/tsc -p tsconfig.app.json --noEmit
node --test tests/generation-history.test.mjs tests/generation-ipc.test.mjs tests/workbench-model.test.mjs
node tests/generation-history.browser.mjs
node tests/workbench-controls.browser.mjs
```

`generation-history.browser.mjs --serve` provides an offline interactive fixture.
It uses fake records and cannot invoke a Provider or read a real credential.
The C88 isolated preview is running at
http://127.0.0.1:49999/tests/ui/generation-history.html (hidden process36616).

## Remaining Work

C87 is39f9604; C86 is399d923. The real loop-only creation/observation wire remains
unpublished. A71's model-attempt envelope and B's explicit adapter are internal
dependencies, not compliant production creation. New Send stays disabled; no
hidden seven-budget defaults, package rebuild or installed acceptance is claimed.
Selected-model/loop-only delivery, actual runtime Provider coverage and installed
lifecycle remain open. C/G3/G4/G5 stays active.
