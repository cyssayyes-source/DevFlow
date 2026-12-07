# C117: Electron Observation Reconnect Boundary

Date: 2026-12-08 (Asia/Shanghai). Status: actual Electron IPC and loopback
HTTP/SSE consumer passed. Python startup and installed acceptance remain open.

## Scope

`tests/run-observation-reconnect.electron.mjs` launches the original compiled
main entry, renderer and sandboxed preload in a temporary application/profile.
The fixture replaces only ApplicationBackend lifecycle/start/transport selection
and shutdown methods. It supplies the two original BackendHttpTransport objects,
real codecs and an authenticated test-owned Node HTTP server. No Python process
is started, no startup gate is changed, and no lifecycle result is represented
as production backend evidence.

The original main IPC handler, sender checks, preload invocation and automatic
acknowledgements, broker, RunStore, HTTP decoding, SSE parser and retry delays
run unchanged. Instrumentation records actual store identities and IPC channel
counts without replacing observation logic. The server accepts only the exact
test Run paths and GET requests with its synthetic main-held bearer token.

## Verified Behavior

- The original window has sandbox/contextIsolation enabled, Node integration
  disabled and no renderer `require`.
- A logical snapshot and actual SSE connection are established. Ending that
  stream and returning five valid HTTP503 responses exhausts the original
  six-failure policy. The retained snapshot stays stale and unchanged.
- Foreign Run ownership, added request fields, a non-ready lifecycle, missing
  transport and a second real BrowserWindow are refused before another GET.
- Two concurrent real preload retries yield one acceptance and one refusal.
  While the resulting snapshot GET is held, the original snapshot remains
  stale. Releasing it restores the stream and clears stale status only after
  the original codec/store accepts it. The same store identity is retained.
- A malformed snapshot blocks the store, retains its prior snapshot and refuses
  explicit retry. No request switches to the legacy domain.
- After unsubscribe, a legacy budget Run gets exactly one initial logical-domain
  mode-mismatch response, then selects the independent legacy capability. Its
  exhausted-read/manual-reconnect cycle stays pinned to that legacy domain and
  retains the second original store, budget and snapshot.
- Unsubscribe/reload removes the old subscription; retry cannot recreate it.
  All HTTP calls are GETs. No generation Send/confirm, credential, pause or cancel
  IPC is dispatched. The lifecycle projection does not disclose the test token.
- The original desktop exit path closes the fixture transports and observations.
  The actual Electron process and all test streams are gone afterward. This is
  not evidence of a Python owner's active-task drain.

## Commands And Evidence

Explicit-path archive: `.local/c117-staged-source/desktop`.
Final test tree: `f94865f986ebbf7c40ac46e65215a42a37c55db7`.
The complete isolated build passed before the fixture-only corrections; product
source stayed byte-identical throughout. It includes all generated-contract and
TypeScript checks. The existing Vite bundle-size advisory remains.

```powershell
npm run build:desktop
$env:DEVFLOW_CONTRACT_PYTHON = 'D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe'
$env:DEVFLOW_PLAYWRIGHT_MODULE = 'C:/Program Files/WindowsApps/OpenAI.CodexPrimaryRuntime.v26-1205-1369-0_26.1205.1369.0_x64__3k8sg7r9htsxt/dependencies/node/node_modules/playwright'
node tests/run-observation-reconnect.electron.mjs
```

The final complete consumer passed in 38.132s with both modes and no skipped
branch. No test timeout/retry interval was increased or shortened. C116's65
Node cases and browser reconnect workflow are prior evidence, not rerun here.

`output/playwright/observation-reconnect-electron.png` was inspected: the real
renderer loads normally after the probe unsubscribes and reloads. That image
shows the empty local workbench, not a visible reconnect workflow. C116 remains
the specific desktop/mobile reconnect-button layout evidence.

Preserved fixture failures:

- First command exited1 in2.109s before Electron: the test incorrectly treated
  legacy `tools`/`changes`/`validation_records` arrays as paginated collections.
  The corrected fixture is validated with the frozen codec before launch.
- Second command exited1 in8.119s because the test's HTTP error omitted required
  `request_id` and `details`. The real codec correctly produced
  BACKEND_INVALID_RESPONSE. Full error envelopes are now validated before launch.
  Retained directory: `%TEMP%/devflow-observation-reconnect-nEMkW9`.
- Subsequent failures retain bounded request/main-state diagnostics in the
  private fixture directory; no real credentials are used or recorded.

## Remaining Gates

This round changes only tests and evidence. It does not validate Python-backed
reconnect, installed Electron, the full question chain or complete C7/G3.
C-BUG-006 still blocks the planned source/installed acceptance;20s is unchanged.
A95's combined CLI remains unpublished. C97 stays the verified distribution,
C111 remains unaccepted, and installer/upgrade/restore/wider provider runtimes
and full C/G3/G4/G5 remain incomplete. No package, backend/schema, model request,
real secret, paid call or cross-chat message was introduced. All test command
sessions ended; unrelated shared files and dependency junctions were preserved.
