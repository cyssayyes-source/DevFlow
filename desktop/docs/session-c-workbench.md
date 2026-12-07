# Persistent workbench consumer (Rounds 53-54)

Date: 2026-12-07 (Asia/Shanghai). Backend surface: A48 e7a497d, workbench-v1
release 2.4.0. Final installed consumer baseline also includes B61 998764d.

The desktop now consumes persistent workspace discovery and the frozen workspace/
session creation and session discovery operations. The separate workbench schema
is generated and checked locally; the frozen 19-operation map remains unchanged.
The original authenticated transport supplies the connection. ApplicationBackend
exposes it only after readiness, with the negotiated read/create capability and
no shutdown intent or observed owner exit. No Run creation/control is enabled.

## Main And Renderer Boundary

Four fixed IPC methods validate the original main window/frame/origin and strict
arguments. Workspace creation consumes the C52 opaque selectionId once, rechecks
the original document and connection after asynchronous directory verification,
and sends the main-owned root. Renderer paths, headers, URLs and authority fields
are refused. The returned canonical root/name or session workspace/title must
match the request before adoption. Validated 4xx errors report rejection; lost,
malformed or 5xx responses remain unknown. Private transport diagnostics are not
sent to the renderer.

The main owner retains up to 256 immutable request fingerprints/results across
renderer replacement, admits one POST at a time and bounds duplicate waiters.
Repeating one requestId never resends its POST; changed content is refused. This
is a process-local replay guard, not server idempotency or cross-restart exactly-
once delivery. Unknown results disable resubmission in the current dialog. The
UI offers explicit list refresh without claiming a same-title session or an
existing root came from that uncertain request. New explicit operations remain
subject to the server's duplicate-root rejection and nonunique session titles.

The persistent view becomes the default after capability negotiation. Old local
history/settings keep their original key and an explicit navigation entry.
Session drafts use devflow.workbench.server-drafts.v1, bounded to 100 sessions,
20,000 characters each and 1,000,000 serialized characters, without eviction.
Storage failure is visible. New sessions retain current_run=null and a disabled
task send control. Existing current_run selects the original read-only Run
observation/facts view; metadata never grants execution permission.

Pagination keeps one data page and at most 256 navigation cursors, rejects
duplicate IDs/adjacent overlap/cursor loops, and ignores superseded replies.
An expired cursor requires explicit refresh. Sessions are globally paginated by
the published API; only the selected workspace's entries on that page are shown.
The client does not silently scan every page or claim a cross-page snapshot.

## Verification

```powershell
cd desktop
npm run build:desktop
node --test tests/workbench-ipc.test.mjs tests/workbench-model.test.mjs tests/workbench-transport.test.mjs tests/backend-http.test.mjs tests/run-observation.test.mjs tests/workspace-directory.test.mjs
$env:DEVFLOW_PLAYWRIGHT_MODULE='D:/CodexDownloads/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright'
$env:DEVFLOW_BROWSER_CHANNEL='msedge'
node tests/workbench.browser.mjs
node tests/workbench-installed.mjs 998764d
```

The 84 focused Node tests passed together in 4.843s, without skips. Desktop
build, TypeScript and all contract freshness checks passed. Browser interaction
checks passed for accepted/unknown creation, separate drafts across reload, local
history retention, escaped input and 1365px/375px layouts. Screenshots were
inspected. The existing approximately 500 KiB bundle warning remains.

The installed harness builds a git archive of the explicit stable commit into
a temporary runtime, copies the current desktop build, and runs the actual
relocated interpreter/wheel and Electron main/preload/renderer. It does not stage
uncommitted A/B sources or replace the shared runtime/distribution. A native
dialog result is supplied by the test, then all selection/IPC/HTTP/Windows root
observation/database paths are real. It checks forged paths, foreign windows,
duplicate roots, same-title distinct sessions, bounded pages, shutdown/restart,
old cursor rejection, original IDs/drafts and unchanged local history. The
ApplicationBackend consumer also exercises SQLite contention and explicit
shutdown retry using the same runtime. No model request or tool execution occurs.

