# Lifecycle Ingress Gate

## Scope

`HealthGate.lifecycle` is the shared local ingress owner. `operation()` covers
the full public operation, including already-completed graph reconciliation.
`spawn(factory)` reserves before scheduling and retains the actual task until
completion; cancellation of its passive waiter does not remove that task.
`schedule(loop, callback)` also retains queued desktop shutdown work.

`hold_ingress()` refuses active operations instead of interrupting them. Its
live proof captures every registered original supervisor, checks the original
thread/loop, and rejects new external operations or supervisor registration.
Only the exact original watcher tasks and explicitly retained child tasks may
perform nested lifecycle work during acquisition/release. An ordinary child
task inherits no privilege. Changed watcher membership invalidates the proof.

The entry hooks cover graph execution and both captured-receipt confirmations,
failure/cancellation requests and original settlement tasks, finalization,
pause confirmation/control, guidance/answers/approval decisions, scheduling,
zero-history recovery/cancellation, and desktop reconcile/shutdown.
Emergency storage-fault stop broadcasts remain available.

## Evidence

- Initial review reproduced cancellation of zero-history cancellation while an
  artifact `to_thread` worker still ran, after the checkpoint absence hold had
  exited. Settlement now runs in a retained shielded task; the real child/dead
  owner regression keeps both the worker and absence hold through completion.
- B reproduced direct `confirm_retired` and `confirm_for_termination` modifying
  saved input receipts during a hold. Both entrances are now gated. B's two
  real graph/SQLite regressions verify unchanged business/checkpoint records
  while held and exact one-time confirmation after release (3.843 seconds).
  A third registered-watcher/nested-failure case confirms the original receipt
  before terminal failure, while external confirmation stays closed (3.534s).
- 18 initial gate/root/watcher-freeze checks passed (24.835s); 22 desktop,
  supervision and zero-history checks passed (59.877s); 49 cancellation, pause,
  finalization and recovery regressions passed (270.614s); 37 input, human,
  scheduler and gate checks passed (25.867s). No skips in these runs.
- Final A targeted gate/root/worker/desktop checks: 11 passed (7.890s).
  B independently ran the same scoped 11 checks: 8.455s, no skips; its final
  review found no further concrete issue in this declared scope.
- Two original Run watchers are frozen together; new registration is refused,
  the complete business dump stays unchanged, and release awaits actual clock
  accounting. The first test omitted the second Run's joint quiescence check
  and was correctly refused. After using the real three-owner entry checks,
  the final case passed (1.939s).
- Final combined 12 gate/root/two-watcher/worker/desktop cases passed in
  12.085s, no skips. Root nonincremental strict mypy: 74 configured source
  entries passed.

## Remaining Capture Work

This gate does not by itself prove all execution or store writers stopped.
Graph cleanup remains owned by the coordinator and must pass actual quiescence;
model/tool cleanup and validation workers require their original owner checks.
The future capture coordinator must bind the actual data lease and all owners,
close ingress, obtain every original watcher update hold, recheck quiescence,
then hold business/artifact/checkpoint storage gates. Release storage gates
before watcher holds, await each actual resume acknowledgement, and reopen
external ingress last. Busy capture may refuse without stopping execution.

No complete exporter, restore/upgrade path, public control capability or G4
completion is claimed. Direct internal repositories are still protected by the
storage gates, not by pretending every mutation is a lifecycle operation.
