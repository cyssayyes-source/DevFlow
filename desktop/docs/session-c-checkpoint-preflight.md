# Installed checkpoint preflight (Round 55)

Date: 2026-12-07 (Asia/Shanghai). The real Electron/main/preload consumer uses
an immutable archive of A50 de0603307940bb34cfc7a6630d4f6df369630641, including
B61's exact checkpoint layout. Current desktop build source is C54 b0a3d74.
No backend, desktop production, contract or shared distribution file changes.

## Actual Failure Cases

The installed interpreter creates three isolated foreign checkpoint stores:
a closed WAL database with no sidecars, a committed WAL surviving its writer's
abrupt exit, and a genuine hot rollback journal produced by spilling a large
uncommitted update. The hot journal's original SQLite magic is checked before
launch. Each store enters the ordinary Electron application startup path.

All three attempts refuse before readiness. The main-owned status reports
INCOMPLETE_HANDSHAKE with original child exit code 1, null health/shutdown and
no capabilities. Root-process exit is explicitly unverified runtime safety,
not evidence that an old Run was recovered or drained. Workspace/session IPC
remains unavailable and the persistent workbench never mounts.

Main/WAL/SHM/journal byte buffers, file identity and last-write time are compared
before launch, while Electron still shows failure, and after normal application
close. They remain identical, including the absence of sidecars for closed WAL.
No business database, artifacts directory or private inspection copy is left.
A separate installed interpreter reacquires both the data-directory lease and
checkpoint lease while the failed desktop remains open. This checks actual
resource release after the original child exits, without process-name polling.

## Compatible WAL

A fourth fixture obtains the exact schema from the installed saver, commits it
into WAL and exits without cleanup. An immutable read verifies that the main
database alone has no tables. Actual desktop startup succeeds with healthy
readiness; normal shutdown and another launch succeed. After both closes, the
original table definitions and empty row counts remain correct, and both leases
can be acquired again. Normal supported saver open can checkpoint WAL; this
case claims logical preservation, not unchanged source bytes after startup.

This is an empty compatible store, not active graph recovery, journal repair,
upgrade, restore or fixed-distribution G3/G4 acceptance. No model/tool dispatch
or external request occurs. The unchanged application startup deadline is 20s.

## Verification

```powershell
cd desktop
npm run contracts:check
$env:DEVFLOW_PLAYWRIGHT_MODULE='D:/CodexDownloads/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright'
node tests/workbench-installed.mjs de06033 --checkpoint-preflight
```

All nine recorded assertions across five actual desktop launches passed.
The first attempt used an async waitForFunction predicate and read the initial
BACKEND_NOT_STARTED state prematurely. The test now explicitly polls bounded
status responses; the complete retry passed. No production guard was relaxed.
Node syntax, contract freshness and scoped whitespace checks passed. The failure
screenshot was inspected without overlap; it also exposes the existing legacy
sample-history fallback for further product review. All test-owned profiles,
archives, runtimes, junctions and processes were cleaned up.

Final installed wheel SHA256:
f846626185a5a60b346527b1f8dfeb392f8bc76ba7bc6e15b879a22e3f445ff7.
Python SHA256:
1a967738a234a3bd90e8fa8b925e20a994326e1eb8b74913026a9449a933e6db.
Lock SHA256:
3baa02f8b7f200dec8b2a8ddbde4e2aef9cbacdd2c1dcf6787a81aeb37414977.
Desktop main build SHA256:
3071be608a7cdf25c10bd5f3ed5bbe7625da6b187accb42b3e746d94059e2b6d.
These identify the tested isolated build; no reproducible-wheel claim is made.
