# Execution backend substitution through the runtime (Round 32)

The C-owned tests/adapter_contracts/test_runtime_execution.py adds one shared
assertion set over the real ProcessJournal, ReadOnlyToolGateway, HumanWaitService,
business SQLite, persistent LangGraph waits/checkpoint SQLite and artifact store.
Only the execution factory changes between ControlledExecutionBackend and
WindowsExecutionBackend. No runtime, budget, approval, HTTP or desktop branch is
selected by backend name.

Both implementations execute the same four assertions:

- The original approval is consumed through the durable wait before a committed
  exact started reservation reaches start. Wrong spec/reservation binding and
  forged process creation identity are rejected. Verified stopped/drained facts
  are persisted with disposal and no foreign-key violations. Rebuilding the
  journal/Gateway reuses the durable result without another start.
- A received but unconsumed decision remains behind the common pending-input/
  source barrier (CONTEXT_SUPERSEDED), with no process authorization or process
  result. Neither implementation starts.
- Unverified disposal persists an unknown outcome and retains the original
  reservation and Workspace claim. Reentry reuses that unknown result and cannot
  replay start or use the unstarted-call cleanup path.
- Missing process-tree capability is rejected before planning/preparation/start.
  Network isolation is explicitly unsupported by both implementations.

Successful command completion leaves the Run running with its claim and no
formal result Message. Exit code zero is not task acceptance or validation.
The tests do not alter Run state transitions, manufacture approvals or use a
permissive reservation verifier. The existing actual fixture's approval helper
uses the original graph interrupt/decision/resume consumption over both stores.

The controlled implementation is test-only and creates no process. Its declared
environment_allowlist capability checks the minimal.v1 profile identity, rejects
unknown profiles and supplies only simulated environment facts. A new common
component assertion also verifies unknown-profile refusal on actual Windows.
Only the Windows implementation supplies real process/Job/drain evidence. Both
runtime classes require Windows because their common fixture also verifies the
actual workspace root identity; neither establishes Linux execution/isolation.

Verification from the repository root:

```powershell
.venv/Scripts/python.exe -m devflow.check --suite adapter_contracts
.venv/Scripts/python.exe -m unittest tests.integration.test_process_gateway -v
.venv/Scripts/python.exe -m mypy backend/src/devflow/tools/process.py backend/src/devflow/infrastructure/workspace/git.py backend/src/devflow/runtime/processes.py backend/src/devflow/infrastructure/execution/windows.py backend/src/devflow/infrastructure/workspace/windows.py backend/src/devflow/tools/executor.py
```

The first shared runtime run exposed two test assumptions: RunService's read DTO
omits a null result_message_id, and the unconsumed decision encounters the common
source barrier before process authorization. Assertions now check the actual
persisted absence of a formal result and the exact barrier. All eight runtime
assertions then passed in 61.325 seconds without skips. The existing 12 actual
Windows process Gateway regressions passed in 73.064 seconds; six production
modules passed strict mypy without ignores. Full shared-runner results and the
stable A process prerequisite are recorded in the round handoff.

A's stable process prerequisite is 8988396, including the original preparation
owner cleanup fix. The shared runner also passed all 23 checks in 64.160 seconds
before that prerequisite was committed. A final shared-runner and strict-type
check consumes the committed boundary: all 23 shared-runner tests pass in 46.479
seconds without skips, and all six production modules pass strict mypy. These
runs are regression evidence, not the frozen G3 repetitions.

This establishes a production runtime port substitution check for the current
foreground process boundary. The root graph is an explicit test fixture, and
the public Agent/control composition is not enabled. Full G3 still requires
the fixed candidate, repeated T24 matrix, real Agent workflow and C7/UI evidence;
the other T01-T24/E01-E10 gates are not inferred from these assertions. No
production capability, installation payload or installed runtime is changed.

## Round 35: original-owner retirement

A's stable ownership boundary 4d2918a is now consumed by the same runtime
assertions with both execution factories. The successful-call case requires
signal_stop and drain_run before retirement_check can certify its original
call/reservation. A rebuilt Gateway may reuse a durable result but cannot
certify ownership of that historical call. Unknown disposal retains the
reservation and claim, refuses retirement and cannot use cancel_planned.

Two additional common cases verify the new boundary:

