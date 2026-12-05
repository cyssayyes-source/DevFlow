# Restricted control IPC

Date: 2026-12-06. This component connects the eight existing Run controls to
main/preload. The product main remains unbound pending the trusted A bootstrap.

`RunControlIpc` registers separate pause, continue, guidance, answer, cancel,
approval, recovery and retry channels. Preload exposes the corresponding typed
methods only. There is no renderer-controlled channel, operation, URL, header,
credential, executable or binding method. Each main handler requires exactly one
argument and validates the current main window, main frame and renderer origin.
Full request, target and conflict-version validation remains in RunControlBroker.
The bridge returns explicit `BACKEND_UNAVAILABLE` until main binds it.

The verified lifecycle owner may call this main-only construction path:

```ts
runControls.bind(connection.createBackendTransport(), {
  state: () => runObservations.state,
  readiness: (signal) => connection.readiness(signal),
  refresh: () => runObservations.refresh(),
});
```

The observation source is the same immutable selected snapshot delivered to the
renderer. A receipt requests its refresh, not a local business-state transition.
Ordinary admission does not authorize controls; cancellation retains the broker's
storage/reconcile emergency path and does not wait for readiness.

Navigation, renderer loss and window close abort the old document's readiness
and HTTP transfers without invoking business cancellation. The same broker and
bounded idempotency history survive renderer resets for the same backend. Even a
readiness implementation that ignores cancellation cannot dispatch after reset;
the command retains its original combined abort signal through the request.
After an unknown outcome, altered body/key reuse is rejected and explicit retry
uses the exact original request. Receipts are withheld from obsolete senders.

At most 16 IPC calls may await results at once, including duplicate invocations;
the broker still allows only four actual command requests and 64 outcomes.
`close()` removes handlers, aborts transfers and permanently closes the control
owner. It is distinct from `resetRenderer()` and must follow backend ownership.
Neither operation supplies runtime safe-exit evidence.

Verification: desktop build passed; 15 control-IPC, 15 observation/preload and
23 existing broker tests passed. Actual Electron 45.6.1 with Playwright validated
all eight methods, unavailable binding, rejected auxiliary same-origin window,
reload and sandbox/context-isolation with Node integration disabled. Its owned
process and temporary profile were cleaned. Screenshot:
`output/playwright/run-observation-electron.png`.

The real bootstrap binding, workbench controls and integrated managed exit are
still pending. These component and Electron checks do not establish a working
business Run or real backend execution.
