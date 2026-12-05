# A5a Human Wait Implementation

Owner: `/root/human_wait`. No commits from this agent.

## Root Coordinator Integration Required

Implementation will expose `HumanWaitService(scheduler, artifact_store)` with the
B `HumanRuntime` methods and these coordinator methods:

- `confirm_wait(identity, binding, evidence, segment_id)`: invoked after
  `scheduler.settle`, using real `driver.inspect_wait(binding)` and the exact
  settled segment. Entered waits publish pending; consumed waits confirm their
  original durable intent and release the slot; unentered settlement needs the
  node's durable unentered record plus the later stopped settled segment.
- `pending_intent(identity, binding) -> ResumeIntent`: returns the original
  immutable target/value, never allocates another intent.
- `reserve_resume(tx, identity, intent, expected, segment_id)`: root calls inside
  its graph reservation transaction, after normal current-epoch/control admission;
  validates original position, intent ownership/state and marks it dispatched.

GraphCoordinator now provides `resume(expected, segment_id, intent)`:
reserve a bounded resume segment, inspect exact expected position, invoke original
resume, inspect wait evidence, stop_and_drain, settle, then confirm_wait. Reconcile
already settled segments must repeat confirm_wait when business confirmation was
interrupted. No new resume ID or value on unknown graph outcome. Advance may also
end in a wait: inspect_wait after advance, drain/settle, confirm_wait before next
segment. `pending_bindings(identity)` excludes the pre-dispatch preparing stage;
it enumerates only dispatched entries or recorded unentered results.

Business decision changes waiting_approval to running without altering pause.
Decision is allowed while manually paused; dispatch remains blocked by pause or
stop. Preparing/entered stale approval keeps the slot until graph reconciliation.
Approvals are evidence only and do not enable A3b execution. Writable call ledger
does not exist yet; trusted staging binds a real Run-owned proposal/arguments
artifact and immutable call ID, but grants no execution reservation.

Questions remain A5b; this implementation explicitly rejects question requests.

## Implementation Available

`runtime/human.py` now implements the interfaces above. Staging API:
`stage_approval(identity, request_id=..., call_id=..., arguments_ref=ArtifactRef,
review=ApprovalReview, based_input_seq=..., context_revision=..., expires_at=None)`
returns a B `WaitRequest`. It binds actual registered arguments and publishes a
real immutable proposal artifact. Review is a trusted preflight producer input;
public callers cannot supply it. `decide(identity, binding, frozen_request,
idempotency_key=...)` returns validated frozen ApprovalResponse. `get` returns the
validated Approval DTO; preparing must not be displayed as user-decidable.

`reconcile_control(identity,binding)` persists current input/cancel/deadline
invalidation, retaining any original decision/intent. Intent `payload_ref` is its
immutable ID in `human_resume_intents`, whose JSON payload is durable in business
SQLite; it is not an artifact ID and is not exposed as raw content to desktop.

Current verification: 11 transaction tests + 6 real LangGraph/checkpoint tests
pass, including production GraphCoordinator automatic entry/consumption
confirmation and a deliberately interrupted business confirmation followed by
the same original resume request. The graph operation is not repeated. Unknown
resume recovery also uses real persisted consumption evidence and retains
recovering until the separate recovery policy reconciles the Run. The test
reservation helper now invokes production `scheduler.reserve` and its ledger
hook; it does not insert reservation rows itself. Integration uses actual graph
operations, inspection, stop_and_drain and scheduler settle. Unit tests use
synthetic graph values only to isolate transaction validation/races.

Validation command:
`.venv/Scripts/python.exe -m unittest tests.runtime.test_human tests.integration.test_human_wait -q`
ran 17 tests successfully. `runtime/human.py` also passes strict mypy.

The proposal binds schema-valid original native arguments and a registered
redacted review artifact tied to the same source (inline review is supported
for trusted producers). Tests use a complete valid create-file patch with a real
Run-owned argument artifact and review projection. No filesystem write or tool
execution occurs from approval alone.

`check_advance(tx,identity,expected)` now implements root's pre-reservation guard:
after a dispatched wait, the current stopped segment must have business
confirmation before another advance. First preparing boundary remains allowed.
The production coordinator regression verifies the failed-confirmation window
rejects a premature advance without allocating a segment or setting recovering.

## Remaining Work Outside This Agent

- A5b questions/answers and input batches remain separate.
- A3b must provide writable call/precondition/source guards and a fresh reservation;
  this approval implementation does not advertise those capabilities.
- A6 owns cancellation retirement/terminal barriers and epoch recovery. This
  ledger persists cancellation withdrawal and keeps the slot until proved safe;
  it does not silently advance a paused, stopping or recovering Run.
- Public API authorization/composition can call `decide` only after resolving the
  current Run identity and wait binding. No new HTTP route is added here.

Files are uncommitted for the parent to review and include by explicit path.
