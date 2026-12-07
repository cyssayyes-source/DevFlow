# Retained Run Driver

Date: 2026-12-07. A51 internal implementation and scoped validation complete.

## Internal Entry Point

`RunDriver(runtime, runs, activity, identity, *, projection_policy,
poll_interval=0.1, drain_timeout=5.0)` requires the exact shared scheduler, health,
human/input ledgers, model/tool owners and `GraphCoordinator.verify_prepared_step`
callback. `start()` loads the original immutable Run profile, checks zero execution
history, configures managed time and starts the original supervisor and serial
loop. It does not accept model settings, initial graph state or a credential.

`wait()` shields the retained task and returns `RunDriverOutcome`. `notify()`
wakes the loop after a committed control/input command; bounded polling remains
a fallback. `stop_and_drain()` signals and joins the original owners. A timeout
retains their work and claim for another drain attempt. A cancelled loop retains
its original outcome for `wait()`, but retirement separately joins its original
shielded turn and cleanup. Late source faults, including faults in control-error
handlers, immediately close shared health and remain visible to drain callers.
These are internal
same-process methods, not HTTP capabilities or old-owner recovery.

## Dispatch And Evidence

- Every actual turn is registered with lifecycle ingress. The idle loop is not
  a privileged watcher and holds no permanent operation token. During capture
  it cannot read storage, advance a graph or manufacture a new owner.
- Initial state comes from the original trigger and zero input cursor. Segment
  IDs bind the original identity, graph-codec position and complete operation
  document. An unchanged checkpoint refuses further spinning.
- Input batches apply only at `input_sync`. Human waits reconcile control and
  use the exact original pending intent. A response never bypasses pause.
- Retry polling verifies the original stopped model boundary and asks the
  actual Gateway whether its durable retry is ready. It performs no graph
  advance or new request before readiness.
- Success uses the actual completion candidate, original stopped-adapter
  verifier and `RunFinalizer` transaction. Cancellation consumes an existing
  original cancellation receipt. Capacity/deadline/active failures retain the
  existing narrowly authorized failure services and original cleanup.
- `GraphCoordinator` now retains one latest stopped reader per Run. Model
  verification uses the unique active original adapter. Reads are retained
  across caller cancellation, visible to lifecycle/capture/drain, and verify
  business identity, exact segment and store binding before and after awaits.

## Explicit Refusals

Source/input invalidation at a nested model retry has no authorized return to
the root input boundary yet. A completion candidate invalidated by new input
also has no Coordinator continuation transaction yet. Both return `refused`,
preserving the original graph/candidate/attempt and claim. Unverified or
unsupported control causes likewise cannot be converted into success or a
different failure cause. B's existing completion continuation primitive is a
later business integration, not an implicit fallback here.

The direct question path uses B's exact consumed-interrupt proof before the
parent wrapper continues. A deeper ToolCycle can retain the Human interrupt
after that child has completed; its later historical propagation is still
unsupported and rejected. This round does not claim an end-to-end approval and
tool-execution loop.

The original budget supervisor remains responsible for time/deadline checks
while a nonterminal driver is refused; explicit teardown still drains the
originals. `refused` and `stopped` are local driver outcomes, not persisted Run
terminal statuses.

## Verification Record

- Original-owner callbacks: 7 new actual SQLite/SDK tests, 125.867s, no skips;
  existing graph dispatch 3 and lifecycle receipts 3 also passed.
- Missing original profile and mismatched verifier refuse without creating
  tasks or faulting healthy storage. Paused idle ingress/watcher hold passed,
  9.242s, with no loop writes or first graph dispatch.
- Actual inflight cancellation and stale retry/input boundary: 2 tests,
  77.535s, no skips. One original attempt, exact retirement, one terminal result
  for cancellation; no checkpoint/attempt change for stale retry.
- The first complete four-case run took 941.276s: four-role formal success,
  cancelled passive waiting and durable retry passed; the question case failed
  in B's stopped-boundary reader before entering the original human wait. It
  treated an unstarted child snapshot as a completed child. B owns that fix;
  no reader bypass is used here.