Final immutable 998764d installation and both consumer scripts passed. The
relocated Python digest is
1a967738a234a3bd90e8fa8b925e20a994326e1eb8b74913026a9449a933e6db;
the tested wheel digest is
adbdac8ae4ac9010cf88fe9cc0771c5421032823f1d9cb9599def9bb7d8ac8d6;
the dependency lock digest is
3baa02f8b7f200dec8b2a8ddbde4e2aef9cbacdd2c1dcf6787a81aeb37414977.
This is an isolated installed-runtime/Electron consumer test, not a rebuilt
Windows distribution or a reproducible-wheel claim. Test-owned processes,
temporary archives/runtimes/profiles and directory junctions were cleaned.

Initial failures are retained: default Playwright Chromium was unavailable;
Vite development loading timed out, so the browser fixture now uses an isolated
production build. A new profile had no old local storage until a real local
draft was saved, correcting an initial test assumption. One cold 998764d launch
hit the unchanged 20s startup deadline during reported whole-machine contention;
the next same-baseline launch passed. A later restart assertion selected the
other same-title session; the test now selects the original persisted ID and
checks its exact stored draft instead of using title identity.

## Round 54: Existing Run Navigation

The selected Workspace/Session/Run identity now gates the state passed into the
facts panel during rendering. Changing selection cannot briefly render the old
Run before the observation effect clears its state. The original observation,
page cursor, projection and shutdown owners are retained.

The new actual Electron consumer selects existing current_run values through
the persistent workbench UI. An isolated fixture creates two queued Runs through
the original internal RunService and real Windows workspace identity. It adds
registered projection content and enough stored messages to require another
page. This is test-only preparation, without model requests or graph dispatch.

```powershell
cd desktop
npm run build:desktop
node --test tests/workbench-model.test.mjs tests/run-observation.test.mjs tests/run-pages.test.mjs
$env:DEVFLOW_PLAYWRIGHT_MODULE='D:/CodexDownloads/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright'
node tests/workbench-installed.mjs 998764d --history
```

The 37 focused Node tests passed in 1.535s without skips. Desktop build,
TypeScript and all contract freshness checks passed. The installed Electron
consumer passed all nine recorded checks: original current_run selection,
switching two Runs, discarding a delayed original HTTP page after selection
changes, 16,384-code-point projection pagination, escaped HTML-like text, empty
Session draft isolation, real queued-owner shutdown and terminal discovery,
formal result on the second message page, and a new current Run excluding old
session history. The delay wraps the actual original transport after its HTTP
response, with no substituted response. Three real application launches use the
same isolated profile and verify persisted state across normal shutdown.

The first attempt stopped at the test instrumentation because Electron's debug
evaluation context has no dynamic-import callback. Loading the same existing
ES module through Node's createRequire fixed that test-only issue. The complete
retry passed; neither startup deadline nor production validation was relaxed.
The final desktop screenshot was inspected without overlap. All test-owned
processes, profiles, source archives, directory junctions and runtimes exited or
were removed. No shared runtime or Windows distribution was replaced.

Final source: 998764d6e92e006c1417eb5c99fd0331c86621b6. Python and dependency-lock
digests match Round 53. This test's wheel SHA256 is
7f098536394b45b4a361f5f1e5a988128579759e7ff49eef2f3c0b51deb36791.
The wheel digest identifies this build; it is not a reproducible-wheel claim.

## Remaining Gates

This closes the minimal persistent workbench consumer, not complete C delivery.
Production provider generation authorization/Run admission and control, installed
active Agent shutdown, remaining detailed views, validation applicability,
restore/upgrade and fixed-distribution G3/G4 acceptance remain separate work.
The current provider settings are renderer-local configuration; main's one-shot
GET /models probe binding does not authorize generation or store a secret vault.
