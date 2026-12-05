# Run observation IPC

The sandbox preload exposes `observeRun(selection, listener): dispose`. Selection
contains exactly Run, Session and Workspace identifiers. The main window/main
frame/origin are verified for all three fixed IPC channels. Electron event objects,
raw IPC, credentials, transport configuration and arbitrary requests are never
passed into the renderer. The shared TypeScript DTOs have no main/Node imports.

The production main creates an unbound `RunObservationBroker`, then binds it after
the owned backend reports actual readiness and negotiated `run.observe` capability.
`ApplicationBackend.observationTransport()` is main-only and refuses new binding
before readiness, after shutdown intent or original-child exit. Binding is single-assignment. A backend instance replacement requires
a new broker; no renderer method can set or override it. The workbench does not
yet subscribe to real Runs or use local IDs as backend IDs.

Up to eight observers of the same selection share the store/stream. The broker
rejects conflicting selections and duplicate observation IDs. Each observer may
have one unacknowledged state plus one latest pending state; intermediate views
are coalesced. This bounds IPC backlog without dropping business events from the
underlying store. Delivery IDs increase across renderer reloads. Only the exact
pending ID acknowledges an update. After 15 seconds without acknowledgement,
one timeout result is delivered and the observation is disposed.

Preload registers its listener before invoking main, strips the privileged event,
acknowledges consumed updates, filters duplicate/foreign delivery IDs and removes
listeners on disposal or failure. Late registration completion cannot revive a
disposed listener. Navigation/process loss/window close reset the broker. These
actions release transport resources, not runtime tasks or shutdown holds.

Verification:

```powershell
npm run build:desktop
node --test tests/run-observation.test.mjs tests/run-store.test.mjs tests/backend-http.test.mjs tests/backend-codec.test.mjs tests/run-transport.test.mjs tests/provider-connection.test.mjs
# Point at an installed Playwright package when it is outside desktop/node_modules.
$env:DEVFLOW_PLAYWRIGHT_MODULE = '<absolute path to playwright>'
node tests/run-observation.electron.mjs
```

The initial 126 Node cases and real Electron boundary check passed. Actual Electron
validation covers isolated temporary-profile launch, sandbox preload loading,
explicit unavailable state, rejection of a second same-origin window, reload and
process cleanup. The screenshot is an existing workbench, not proof of a connected
Run. K7 bootstrap, typed mutation methods, K6 body reads, UI and managed shutdown
are separate remaining integration work.

## Installed observation consumer (Round 23)

The main owner now consumes A's actual observation service using the frozen
`/api/v2` base path. An installed Electron test found A initially routed unprefixed
paths; A corrected its HTTP boundary without changing the frozen contract.
No renderer-provided URL/token/path and no control capability were added.

```powershell
node scripts/stage-backend.mjs --replace
npm run build:desktop
node --test tests/run-observation.test.mjs tests/run-store.test.mjs tests/run-transport.test.mjs
node tests/application-backend.integration.mjs
node tests/run-observation-installed.electron.mjs
node tests/run-observation.electron.mjs
```

The installed test prepares a queued Run through real runtime services in an
isolated profile. That test-only fixture is not a public Run creation flow. The
actual Electron main reads its snapshot and SSE, refreshes after a durable Unicode
message, rejects mismatched Workspace identity, reloads the renderer, and verifies
the authoritative cancelled result after managed shutdown and same-profile restart.
A missing Run is a frozen 404; all eight control commands remain unavailable.
The separate boundary check verifies foreign-window rejection and preload isolation.
The 61 focused store/IPC/SSE tests, desktop build and installed lifecycle check pass.

The corrected staged runtime wheel is
`ab5becb642abe150413bbed23b4ff11226cc626cb076c63874834fd639059465`;
uv.lock is `0bd32e1a77188bcb0e69143d6b248375b6d88c4d33bcc852851751e9d08c1f8c`.
This working-tree wheel includes A's prefix fix and concurrent backend files,
not a reproducible release commit. The Round-22 distributed directory is unchanged.
Product Workspace/Session discovery, Run creation/control, complete pagination and
active graph/tool shutdown remain separate integration gates.