- Original-loop cancellation retirement: initial 3 permanent tests, 43.866s,
  then all 4 final tests, 52.737s, no skips.
  Repeated drain preserves the cancelled execution outcome, a retained turn
  prevents early retirement, and a real missing-table read in the admission
  handler immediately faults all shared owners without losing its exception.
  A further simultaneous loop-cancel/source-failure case initially failed in
  11.410s because the completed failed turn was discarded. Only successful
  turns are now cleared; drain retains the original failed turn and exception.
- Nonincremental strict mypy passed all 84 configured production entries;
  the two changed modules passed again after the final retirement correction.
- Completion/input race: 1 actual four-role test, 271.201s, no skips; new input
  refuses the terminal commit and preserves the original candidate, checkpoint,
  input and claim.
- B67 `9c79c0d` closes the unstarted child window. The next actual question run,
  80.741s, passed paused-answer checks and original resume, then exposed a
  second reader refusal: the parent wrapper still retains its consumed child
  interrupt. With B's consumption check, the next 70.312s run passed that
  boundary but refused a normal return to input sync as unverified control.
  B owns these exact consumption/control-lineage checks; the full question
  consumer is still being finalized without bypassing the reader.
- B68 `dcdd294` supplies the exact consumed-wait and normal human-return
  checks. Its independent positive/negative cases and engine regressions passed;
  A's next five-request run reached reporter but exceeded its 300s post-answer
  test wait, 366.076s including setup/cleanup. That single overall test wait is
  now 480s; persisted model timeout and production budgets are unchanged.
  The final consumer is still being verified.
- The 480s post-answer run also reached reporter but timed out (591.162s
  including teardown). The fixture asserted on its first unsuccessful drain,
  skipped the remaining owners and subsequently encountered an active saver
  and locked temporary directory. The two identified retained test processes
  were stopped after confirming their command lines. Cleanup now retries the
  original drain, attempts every original adapter and reports errors only after
  cleanup; a diagnostic deadline cannot release a live writer's lease.
  The question semantic test alone injects a fixed monotonic clock before
  startup. Its persisted 600s budget, 10s model timeout, real asyncio wait and
  all five-request/answer/terminal assertions remain unchanged. Real time and
  exhaustion remain covered by the dedicated active-time/supervisor suites.
- Final five-request question consumer passed in 413.556s, no skips. It keeps
  the paused checkpoint and original answer intent, consumes that intent only
  after continue, applies the answer once and completes all five accepted SDK
  requests. The original finalizer commits exactly one succeeded result/event,
  releases the claim and keeps validation `not_run`. All 20 new A51 cases have
  now passed in the documented groups; no paid requests were made.
- The final cleanup helper revision also passed the original paused/maintenance
  test in 17.102s; its module compiles. No source implementation changed after
  the previously recorded strict checks.

Initial failures are retained: the first turn omitted the configuration deadline
column; segment hashing initially passed dataclass tuples outside the JSON data
model. These were corrected by the original failure-service identity read and
the existing graph codec. A complete four-role run reached its completion
candidate but exceeded the test's initial 150s overall wait; the integration
wait is now 300s. The persisted model request timeout remains 10s. Test-only
pause argument order and question-intent join assumptions were corrected.
Independent B review also reproduced historical loop cancellation permanently
blocking drain and a detached turn's exception handler bypassing the source
fault handler. Retirement now joins original work separately from execution
outcome, and storage protection surrounds the entire handled turn.

## Remaining Product Gates

No public Run creation/control/generation grant, bootstrap active shutdown,
machine-validation applicability, old executed-owner recovery, restore/upgrade,
or G3/G4 acceptance is enabled by this round. The HTTP content/credential in
these consumers is explicit offline fixture material; actual runtime ledgers,
SDKs, graph, checkpoints, tools and termination services remain production code.
