# Local history initialization (Round 56)

Date: 2026-12-07 (Asia/Shanghai). Round 55's installed startup-refusal
screenshot showed invented example chats and a splash artifact on a new profile.
The production fallback now contains no workspaces, conversations or active ID.
Default settings remain available and can persist without a workspace. The
parser accepts that empty state while still requiring every conversation and
workspace-scoped memory entry to refer to a present workspace.

The local view explicitly identifies itself as local history. With no workspace,
the account has no path, the composer is absent, and New chat opens the existing
native directory dialog. A selected directory and first conversation are still
saved together. The splash resource is shown only when the selected stored
history actually contains its preview marker. Existing valid legacy records,
drafts, messages and preview markers are preserved; no migration occurs.

Malformed or unreadable original local storage starts with the empty in-memory
state and blocks writes to that original key for the mounted session. Debounced,
pagehide and unmount persistence all use that same guard. The warning appears
in local history, persistent workbench and settings. Settings saved in memory
explicitly report that they last only for the current session. No reset or
destructive repair action was added. Persistent backend records and separately
stored server-session drafts retain their existing ownership.

## Verification

```powershell
cd desktop
npm run build:desktop
$env:DEVFLOW_PLAYWRIGHT_MODULE='D:/CodexDownloads/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright'
$env:DEVFLOW_BROWSER_CHANNEL='msedge'
node tests/local-workbench.browser.mjs
node tests/workbench.browser.mjs
node tests/workbench-installed.mjs de06033 --checkpoint-preflight
node tests/workbench-installed.mjs de06033
```

Build, TypeScript and all contract freshness checks passed. Vite retained its
chunk-size advisory; it did not fail the build. The new production-build browser
consumer verifies fresh empty state, settings-only reload, optional-workspace
account, explicit first directory/draft, unchanged stored legacy history,
absence of invented artifacts, exact corrupt-storage preservation, zero write
attempts after an unreadable key and a pagehide flush, and visible warnings in
both workbench modes and settings. Desktop and 375px screenshots were inspected
without overlap. The existing persistent-workbench browser consumer also passed.

All three updated development-browser scripts passed: workbench.playwright.js,
settings.playwright.js and workspace-directory.playwright.js. They use actual
renderer components with explicitly installed historical fixtures where needed;
the directory boundary alone is mocked. Workbench coverage spans 2560, 1440,
768, 390 and 320px; settings covers both languages and 390/320px menus/dialogs.
All report zero page errors. The ephemeral Vite runner uses noDiscovery=true,
explicit React/i18next/lucide/highlight core dependency entries and watch=null.

The immutable A50 backend de0603307940bb34cfc7a6630d4f6df369630641 passed
the full installed checkpoint consumer again: all nine recorded checks across
five desktop launches, now also asserting no sample chats, replies, artifacts
or newly written local-history key in each refusal. The actual failure screenshot
was inspected. The separate installed ApplicationBackend consumer passed all
nine checks, and the Electron workbench consumer passed its 13 recorded checks,
including explicitly creating the first local workspace/draft, actual main IPC,
backend registration, sessions, paging, refused foreign/forged requests, restart
identity, cursor expiry and retained drafts/history. No model request occurred.

Initial test failures remain recorded: the new draft wait dereferenced an empty
conversation array before debounce completed and was made null-safe; the ad hoc
Windows ESM runner first needed pathToFileURL, then its default Vite discovery
timed out on navigation. Explicit dependency discovery resolved the latter.
The legacy offline-send assertion initially expected old Local service wording.
Removing its newline assumption alone did not fix it; matching the existing
Task service wording and checking the settings action separately did. No product
behavior or timeout was changed to satisfy these failures.

## Tested Build Identity

The two isolated wheels have separate build digests; no reproducible-wheel claim
is made. Neither archive includes A/B uncommitted implementation work.

| Component | SHA256 |
| --- | --- |
| Checkpoint consumer wheel | 5d3e01c290d2b11e7dbd257398d0ce4b2977098608321aa58d7b35c720937c57 |
| Workbench/ApplicationBackend wheel | 40122517087df10edcfe2096fbf3aee54e6b55deea51b1906daad9ae282bd707 |
| Python | 1a967738a234a3bd90e8fa8b925e20a994326e1eb8b74913026a9449a933e6db |
| Backend lock | 3baa02f8b7f200dec8b2a8ddbde4e2aef9cbacdd2c1dcf6787a81aeb37414977 |
| Desktop main | 3071be608a7cdf25c10bd5f3ed5bbe7625da6b187accb42b3e746d94059e2b6d |
| Renderer index-MuuiRuRm.js | dcac47cfcbcc333b103fa245fd43e8b31b074f3f0d8b9035dde787be846b695d |
| Renderer index-8B7VnFD2.css | e12ab16bcf1c3ca6df98b916d2b732120ef42ac87368e13fea2833db9ce291ca |

All test-owned processes, profiles, runtime archives, junctions and temporary
servers exited or were removed. The shared runtime/distribution was not replaced.
A51's retained RunDriver is still in progress; B64 82f9b78 and B65 3a848e3
are stable test/evidence updates. No Run creation/control, provider generation
grant, active graph recovery, restore/upgrade or G3/G4 completion is claimed.
