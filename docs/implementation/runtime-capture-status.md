# Original Runtime Capture Boundary

`RuntimeCapture(activity, artifacts, checkpoints).run(callback, timeout=5)` is
an internal, busy-refuse whole-store freeze. It is not a backup exporter or an
upgrade/recovery permission. The timeout bounds acquisition waits; it does not
abandon a trusted callback or its original cleanup. `wait()` joins the retained
capture after a passive caller cancels.

## Ownership And Ordering

The same backend's original data-directory lease, database, artifact registry,
activity service and exact graph saver are required. GraphCoordinator records
B's `CheckpointStoreBinding` from actual constructed drivers and rechecks the
original live saver capability. A different same-directory store or reopened
instance is not equivalent. Capture with no prior verified driver binding is
currently refused; a future zero-dispatch composition path needs its own trusted
binding rather than trusting the capture argument.

Ingress closes atomically before maintenance begins. Its weak execution-owner
registry is promoted to strong references for the entire hold. Local original
model/tool/graph tasks, pending validation/cleanup and confirmations must be idle.
Persistent whole-database checks reject unretired attempts/segments and started,
unknown or incompletely reserved tools even when a local owner was collected.
Nonterminal owned Runs require exact original managed watchers and claims;
queued unclaimed Runs must have no execution history. Terminal claims are refused.
Gateway use is from registered root operations; capture_idle alone is not an
independent admission fence for arbitrary direct calls.

Each original watcher acknowledges its hold after joint quiescence. A retained
worker owns both synchronous business/artifact barriers and releases them on the
same thread. B's checkpoint freeze remains on its original loop. The callback's
live `FrozenRuntime` is task-bound, rechecks the complete boundary, and exposes
`backup_checkpoints_to(Path)` using the actual B backup operation. Callback I/O
must be awaited; detached work cannot use the proof.

Release first joins the checkpoint operation and releases all three stores,
then waits for each original watcher to resume, account elapsed active time and
process deadlines, then reopens external ingress. Other maintenance reasons
survive. Known source-storage failures broadcast emergency stop before releasing
fences. Recovery failures cannot restore healthy admission or repeatedly bump
the same fault revision. Destination-only OS errors are not source faults.

## Evidence

Initial eight real root/two-store cases passed in 15.263 s. Combined earlier
gate/capture/ingress/receipt cases passed (21, 29.970 s). B identified three P1s:
failed resume while entering a watcher hold, an unrelated same-directory saver,
and source SQL errors broadcast only after release. All were fixed; B reran the
original windows (three, 5.369 s) and reviewed the checkpoint-exit/worker-join
guards without remaining findings. The actual binding capability is B 1aba49c.

Independent A review then reproduced source artifact-directory rename raising
bare FileNotFoundError with healthy admission. Known source path access/type/
identity failures now become StorageError; a real rename under a delayed fence
and a destination-error positive case are permanent regressions. Final capture
and existing real graph dispatch: 17 tests, 30.876 s, no skips. Earlier full root
nonincremental strict mypy passed 75 entries; final five-module strict also passed.
B independently reran the source/destination pair (3.948 s); A independent review
repeated the original directory-loss probe after the fix, with no remaining
concrete findings in this scope.

Two expanded commands mistakenly listed nonexistent test modules
`test_native_process_catalog` and `test_graph_runtime`. Their real selected tests
passed (16 native/migration and 39 lifecycle/receipt cases), but the commands
failed at module loading. The real graph module is `test_graph_dispatch`, included
in the final successful 17-case run. These loader failures are not counted as
passing test cases.

## Remaining Work

No business database copy, artifact exporter, manifest producer, retained private
stage lease, atomic publication, restore or GC is provided here. The earlier
private-directory proof is only a point-in-time identity/ACL observation. This
increment does not enable public control, production Agent bootstrap, installed
active shutdown, or G4 acceptance. Unknown execution remains blocked.
