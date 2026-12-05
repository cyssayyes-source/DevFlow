# Foreground process Gateway

Status: implementation and targeted real Windows checks complete; shared Gateway
56-test regression passed in454.717s with no skips. No commits by child.

Owned paths: migration0019, runtime/processes.py, native_process_catalog.py,
tests/runtime/test_processes.py, tests/integration/test_process_gateway.py and
narrow process extension hooks in runtime/tools.py. No public activation.

Required root-owned RunService integration:

- Add exact `process_tools: tuple[ToolRef, ...]` allowlist, independently of patch
  tools. Accept only reviewed native/non_replayable/cooperative definitions with
  required capability `process_execute`.
- Persist the selected list in immutable configuration `process_tools`.
- Use `rule_version='approved-process-v1'` when process tools are selected,
  `side_effects='approval_required'`, `network='unrestricted_local'` and
  `environment='minimal.v1'`. This policy explicitly provides no network or host
  filesystem isolation. Existing read and patch extensions need to accept that
  combined approved policy while retaining their exact authorization checks.
- The process manifest binds actual `environment_digest` from the injected
  backend. Approval policy_summary includes that exact digest and immutable spec
  digest; startup rechecks the backend digest. Thus an environment profile change
  invalidates the approval even though public ApprovalReview has no dedicated
  environment field.
- Root supplies the approved process ToolRef and exact execution backend when
  assembling a future runtime. No bootstrap/public capabilities are enabled here.

Planned constructor: `ProcessJournal(scheduler, runs, metadata, store, *, binding,
backend_factory)`. The factory receives the mandatory database-backed reservation
verifier and returns C's ExecutionBackend. It cannot be replaced by a permissive
verifier. The common Gateway remains owner of calls, outcomes and active slots.
ProcessJournal only records immutable spec/authorization/facts and owns backend
workspace disposal. Actual foreground execution is C's ForegroundProcessTool.

Constructor and Gateway hooks are implemented with this signature. Production
NativeProcessCatalog installs disabled native.execute_process v1, direct mode
only, at most60seconds and1MiB output. `stage_approval(human, display, identity,
call_id, request_id=...)` constructs the review with actual ApprovalDisplayService
and the exact spec/environment digests, then delegates to existing HumanWaitService.
Call results/active slot/events remain in the common tool_calls ledger. Process
facts and all output refs join the same final UoW as tool outcome/observation.

Machine acceptance/validation is intentionally not inferred from process exit 0.
That requires a separate authoritative input/environment/criterion evidence ledger.

Normal-import strict mypy initially exposed five C-owned errors: git.py:193 tuple
inference and tools/process.py:196-199 Optional observation narrowing. C fixed
them in b30c4e0. Nonincremental strict mypy for all three A process/Gateway
modules now passes. No ignore or C file edits in this unit.

First actual Windows approval/spec/reservation/stop/restart test passed (5.786s).
The following full seven-test run hit a shared migration gap: 0021_agent_context
exists but 0020 is absent, so initialization rejects non-contiguous versions.
No process test assertion failed in that attempt. Root please coordinate 0020;
this unit will rerun against the complete chain before delivery.

Root facade hook is implemented: Gateway `call_check(tx, doc, reserved)` receives
the verified preparation document including request/config/definition, after
existing checks before plan/reservation (False), during reserved claim (True),
and on successful adoption (False). The process backend's final pre-create and
pre-resume verifier also runs the reserved=True check. Only AdmissionDenied from
that DB-only verifier becomes adopted=False
on settlement; SQL/storage failures remain visible. Root production composition
must require this callback. No current authority is needed for result() reuse.
Process planned calls reused in a newly constructed journal cannot execute the
old backend workspace: PROCESS_PREPARATION_UNAVAILABLE settles as not_started.
Started/unknown calls never reprepare or replay; no general recovery offered.
Consumed denial and rebuilt-journal non-recreation each passed actual dual-store
tests in21.356s. The original journal remains responsible for close/disposal.

Latest verification: 12 process/schema/migration tests passed in71.109s, no
skips. Real Windows paths include exact approval consumption, committed specs,
tree stop/drain/dispose, stdout/stderr bounds, cancelled await drainage, unknown
disposal retaining active slot, artifact failure and SQL settlement failure
without replay. The migration test upgrades a populated real approved patch
database and verifies all original call/journal rows plus FK integrity unchanged.
The source check hook now has the clarified three-argument signature; its two
race tests passed after that adjustment (16.925s). Three-module nonincremental
strict typing now passes after C's own fixes.
Output-cap evidence is marked truncated while writers fully drain; exit0 remains
only command completion and never produces validation/criterion acceptance.

Root review note: the actual ToolCallVerifier currently calls original_group,
which uses tx._operation(). Its immutable mapping failure poisons the UoW; the
Gateway intentionally only handles an ordinary AdmissionDenied from fresh source
checks without touching tx._failed. Keep legitimate freshness rejection outside
any failure-marking context, or provide a distinct checked decision result. Do
not clear SQL failure state merely to commit physical facts. Current race test
uses a DB-only ordinary AdmissionDenied, which settles adopted=False correctly.

ToolCycle review: _close currently settles a process planned call without releasing
its local backend workspace. Added narrow safe API
`ProcessJournal.release_unstarted(identity, call_id)`. Call it OUTSIDE the write
UoW after committed denied/cancelled disposition, including idempotent closure
reentry and input_superseded paths. It verifies exact original identity,
status in denied/cancelled and reservation_id IS NULL using stored facts; then
releases only this journal's prepared workspace. It never prepares or starts and
refuses started/unknown/completed reserved calls. No claim or outcome changes.
If cleanup fails, retry the same API on the already committed closure. Root owns
tool_cycle.py changes; this agent did not edit the facade.
Final narrow cleanup checks passed: unknown cannot be released (10.109s), planned
denial cannot release before durable disposition and repeated post-denial cleanup
does not repeat backend disposal (8.240s). Final three-module strict mypy and
git diff --check passed. No running command sessions remain.

## Pre-plan ownership cleanup review fix

Independent review found a real pre-plan resource leak: source denial after
prepare left a local Windows execution workspace without a durable call row.
ProcessJournal now holds a separate planning lock across local plan adoption and
failed-publication cleanup. The exact workspace reference is released only after
a successful read proves no process_plans row owns it. A storage read failure
retains ownership, as do durable planned/started/unknown results. This lock is
separate from the execution-control lock to avoid reversing its DB lock order.

Both gateway.plan and execute's initial conflict path use this ownership rule.
Concurrent same-document execute preserves its active preparation; a competing
different preparation is cleaned. Reusing a previously discarded unpublished
document is explicitly rejected as PROCESS_PREPARATION_UNAVAILABLE.

Five initial real Windows regression checks passed in27.089s. Final expanded
process/schema/migration suite passed all20 tests in140.375s, without skips,
including active pre-plan duplicates and rollback cleanup. Five shared Gateway
read/patch regressions passed in47.659s, including real approval/write and unknown
no-replay paths. Strict mypy of tools/processes passed after the final lock
separation; diff whitespace checks passed. No live child processes or command
sessions remain. Root may independently review the fix and commit the0019 round.