- A barrier holds collection after the backend verifies physical completion.
  Wrong-epoch stop does not settle the original call. Original-owner drain times
  out, cancellation of a drain waiter leaves execution intact, and retirement
  remains refused until the original collector finishes. The real successful
  outcome is retained with adoption refused, one start, disposed/drained facts,
  a still-running Run and its original claim. This covers late observation, not
  cancellation of a physically running process; A's Windows running-process
  cancellation case remains separate evidence.
- An unreserved process plan is cancelled without starting or manufacturing a
  process result/authorization. Injected environment-disposal failure leaves
  retirement blocked even after the not_started disposition commits. Concurrent
  retries and later repeated calls dispose the original environment once,
  preserve the original result/artifact count and emit one tool.completed event.
  A fresh Gateway cannot perform that cleanup or certify retirement. The Run
  remains running with its claim and no formal result Message.

Verification:

```powershell
.venv/Scripts/python.exe -m unittest tests.adapter_contracts.test_runtime_execution -v
```

All 12 tests passed in 74.406 seconds, without skips or an initial failure.
git diff --check passed. Only the Windows factory supplies actual process
evidence; the controlled factory proves the port substitution. No production
implementation, public control capability or distribution was changed. These
checks do not establish terminal cancellation, active-Run desktop shutdown or
the fixed-build G3 repetitions. A's subsequent internal cancellation service
43bbe37 is stable but remains outside this round's tested boundary.

## Round 41: shared active-budget boundary

The same assertion class now consumes A's stable f5e078f RunActiveTime and
RunActivityService with both execution factories. A controlled monotonic clock
fixes the boundary order; no sleeps or altered business budgets establish the
race. Enrollment happens before any graph/tool history. The original actual
GraphCoordinator, ModelGateway and ToolGateway bind to one activity owner, and
approval still traverses the persisted interrupt/decision/resume path. The
verified human wait closes time before the consumed approval resumes execution.
The model owner performs no requests.

Two new common cases cover the process boundary:

- After the exact started reservation and approval authorization commit, the
  injected clock reaches the fixed 60-second limit before the executor's physical
  claim. Both factories refuse before backend.start, dispose the prepared
  environment once and retain the reservation with RUN_ACTIVE_TIME_EXCEEDED.
  Neither a process result nor a tool observation is fabricated.
- After the original backend has physically completed and collected the result,
  the clock reaches 61 seconds. The runtime persists the exact original process
  identity, stopped/tree/writer facts and raw stdout/stderr bytes, with one start
  and successful disposal. Physical success remains succeeded; adopted is false
  in both the call and observation.

Reentry after a further five seconds reuses the original result without starting
or writing another result, artifact, event, authorization, interval or budget
projection. Both paths retain the Workspace claim, running status and absent
formal result/stop reason. Budget exhaustion alone is not a terminal result or a
machine validation result. The controlled factory supplies simulated facts;
only the Windows factory supplies actual process/Job evidence.

The four new cases passed in 27.478 seconds, and the twelve existing cases passed
separately in 75.593 seconds. All sixteen passed without skips or initial failures.
The production implementation and factory definitions were unchanged; the focused
diff check passed. The complete set can be rerun using:

```powershell
.venv/Scripts/python.exe -m unittest tests.adapter_contracts.test_runtime_execution -v
```

All test-owned processes and command sessions exited. This round does not cover
A's in-progress periodic supervisor or active-budget failure service, public
control, installed active shutdown, production Agent composition or fixed-build
G3 repetitions. No distribution was rebuilt.

## Round 42: actual supervisor with both process factories

The shared runtime assertions now consume A's stable bc6b24b RunSupervisor and
active-budget failure service. Both factories use the original managed approval,
graph/model/tool owners and one monotonic ledger from Round 41. The background
supervisor requests and settles failure; the test does not trigger that intent.

A collection barrier holds the original output after physical completion.
At 60 seconds the supervisor records exhaustion and stops the original owners.
While the collection is held, the Run retains its claim and has no process result,
formal Message or run.finished event. Cancelling a passive supervisor waiter
does not cancel supervision or collection. At 64 seconds the background checkpoint
includes the cleanup tail in the same interval. Releasing the barrier preserves
the original physical success and exact process observation, without adoption;
only then does settlement commit the unique failed/not_run result, release the
claim and close the interval with terminal evidence. Later receipt/tool replay
and explicit drain do not add a process, artifact, event, interval or budget charge.

