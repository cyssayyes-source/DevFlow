# Main-owned workspace selection (Round 52)

Date: 2026-12-07 (Asia/Shanghai).

WorkspaceDirectoryBroker now retains the native picker result in main. Its
renderer view contains selectionId, path and name; the path is display data,
not registration authority. The future registration consumer must call the
main-only take(selectionId) and construct the request from its returned path.
There is currently no registration IPC, public create binding or Run dispatch.

The broker resolves the chosen directory, samples its bigint device/inode and
retains one opaque UUID for five minutes using the monotonic clock. Consumption
removes that selection before awaiting another filesystem identity check. Wrong
IDs and renderer-shaped path objects cannot select a path; repeated/concurrent
consumption fails. Observed replacement of the original directory is refused.
This is a local identity recheck, not a retained OS handle or filesystem CAS;
A's registration still owns its actual WindowsWorkspace identity verification.

Navigation, renderer exit, window close, confirmed application exit and explicit
modal cancellation invalidate the original document generation and selection.
Late native dialog results cannot grant a new document access. Only one native
dialog may remain pending even after revocation. Successful replacement revokes
the former choice; cancelling the native picker preserves it without extending
its expiration. Modal unmount calls the fixed cancelWorkspaceDirectory method.
Both selection and cancellation IPC validate the original main window/frame/
origin; preload accepts no path argument and redacts private native errors.

The existing local workspace dialog keeps its behavior and data. Its selected
view now retains the typed opaque ID for later production registration. No local
workspace/session history was migrated or promoted to backend facts.

## Verification

```powershell
cd desktop
npm run build:desktop
node --test tests/workspace-directory.test.mjs tests/run-observation.test.mjs
npx tsc -b
$env:DEVFLOW_PLAYWRIGHT_MODULE='D:/CodexDownloads/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright'
node tests/workspace-directory.electron.mjs
node tests/run-observation.electron.mjs
```

Desktop build and contract freshness checks passed. All 29 Node tests passed in
4.205 seconds without skips: nine directory-owner cases, the new fixed preload
case and existing observation/preload regressions. The final renderer type check
also passed. The first Electron script syntax check found a missing async on its
test callback; it was corrected before launching the app. No product failure was
hidden by that correction.

Actual Electron 45.6.1/Playwright checks passed for main/preload selection, foreign
window rejection, forged renderer arguments, pending-picker cancellation,
navigation, local dialog behavior and the existing observation/control boundary.
The native picker result is injected by the test; actual directory paths and
identities are read from test-owned Windows directories. This does not claim an
automated physical click inside the OS directory picker or backend registration.
The screenshot output/playwright/workspace-directory-binding.png was inspected:
the selected long path wraps within the dialog, with no text/button overlap.
Owned Electron/backend processes exited and temporary profiles/directories were
removed. Scoped whitespace checks passed; no distribution package was rebuilt.

## Next integration

A confirmed workbench.read/workbench.create with the independent workbench-v1
WorkspacePage and existing v2 workspace/session creation and session pagination.
C reviewed the candidate schema without editing it. Public binding waits for
A's stable publication. Both creation POSTs lack idempotency keys: unknown
outcomes must not be automatically retried. Session titles cannot identify a
particular uncertain request. Reloading persistent lists can let the user select
actual records; it cannot manufacture a successful creation receipt.

The full C gates remain: actual workbench integration, Run create/control and
trusted provider binding, detailed views, installed active/paused/waiting shutdown,
restore/upgrade, fixed-build G3/G4 acceptance and gated C8/C9 capabilities.
