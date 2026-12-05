# Run control command boundary

`src/main/backend/controlBroker.ts` is a main-only command component for the eight
frozen Run controls. `shared/runControl.ts` defines their individual signatures;
no generic transport or execution method is exposed. Production main/preload/UI
wiring still requires the real K7 lifecycle owner and a selected authorized Run.

Construction injects the authenticated transport, current immutable Run view,
actual lifecycle readiness and a snapshot refresh callback. The component checks
full frozen request/response schemas, selected Run ownership, original conflict
versions and current approval/question identity. It rechecks selection/version
after checking instance/protocol compatibility. Execution admission is not used
as a substitute for runtime's control-command decision. Cancellation reaches the
known authenticated runtime without waiting on readiness, including when the last
snapshot is stale; it still retains its original conflict version and key. This
preserves A's emergency stop path during storage/reconcile faults. Other commands
still require a current snapshot; backend admission remains authoritative.
Target, body and key are copied before asynchronous
work, preventing later caller mutation from retargeting a request.

Results distinguish accepted receipt, server rejection, not sent and unknown
outcome. They do not mutate lifecycle, pause or input facts. Every dispatch
requests a subsequent authoritative snapshot, including failed/unknown outcomes.
Accepted receipts bind the original Run/Session/Workspace; retry must reference
its source Run and return a distinct Run identity. Server diagnostic text never
crosses this result boundary.

The caller supplies one stable idempotency key per user intent. Identical pending
submissions share one request. Reuse with a different target/body is rejected.
Unknown outcomes may be explicitly retried with the exact original request, even
if versions subsequently changed; the backend ledger must resolve that key before
normal version checks. There is no automatic mutation retry or substitution of
new versions/keys. A failed readiness check on such a retry does not erase the
original unknown outcome. At most four commands are in flight; 64 history entries
are retained, with unresolved outcomes never evicted to make room.

`close()` aborts transport and drains pending calls. An aborted dispatched request
can still have committed on the server, so its result remains unknown. Navigation
must not represent this as business cancellation. This component does not supply
emergency shutdown: the independent lifecycle client handles managed exit.

Verification: Electron compilation and `node --test tests/run-control.test.mjs`
passed 21 tests using published frozen request/response examples. Coverage includes
all eight commands, source/version races, immutable input, duplicate requests,
unknown acceptance, bounded concurrency/history, response ownership and disposal.
No real backend control or UI completion is claimed before integration.
