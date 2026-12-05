# Run observation IPC

The sandbox preload exposes `observeRun(selection, listener): dispose`. Selection
contains exactly Run, Session and Workspace identifiers. The main window/main
frame/origin are verified for all three fixed IPC channels. Electron event objects,
raw IPC, credentials, transport configuration and arbitrary requests are never
passed into the renderer. The shared TypeScript DTOs have no main/Node imports.

The production main creates an unbound `RunObservationBroker`. A verified K7
lifecycle owner must call its main-only `bind(transport)` before observation is
available. Binding is single-assignment. A backend instance replacement requires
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

The 126 Node cases and real Electron boundary check passed. Actual Electron
validation covers isolated temporary-profile launch, sandbox preload loading,
explicit unavailable state, rejection of a second same-origin window, reload and
process cleanup. The screenshot is an existing workbench, not proof of a connected
Run. K7 bootstrap, typed mutation methods, K6 body reads, UI and managed shutdown
are separate remaining integration work.