A second case injects unverified disposal after actual collection. The process
result remains unknown/disposed=false, even though its observation records a
stopped process. Automatic settlement refuses and retains the claim and original
result. Explicit supervisor drain returns false. Closing the backend later does
not rewrite the unknown ledger result or supply the missing runtime retirement
proof; reentry cannot execute again.

Both unknown cases passed on the first four-case run. The delayed-collection
cases initially reached formal failure but their assertion compared a versioned
wire document directly with a dataclass. After using the existing execution codec,
both passed in 16.644 seconds. All four new cases pass without skips. This was a
test assertion correction, not a production change. Focused diff checks passed;
all owned supervisor, collection, checkpoint and command tasks finished.

Only the Windows factory supplies real Job/process evidence. These cases hold
collection after physical completion; they do not claim cancellation of a
physically running process, installed desktop shutdown or fixed-build G3. A/B's
separate streaming-model and in-flight tests remain separate evidence. No public
capability, production implementation, schema or distribution changed.

## Round 43: validation ledger with both execution factories

`tests/adapter_contracts/test_runtime_validation.py` consumes stable d52ca0a using
the same ProcessJournal, ValidationJournal and actual persisted approval workflow
for the controlled and Windows backends. The existing approved-process fixture
provides a private test interpreter and original dual-store waiting protocol.
No production factory or runtime branch was changed.

Three common scenarios run for each factory:

- Before start, the original request hash, reservation, exact argv and nonce match
  the persisted precapture. All registered evidence bytes close under their
  original hashes, sizes, Run ownership and restricted_raw classification.
  Successful tool/settlement replay preserves every compared durable row.
- Disposal uncertainty prevents the collector from reading the report. Original
  physical success and tree/writer stop facts remain distinct from effective
  unknown. Closing the backend afterward does not upgrade the stored result.
- An injected SQLite error after actual validation/process inserts rolls back the
  result transaction. A fresh owner is refused. After changing the test file, the
  original owner settles the retained evidence byte-for-byte without execution,
  collector finish, input capture or environment capture. Repeated settlement
  produces no additional durable facts.

The common assertions preserve running/not_run, Workspace claim and absent
formal result/run.finished. A's current validation rows remain inconclusive.
The Windows profile additionally proves one real unittest case and exact report
bytes. The controlled profile creates no process or report; simulated exit zero
retains REPORT_MISSING and absent counts. This explicit evidence difference does
not weaken their shared authorization, ownership, rollback or replay assertions.

```powershell
.venv/Scripts/python.exe -m unittest tests.adapter_contracts.test_runtime_validation -v
```

All six cases passed in 62.634 seconds without skips. Initially all reached a
new assertion that queried validation_status as a physical runs column. That
test-only assumption was corrected to use the existing RunService projection.
No production fix was required. All command sessions and test-owned processes
exited. No public wire format, capability, desktop build or installed lifecycle
changed. Current applicability, machine acceptance and fixed-build G3 remain
unverified by this suite.

## Round 47: validation workers at the maintenance boundary

Two new common assertions in `test_runtime_validation.py` consume A's stable
5ff792a lifecycle ingress and original supervisor update hold. Both factories
use the actual ProcessJournal/ValidationJournal, original approval graph and
checkpoint store, shared activity ledger and exact graph/model/tool owners.
The model owner refuses all provider I/O. No production code was changed.

The first case holds the actual `ValidationEvidenceCollector.finish` worker
with an explicit thread event after original process collection and successful
backend disposal. Tree/writer stop facts are already verified, but the call
remains started, there is no validation result and the Workspace claim remains.
Both an immediate quiescence query and the supervisor update hold refuse this
boundary. Cancelling a passive quiescence waiter leaves the original Gateway
task, collector and registered watcher alive. The test releases the event in a
finally block and waits for that exact execution to settle.

After collection and settlement, the same owners permit the ordered ingress,
watcher-update, business-store, artifact-store and checkpoint-store holds. The
test advances the injected original monotonic clock from two to five seconds
while the holds are live: the complete business SQL dump, all checkpoint/write
rows and every artifact filename/byte string stay identical. Store holds exit
before watcher release. Actual resume acknowledgement accounts five seconds
before returning, while the maintenance reason and outer ingress remain held.
The original watcher identity, running state, Workspace claim and inconclusive
validation record remain; no process or collector is run again on result reuse.

