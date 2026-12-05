# A5a Human Wait Implementation

## Round 10 Complete: human_inputs

Owned changes are ready for root review; no commit made. Files: migration 0013,
runtime/inputs.py, runtime/human.py, conversations/messages.py, new runtime and
integration input tests, and this status document. No B/C implementation, frozen
schema, scheduler, dispatch, existing migration, or release file was edited here.

Validation: existing 30 approval/real-HITL/message tests passed. Combined new plus
existing run executed 50 tests; 49 passed and one native Gateway assertion expected
an exception where the correct outcome was a durable not_started result. Corrected
that assertion to require no native handler call plus its persisted disposition.
The affected two native cases and strengthened real entry-crash regression then
passed (3 tests); the added forged-message/rollback case also passed. All newly
added cases have passed. Strict no-incremental mypy passes inputs.py, human.py,
messages.py with normal imports. Root should include these suites in its combined
round validation after the remaining shared changes settle.

Root integration boundaries:

- B graph_recovery_documents/port/schema are now runtime imports; include B's
  finalized files and the actual recovery schema package data before distribution.
- Existing root GraphCoordinator input hooks work in actual dual SQLite tests.
  The test crash recovery explicitly performs same-epoch re-admission only as a
  fixture step; A6 still owns production admission after recovery and epoch changes.
- A6 also owns safe terminal abandonment/not_applied and claim release. This
  ledger refuses late confirmation of terminal or abandoned batches and does
  not silently rebind an old prepared batch to a new execution epoch.
- No public routes or tool execution permissions were added. Trusted question
  staging does not itself validate a future AgentRuntime role-decision adoption;
  that caller must bind its actual adopted model decision before invoking it.

Recovery port now consumed: `HumanWaitService.retire_unentered(identity, proof,
segment_id) -> WaitEntry`, where proof is B's stopped
`UnenteredWaitProof` from graph_recovery.py. Migration 0013 appends immutable
human_entry_retirements and human_unentered_receipts. Original approval entry
columns remain unchanged. Inspection returns retired `withdrawn_unentered` only
at that exact proved parked position. Because B intentionally stops after
await_human before settle_unentered_wait, confirm_wait recognizes that exact
retired successor boundary, keeps the slot, and permits only the subsequent
receipt-node segment; final release still requires its durable receipt.
InputService.check_advance is implemented for root's new coordinator hook.
The actual killed-process entry window, real question resume and input batch
replay after interrupted confirmation all passed.

Both real graph paths passed. `tool_call_input_invalidations(call_id,input_id,
reason='superseded_by_input',recorded_at)` now records stale unreserved planned
calls in the same input transaction. It never changes started/reserved results or
invents a C adapter output. Root/native owner should make plan projection and
Gateway admission consume this cancellation fact; watermark admission already
rejects execution. A later Gateway not_started result can retain its genuine
artifact publication outside this transaction. I cannot edit tools.py ownership.

Background: B's real crash regression showed `WaitEvidence(status='unverified')`
does not prove the child checkpoint parent lineage, stored original WaitEntry,
absence of pending interrupt/resume writes, or that await_human is the next node.
The implemented retirement additionally consumes B's verified proof DTO and
checks the settled segment and absence of any original resume intent.

Implemented input coordinator contract:

- `InputService(scheduler, store, human)`.
- `prepare_application(identity, expected) -> InputBatch | None`: outside graph
  I/O, publish fixed payload and transactionally register one prepared batch.
- `reserve_application(tx, identity, batch, expected, segment_id)`: reservation
  hook verifies exact prepared batch, latest parked origin and no blocking wait.
- `confirm_application(identity, applied: AppliedInputs, segment_id)`: only after
  scheduler.settle with real drain; verifies the complete fixed batch and stopped
  resulting position, then updates business watermarks once. Replay returns the
  same confirmed batch without incrementing anything.
- `require_confirmed_inputs(identity, cursor, batch)` implements B runtime route.

Parent owns GraphCoordinator.apply_inputs and scheduler operation support.
An already-settled apply segment must replay confirmation only. Preparing a new
batch never expands an existing batch when more inputs arrive. Confirmation is
allowed during pause/cancelling, while new preparation/reservation still needs
normal control admission. Source input messages will be validated against the
real new run_input_entries ledger, not the immutable initial run_inputs table.

Round 10 implementation is now on disk: migration 0013, InputService, question
ledger via HumanWaitService.stage_question/answer and shared evidence protocol,
real input source guard. Strict mypy passes all three owned runtime/message files.
Root can implement the coordinator hooks above now. Segment `request` must use
`{"expected": loads(encode_graph_document(expected)),
"batch": loads(encode_graph_document(batch))}`; confirmation verifies both.
`confirm_application` currently returns None and is idempotent. Please retain the
actual AppliedInputs from driver.apply_inputs; position alone has no cursor proof.

Guidance API is `guidance(run_id, GuidanceRequest, idempotency_key=...)`, including
queued Runs without a graph owner. Question answer API is
`human.answer(identity,binding,AnswerCommand,idempotency_key=...)`.
Question expiry discovered by answer commits expiry and a 409 receipt before
raising AdmissionDenied; no answer/message/seq is committed in that path.
Input supersession retains an append-only fact and the Gateway's genuine later
not_started evidence; a database guard prevents such a call acquiring a future
reservation. No AgentRuntime plan ledger exists in this owned slice.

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

Questions are implemented by the Round 10 additions above.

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

- A5b question/answer and input application use cases are available above.
- A3b must provide writable call/precondition/source guards and a fresh reservation;
  this approval implementation does not advertise those capabilities.
- A6 owns cancellation retirement/terminal barriers and epoch recovery. This
  ledger persists cancellation withdrawal and keeps the slot until proved safe;
  it does not silently advance a paused, stopping or recovering Run.
- Public API authorization/composition can call `decide` only after resolving the
  current Run identity and wait binding. No new HTTP route is added here.

Files are uncommitted for the parent to review and include by explicit path.
