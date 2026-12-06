# Original Supervisor Update Hold

`RunSupervisor.hold_updates(maintenance_owner, timeout=5)` is an internal async
context manager over one already-running watcher on its original loop. A live
`SupervisorUpdateHold.require_held()` checks the same token, original task and
healthy maintenance owner. This is not a whole-backend freeze capability.

The watch loop acknowledges only at its real loop boundary. It verifies the
original graph/model/tool owners' quiescence and refuses an outer or inner
failure settlement task, stopped/terminal Run, missing lease/maintenance reason
or already-due budget/deadline. It commits a final actual timer checkpoint before
acknowledging. During the hold it makes no periodic database update. It neither
closes the original active interval nor changes user pause/continue state.

The finally path removes only this update hold, wakes the same watcher, and waits
for an actual next checkpoint and due-failure processing acknowledgement. Repeated
caller cancellation cannot detach that resumption. The caller must release all
storage write gates before leaving this outer context and keep maintenance
admission closed until its exit returns. A new health fault or lost lease makes
the proof invalid; no code restores healthy state or removes another reason.

Complete Lifecycle composition must additionally close supervisor registration
and all lifecycle entry points, retain the exact complete set of owners, and
drain independent cancellation/finalization/reconciliation tasks. HealthGate's
maintenance set alone does not block those writes. Completed-segment replay can
also create a confirming graph driver. The three storage gates are necessary
after quiescence, not a substitute for these owner admission boundaries. GC is
not implemented; a future collector must join the same lifecycle freeze.

## Verification

Ten new real-root/two-SQLite cases and nine existing supervisor cases passed
together in 67.138 seconds, no skips. Tests hold business/artifact/saver gates,
copy the actual frozen saver, inspect unchanged persistent clock rows using a
read-only snapshot, and prove the original interval catches up before release
returns. Cancellation during acquisition/body, missing/removed maintenance,
duplicate hold, pending settlement, unverified owner, concurrent health fault,
and exhaustion before/during hold are covered. The initial combined test used a
helper that opened a UoW under the freeze and was correctly rejected; it now uses
the read-only snapshot API. Strict mypy passed both changed production modules.

B independently ran four actual-root probes in 12.935 seconds: acquisition
timeout/cancellation, exact three-store frozen rows/events followed by active
failure, and an already-paused interval remaining at four seconds while the fixed
deadline elapsed. Release processed the deadline before returning without
clearing pause. No remaining concrete issue was found for this single-watcher
scope. No public capability or production backup export is enabled.
