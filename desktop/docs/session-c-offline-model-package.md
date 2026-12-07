# C95 Packaged Offline Model Provisioning

Date: 2026-12-08.

Follow-up: C97's complete-directory check found 21 unlisted Python bytecode files
after these launches. The original 7,057 declared payload hashes still match;
C95's check did not reject added files. See [C97 integrity repair](session-c-package-integrity.md)
for the isolated-probe fix and stronger before/after validation. This historical
artifact is retained with the failure evidence, not treated as immutable after use.

C94 is now included in a real unsigned Windows x64 application directory built
from immutable commit `7ee26b5b9edd823b40b489e4e8c330ed4cdfd73b`. The shared
working tree's uncommitted runtime, telemetry and superseded native-dialog changes
were excluded. No production source or dependency changes were needed this round.

## Build Identity

The existing staging and packaging scripts ran in `.local/c95-source`, extracted
with `git archive` from that commit. Its `.venv` and `desktop/node_modules` are
junctions to development dependencies; never recursively delete through them.
Backend wheels were built from the extracted source, with hash-locked dependencies
installed offline. The original shared runtime and distribution were not replaced.

```text
Artifact:
  .local/c95-source/desktop/release/DevFlow-0.1.0-a9a9acee07d7-win32-x64/DevFlow.exe
Payload SHA256:
  a9a9acee07d7ab4b022f6c48a04c094bbf3b1d22b4e63c27572c22493877dfbf
Payload files: 7057
Electron: 45.6.1, unsigned
Python SHA256:
  1a967738a234a3bd90e8fa8b925e20a994326e1eb8b74913026a9449a933e6db
Backend wheel SHA256:
  ee62c2233d7b7e29c18f0fcbdf2eeeaad973ae0573afc4bd8ed263baa5064333
uv.lock SHA256:
  3be50247ebd58918d7cb92fbf51784b3ff10bce36787a50a2d408f83d8f7a5a0
```

Desktop renderer/main/preload compilation, all eight contract bundles and the
pinned model manifest passed during packaging. The application starts in its
existing metadata mode; it does not advertise generation or enable semantic
search merely because these model files are available.

## Packaged Consumer

`tests/offline-model-installed.electron.mjs` runs the actual `DevFlow.exe`, ASAR
main/preload/renderer and bundled Python with a fresh profile containing spaces
and Chinese characters. The manifest module inside ASAR must equal the compiled
test baseline. The test changes only the dedicated download session's fetch to
a local HTTP fixture that streams the existing pinned model. Exit confirmation
is answered by a test stub. Verifier, settings owner, IPC, atomic publication,
encrypted journal, backend and managed-exit implementation remain original.

The final case passed in **41.584s**, exit 0, without skips:

- Settings / Tools displays the model and 252 MB confirmation; dismissing it
  sends zero requests. Confirming downloads all six exact files through the
  packaged main and saves the real encrypted metadata. An independent hash/size
  check verifies all 252139978 installed bytes.
- While a second HTTP response is held after partial bytes, normal application
  exit joins the original download. The original backend child object emits exit
  0 before application `will-quit`; the actual application also exits 0. The
  response closes, no partial staging directory remains, and the previous model
  directory and encrypted journal bytes remain unchanged.
- Same-profile restart preserves the original selection ID/path as unverified,
  with no automatic download. Explicit revalidation uses those files. Forget
  persists across a third process launch, does not delete the model directory,
  and causes no network request.
- The runtime remains unavailable throughout. Desktop and 640px layouts have no
  horizontal overflow or page errors; actual packaged screenshots were inspected.

Commands from the isolated `desktop` directory (with the existing Playwright
module configured):

```text
node scripts/stage-backend.mjs
node scripts/package-windows.mjs
node tests/offline-model-installed.electron.mjs release/DevFlow-0.1.0-a9a9acee07d7-win32-x64 C:/Users/24586/.codex/tmp/devflow-t-index-model
node tests/packaged-application.electron.mjs release/DevFlow-0.1.0-a9a9acee07d7-win32-x64
```

The packaged consumer is copied into the isolated test directory after building;
tests are not shipped in ASAR. The existing full-package regression also passed,
exit 0: all 7057 payload hashes/sizes, ASAR input allowlist, relocation into a
Chinese/space path, packaged mode, the original private Python, hostile Python
environment exclusion, loaded renderer assets, single-instance rejection, managed
exit and same-profile restart. No payload file was changed for either test.

## Earlier Test Failures

The first run exited before launching Electron because `extractFile` was given
POSIX separators on Windows (1.643s). The archive contained the file; using
`path.join` corrected the test's lookup. A second run advanced before the async
IPC predicate had become true and read a null selection. The test now explicitly
awaits and polls actual IPC results, with a bounded deadline and the last state
in failure diagnostics. That failed run completed managed cleanup; neither
failure required changing the shipped application. The final result above uses
the corrected consumer.

No real credential, paid model request, official model download, inference,
workspace scan or index build was performed in this round. C94's separate
official-source evidence is unchanged. No independent review is claimed.
The temporary test profiles and downloaded copies are removed after original
process exit; the generated application directory remains available.

This is not a signed installer, a clean-Windows-machine test, an active Agent Run
shutdown, upgrade/restore acceptance or loop-only production activation. Those
gates and the complete C/G3/G4/G5 objective remain open.
