# C92 Main-Owned Local Model Selection

Date: 2026-12-08 (Asia/Shanghai).

This implements the local-selection prerequisite in
`docs/implementation/tool-local-index-handoff.md`. The main process can validate
the user's original directory or `model_optimized.onnx` selection without loading
an inference library, downloading, probing a provider or scanning a workspace.
The generated metadata pins T's actual six-file `local-embedding-v1.json`, model
revision, sizes and hashes. Build checks now verify eight contract bundles plus
this model manifest; the backend source/manifest remains unchanged.

## Main Interfaces

- `verifyOfflineModel(selectedPath, {signal, progress})` accepts an absolute
  path already held by a trusted caller. It checks local directory ancestors,
  refuses links and hard-linked files, then reads only the six fixed companions.
  Each size/SHA256 is verified with bounded buffers, original opened/named file
  identities and before/after timestamps. Final identities are checked again.
- `OfflineModelSelection.select(showDialog, isCurrent)` retains the original
  selection operation and never accepts a renderer path. It checks the original
  document before and after validation. Failed/cancelled replacement retains
  the earlier selection. The result is a main-only snapshot with an opaque ID.
- `state` reports the original operation ID, exact progress, previous selection
  and fixed error code. Construction/state/cancelled-dialog access reads no model.
- `cancel(operationId)` aborts only that operation and joins the original
  verifier. A 30-second verification timeout also aborts and waits for real
  completion. A replacement remains busy until then. `close()` similarly joins
  the original dialog/verification; native composition must close its owner
  window to dismiss an outstanding native picker.

This verification is a file observation, not a retained execution lease. Node
does not supply the backend's deny-write native file handles. Every actual use
must still go through T's original `locked_model` and profile/library checks.
A verified path does not grant indexing, tool availability, a source scan or
hosted fallback. The current owner is in-memory; persistence, bounded main IPC,
the settings panel, confirmed download/cancellation/atomic installation and
runtime settings/index-job composition are subsequent deliveries. No new
production startup or UI capability is enabled by C92.

## Verification

An independent index and source at `.local/c92-staged-source` excluded unrelated
shared edits and superseded native-dialog changes. The final source tree is
`adc56d723cfc8fe471a628817da4c063422f46a4`. Its node_modules is a junction; never
recursively delete through it. No independent agent review was used.

```text
npm run build:electron
  Main/preload TypeScript, eight contract bundles and model manifest passed.
node --test tests/offline-model.test.mjs
  Initial 11 tests, 0.382s, passed.
  Final 13 tests after two added race cases, 0.382s, passed; no skips.
node tests/offline-model-local.mjs C:/Users/24586/.codex/tmp/devflow-t-index-model
  252139978 bytes / six files verified, 2.048s.
  Directory and weight-file inputs accepted by the real main verifier.
  Same original directory accepted by backend locked_model.
```

The main tests cover no-read defaults, original selection ownership, busy
serialization, stale dialog/verification replies, cancellation/deadline joining,
late close, original selection preservation, missing/wrong/changed files,
directory junctions, hardlinks and error-data non-disclosure. Only test-owned
temporary files were changed. The real consumer used T's existing developer
model and the original backend native-lock validator. It did not display an
Electron native picker, download, execute ONNX or construct a semantic index.
The JSON report wording was corrected to avoid suggesting native-window
acceptance; verification logic was unchanged after that successful real run.

There were no failed test commands in C92. A pre-test source review removed an
early return that would have returned the pre-finally selection state after a
cancelled dialog; the permanent cancelled-dialog case proves the final idle
state. The new file-mutation case proves a same-size change after hashing is
refused before another companion is read. No model source files or other chats'
paths were modified, and all command sessions ended.

The initial scope review also confirmed that GitTools still requires the
unpublished production ExactGitDiffScope; its fixture is not promoted here.
Loop-only public creation/observation, installed active lifecycle, C/G3/G4/G5
and the rest of offline-model provisioning remain open.