The second case supplies disposal uncertainty after process completion. Both
factories reject maintenance suspension before and after `backend.close()`;
neither the unknown result nor any compared durable row is upgraded. The
registered watcher remains active until explicit fixture teardown. This covers
the difference between a physically finished backend and a verified original
runtime owner, without inventing a later stop certificate.

Targeted verification:

```powershell
.venv/Scripts/python.exe -m unittest tests.adapter_contracts.test_runtime_validation.ControlledRuntimeValidationTests.test_postprocess_worker_blocks_capture_until_original_collection_finishes tests.adapter_contracts.test_runtime_validation.ControlledRuntimeValidationTests.test_unknown_disposal_refuses_capture_even_after_backend_close tests.adapter_contracts.test_runtime_validation.WindowsRuntimeValidationTests.test_postprocess_worker_blocks_capture_until_original_collection_finishes tests.adapter_contracts.test_runtime_validation.WindowsRuntimeValidationTests.test_unknown_disposal_refuses_capture_even_after_backend_close -v
```

All four cases passed on the first run in 40.025 seconds without skips. Scoped
whitespace validation passed. All test-owned tasks, workers, checkpoint stores,
temporary data and command sessions were closed. Only Windows runs a real test
process/report; the controlled backend preserves its missing-report limitation.

This supplies internal T16/T24 composition evidence. It is not an overall backup
capture/export, installed active desktop shutdown, public API, machine passed
decision or fixed-build G3 acceptance. A's concurrent native catalog version
publication was not edited or included in C's commit; no runtime was staged.

## Round 49: whole-runtime capture with original validation owners

The two Round 47 scenarios now consume A's stable `RuntimeCapture` from e7e8864,
B's original saver binding from 1aba49c and the process @2 catalog from 34c801f.
Their shared assertions still run unchanged across the controlled and Windows
factories. Existing direct supervisor-refusal checks remain; the manually
assembled successful store holds are replaced by the actual capture coordinator.
The test names below supersede the Round 47 command on the current checkout.

A thread barrier holds the real postprocess collector after physical process
completion and disposal. Capture refuses with CAPTURE_TOOL_BUSY before changing
health or entering the callback. The original execution is released and joined;
its single collection and inconclusive validation evidence are retained.

After settlement, the actual capture callback reads the complete business SQL
dump, checkpoint/write rows and artifact bytes while all original holds are live.
An event fixes that boundary before the passive caller is cancelled. The original
capture remains busy, business/artifact writes and external ingress are refused,
and all stored content remains identical after advancing the monotonic clock.
Releasing the callback permits the actual saver to copy its database. The copy
passes quick_check and matches every checkpoint/write row. RuntimeCapture.wait()
joins the original release; its watcher accounts five elapsed seconds before
return, the live proof expires, and replay never starts a process or collector.

Unknown disposal is a separate persistent refusal: CAPTURE_UNSETTLED_HISTORY
prevents the callback both before and after backend.close. All compared durable
facts and health stay unchanged; the unknown observation is not upgraded.

```powershell
.venv/Scripts/python.exe -m unittest tests.adapter_contracts.test_runtime_validation.ControlledRuntimeValidationTests.test_runtime_capture_waits_for_original_validation_collection tests.adapter_contracts.test_runtime_validation.WindowsRuntimeValidationTests.test_runtime_capture_waits_for_original_validation_collection tests.adapter_contracts.test_runtime_validation.ControlledRuntimeValidationTests.test_runtime_capture_preserves_unknown_disposal_after_backend_close tests.adapter_contracts.test_runtime_validation.WindowsRuntimeValidationTests.test_runtime_capture_preserves_unknown_disposal_after_backend_close -v
```

The final four cases passed in 37.617 seconds without skips. The initial run
(37.634 seconds) reached the successful capture assertions but failed temporary
directory cleanup because the test's sqlite3 connection context did not close
the copied database handle. It also expected the local-busy error for settled
unknown history. The test now explicitly closes the copy connection and checks
the documented persistent-history refusal. Both retained test directories were
inspected and removed after the process exited. No production fix was needed.

Scoped whitespace checks passed; all test tasks, workers, copied-store handles
and command sessions exited. Only Windows supplies a real test report. This is
internal whole-runtime freeze/retained-operation evidence, not an exporter,
artifact/manifest backup, restore/upgrade, installed active shutdown, current
validation applicability, public capability or fixed-build G3/G4 acceptance.
