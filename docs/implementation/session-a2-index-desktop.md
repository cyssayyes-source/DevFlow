# Local index desktop management handoff

Candidate: `codex/a2-product-integration`, shared integration worktree. No files
were staged or committed by the index child. Root owns bootstrap/server,
Gateway/Owner/catalog and final branch integration.

## Product path

The original desktop `OfflineModelSettings` is now constructed in main with a
getter for `ApplicationBackend.localIndexClient()`. That getter returns a cached
client from the original lifecycle only while ready, before shutdown/root exit,
and with the independent `local-index.v1` capability. Retirement aborts requests
and erases the original Bearer. No credentials reach the renderer.

`LocalIndexClient` uses exactly `/local-index/v1/status`, `/select-model` and
`/set-enabled`, POST with original Bearer and instance, manual redirect refusal,
bounded strict JSON, original status revisions and no automatic resend. The
management schema and Python numeric/progress/readiness semantics are mirrored
by `localIndexCodec.ts`; generated schema hashes both original source files.

Native directory/weight-file selection and reverify still use the original
verifier and encrypted metadata journal. Only their verified original directory
is sent to select-model with a fresh original settings revision. Selection does
not enable semantic search. The new renderer bridge accepts only one boolean
for `offline-model:set-enabled`; it cannot provide a path/URL or confirmation.

The original TS downloader is unchanged and is still the only desktop download
implementation. Main now calls Electron's native confirmation before its first
I/O. Native cancellation/navigation/exit retain the original modal completion.
Backend synchronization happens after `install()` has fully accepted the files,
outside the downloader's acceptance/rollback callback. A lost backend response
cannot delete an already installed model or falsely discard verified metadata.
This client never invokes the Python download route.

Forget first obtains backend disable evidence, then clears only the encrypted
desktop location. If the backend is unavailable or disable is unresolved, the
saved location is retained. No model file is deleted. The backend's selected
path may remain persisted but disabled, as the current management contract has
no clear-selection operation.

Status polling is coalesced/throttled. Connection loss, lifecycle replacement
or root exit clears cached readiness, including during a retained download.
The UI reports actual service connection, enabled intent and runtime model
readiness. It deliberately makes no claim that a workspace index was built.
All operations abort/drain on the original settings/lifecycle close paths.

## Owned desktop files

- New: `desktop/src/main/backend/localIndexClient.ts`, `localIndexCodec.ts`,
  `localIndexContracts.generated.ts`, `desktop/scripts/generate-local-index-contracts.mjs`.
- Changed: original offlineModelSettings/Ipc, shared offlineModel bridge,
  preload bridge, OfflineModelSettings component/CSS and its English strings.
- Shared-file edits are only lifecycle client retention/retirement, the
  application backend getter/import, and the existing main offlineModels
  constructor. Other dirty edits in these files belong to root.
- New tests: `local-index-client.test.mjs`, `offline-model-backend.test.mjs`,
  `offline-model-native-guard.electron.mjs`.
- Existing browser fixture and impacted optional Electron download/settings/
  installed scripts were adapted from renderer confirmation to native main
  confirmation and backend-confirmed forget. Their full model/package runs
  were not rerun; no252 MB model was downloaded or copied for this increment.

## Verification

- Electron TypeScript and renderer TypeScript builds passed.
- Generated management schema/semantics `--check` passed.
- 34 focused client/settings/downloader tests passed, no skips, final1130.389ms.
  Includes actual loopback HTTP authentication/instance/CAS; malformed lexical
  integers/duplicate JSON/UTF8; changed instance/stale revisions; bounded reads;
  no retries; original body drain; verified selection and install preservation;
  fail-closed forget; immediate root-exit invalidation; native confirmation
  denial/navigation/close; exact renderer boolean admission.
- Existing browser fixture passed at1280/640/390 widths with no overflow or
  page errors. Screenshots are in ignored `output/playwright/offline-model-*.png`
  and were inspected. Toggle follows the existing settings-toggle style.
- Production renderer Vite build passed. It emits the existing >500kB chunk
  advisory; no unrelated split/refactor was performed.
- Actual Electron production main/preload/IPC guard passed final3282.9905ms,
  zero model network calls. It intercepts the real native dialog API for exact
  denial/pending outcomes, checks original modal retention/cancel and fixed
  confirmation. It does not claim a human clicked an actual OS modal.
- `git diff --check` passed. No paid requests, remote queries, real download or
  automatic branch/commit/push occurred.

## Root integration points

Include `node scripts/generate-local-index-contracts.mjs` and its `--check` in
the normal desktop package generation/check pipeline. Root owns package scripts
and shared generated bundles; the child left `package.json` untouched.

Parent product verification still needs the assembled normal backend/desktop
startup with the original real local-index management capability plus the
named-tool Gateway/index build/query path. This handoff proves desktop
management and its transport boundaries, not that final product-wide Run
acceptance or workspace indexing has already passed.
