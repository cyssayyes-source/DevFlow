# A5 input and human review, 2026-12-06

Review by `/root/human_input_review`, followed by root-authorized fixes 2 and 3.
No commit. Root independently owns finding 1 and its `_receive`/tool changes.
Reviewed migration0013, inputs/human/dispatch/scheduler and committed B recovery
`e6a86a6`. The original findings and reproduction evidence follow.

Root finding1 fix: received inputs atomically append invalidation and set each
unreserved old call to cancelled with explicit input_superseded business evidence.
No C output/artifact or fake tool.completed result is generated. input.received
causes snapshot refresh; ToolSummary shows superseded_by_input. Exact-call reuse
returns this cancellation, including the race during argument projection. The
28-tool/invalidation/observation suite plus one projection-race test pass. Reserved
calls still finish normally and are not invalidated. Native catalog version2
preserves the immutable previous version after the Gateway implementation change.

1. **P2: superseded unreserved calls remain live planned facts.**
   `runtime/inputs.py:105` only inserts `tool_call_input_invalidations`; it does
   not retire the unreserved `tool_calls` row or publish its cancellation.
   Real Windows Gateway reproduction: `_plan` an actual read, then receive
   guidance without dispatching the old call. Database and RunQueries snapshot
   both still say `planned`, with null reservation/result and one invalidation.
   `DesktopLifecycle._record_shutdown` also counts these rows as unresolved.
   The existing test masks the gap by calling `gateway.execute(prepared)` again,
   which eventually creates a `not_started` result; a correctly replanning graph
   need never dispatch that obsolete call. Design08 section5 requires cancellation
   in the input transaction. Persist a known never-started cancellation and reason
   atomically, retain the immutable input invalidation, and update exact-call reuse
   and projections without inventing an execution result. Test without re-execute.

2. **P2: committed answer receipts depend on a still-active execution claim.**
   `runtime/inputs.py:487` calls `_approval` before `find_receipt`. `_approval`
   invokes `_run`, which requires the original worker/epoch and Workspace claim.
   An accepted answer followed by released claim rejects the identical key/body
   with `WORKSPACE_CLAIM_REQUIRED` instead of returning its original InputResponse.
   Reproduced using the real pending-question fixture, committed answer and claim
   removal in a transaction. A normal terminal transition releases that claim;
   recovery ownership changes likewise invalidate the original identity. This
   prevents resolving a response-lost submission after the Run advances, contrary
   to design03 section4.1. Check the scoped receipt after stable Run/wait ownership
   validation but before current execution admission. The same ordering exists in
   `HumanWaitService.decide` and should be fixed consistently. Add terminal and
   ownership-change replays plus same-key/different-body conflict regressions.

3. **P2: input_sync accepts an older confirmed batch with current watermarks.**
   `runtime/inputs.py:293` verifies that the supplied batch equals *some* confirmed
   batch, without binding its `to_seq`, `context_revision` or execution epoch to
   the checked cursor/identity. Reproduced with actual LangGraph and dual SQLite:
   apply batch1 (to_seq1/revision1), then batch2 (to_seq2/revision2); call
   `require_confirmed_inputs(identity, {applied_input_seq:2,context_revision:2},
   asdict(batch1))`. It returns `ready`. This guard should reject inconsistent
   checkpoint state before downstream routing; require the batch to certify the
   exact current cursor and compatible identity. Cover old batch/new cursor and
   mismatched epoch, with the correct latest batch still returning ready.

## Verification

### Follow-up Fixes

`HumanWaitService._receipt_binding` checks stable Run/thread/graph configuration,
wait kind, wait ID and revision before receipt lookup. `decide` and `answer`
return exact prior responses before active execution identity/claim checks; new
requests still require their original admission. Same-key changed bodies still
conflict. Tests cover original receipts after epoch/worker changes, terminal claim
release and a health fault, plus wrong Run/thread/kind/revision rejection.

`require_confirmed_inputs` now validates the supplied InputBatch with B's actual
graph codec, compares its exact serialized registered batch and binds epoch,
to_seq and context_revision to the current identity/cursor. A real two-batch
LangGraph test rejects the old batch with the new cursor, altered epochs,
bool/float counters and extra fields; accepts the current tuple/list ID encoding;
and rejects a prior-epoch confirmed batch after an execution epoch change.

Strict mypy with normal imports for `runtime/human.py` and `runtime/inputs.py`
passes (2 source files). The full four-suite command below now passes **40 tests**,
no skips, including all three new tests. `git diff --check` passes. Root's concurrent
finding1 fix was present for the tool invalidation integration tests in this run.

Only the two production sections and three test files assigned by root were
changed, plus this status: shared `_receipt_binding`/`decide` in human.py,
`answer`/`require_confirmed_inputs` in inputs.py, tests/runtime/test_inputs.py,
tests/runtime/test_human.py and tests/integration/test_input_application.py.
No migration/schema or root-owned `_receive`/guidance edits. No running test
processes remain. Ready for root integration/commit.

### Original Review Evidence

`.venv/Scripts/python.exe -m unittest tests.runtime.test_inputs
tests.integration.test_input_application tests.runtime.test_human
tests.integration.test_human_wait -q`: **37 passed**, no skips. Three additional
ad hoc unittest-runner cases reproduced the findings above using real fixtures;
all cleanup ran through unittest. No repository test files were changed.

The first test attempt was blocked during database initialization by a transient
SQL syntax error in parallel in-progress migration0014. Its owner corrected it;
the complete rerun above passed. This is not an A5 finding.

No additional defect found in stopped direct-successor proof consumption,
immutable original entry retirement, receipt-node boundary, exact input apply
request/confirmation replay, question expiry transaction, or pause retention.
This does not establish A6 crash re-admission or terminal barriers; the integration
fixture explicitly supplies re-admission and root is still implementing them.
