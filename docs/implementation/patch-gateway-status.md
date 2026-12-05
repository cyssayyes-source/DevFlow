# A3b approved patch journal, round 12

Implementation ready for root review. Own migration0015/runtime/patches.py and
two patch test files only. No commit and no production capability enabled yet.

Latest verification: root hooks now consumed, all 20 actual Windows /
dual-SQLite approval integration cases pass across focused runs, no skip.
Strict mypy for patches.py with normal imports passes after root/C typing fixes.
Populated upgrade/rollback and reconstructed Gateway unknown reuse also pass.
Hardening added latest-approval selection (including unconsumed revisions), SQL
consumed resume binding, file image/status constraints and distinct runtime
not-dispatched evidence. Public file events omit raw evidence IDs; originals stay
in the internal journal and final redacted Gateway projection remains authoritative.
Old-schema populated-upgrade fixture uncovered unconditional patch-table access
when InputService cancelled a read-only call; retire_patch_plan now checks original
operation first and avoids patch tables for read calls, preserving pre-0015 behavior.

The tests include actual nested Human graph consumption, success/restart reuse,
unconsumed/denied/expired/newer-revision approvals, revoked catalog, root replacement,
target conflict, pause+guidance, cancel/deadline after first write, direct input
cancellation journal disposition, missing before image, actual C post-read failure,
lost return/invalid result binding, create/delete/UTF-16 preservation and SQL guards.
Before-intent and post-write storage failures use real SQLite ABORT triggers;
both preserve the conservative slot and stop all remaining file writes. The
populated schema14 fixture includes current input_superseded business facts and
verifies rows/rowids/foreign keys/original trigger semantics/checksums after upgrade.

Root hooks are already integrated; the following sections preserve design/API
handoff history rather than outstanding requirements. Remaining composition limits
are full Run baseline/Git, undo, production catalog/review redaction installation,
source provenance and A6 reconciliation. Do not count this as full A3b/G2.

## Required root integration (before real write tests)

1. `RunService.prepare` currently rejects every non-read-only definition; its
   policy is fixed `readonly-v1`, `side_effects=unavailable`. Add an explicit
   composition-only supported native binding/policy option for reviewed patch
   definitions, requiring `workspace_write` and `verifiable_write`. Retain
   default readonly refusal and all old immutable Run snapshots. Suggested
   policy `approved-patch-v1`, `side_effects=approval_required`.
2. Keep one common Gateway lifecycle in tools.py. I propose a narrow extension
   object, injected optionally into ReadOnlyToolGateway, for exact patch binding:
   `prepare(identity, call_id, tool, arguments, based_input_seq,
   context_revision, source_ref) -> dict` returns a complete doc after actual
   preflight; gateway signs it using existing PreparedToolCall.
   `register_plan(tx, doc)` adds image refs/change_set/files in the same _plan
   transaction; call it after central tool_calls insert (staged bytes were
   published during prepare outside UoW).
   `require_approval(tx, doc)` executes before started reservation; it checks
   exact proposal/arguments/policy/call/revision and real consumed settled intent.
   `execute(doc, control, put) -> AdapterResult` runs synchronously in the common
   handler's drained worker. It owns per-file journal and real WindowsWorkspace
   WriteEvidenceGuard. All outcomes still pass C Executor and existing _finish.
   Expose `plan(prepared) -> ArtifactRecord` to save call+journal before staging
   HumanWaitService. Root supplies exact immutable patch binding/config to the
   extension. No second call table or public execution API.
3. Existing NativeReadBinding remains readonly. Patch binding is a separate
   immutable constructor in patches.py; default Gateway rejects patch without
   this extension. Root can install a new catalog definition after code is stable.

Migration0015 will rebuild tool_calls to extend only operation CHECK with
apply_patch; exact dependent hook/observation/invalidation rows and all triggers
must be retained. SQLite migrations run inside one FK-enabled transaction and
forbid PRAGMA, so child tables must be backed up/rebuilt inside that transaction,
then foreign_key_check verifies the final graph. Tests will upgrade a populated
0014 DB with terminal/planned/unknown calls and related facts; no writable_schema
or disabled FK escape hatch. Existing migration checksums stay unchanged.

Awaiting root agreement on narrow hooks; proceeding with immutable journal and
preflight code that does not depend on the common dispatcher refactor.

Concrete extension now exists: `PatchJournal(scheduler,runs,metadata,store,
binding=NativePatchBinding(tool_bytes,handler_key,implementation_digest))`.
`accepts(tool)`, `prepare` (keyword watermarks/source), `register_plan(tx,doc)`,
`require_approval(tx,doc)`, `execute(doc,control,put)` are implemented. Suggested
Gateway constructor `patch: PatchJournal | None = None` (TYPE_CHECKING import to
avoid circular module import); `plan(prepared)` invokes existing _plan with the
journal hook. PatchJournal.stage_approval(human,identity,call_id,request_id,review)
checks exact frozen review paths before calling actual HumanWaitService.

Fresh schema15 initialization passes. Full mypy following imports reports only
two C execution_v2 Any returns and missing unidiff stubs after my local type fix.
Root can request C precise casts and add types-unidiff pinned dependency (or C
provide accurate local stubs); no ignore/config loosening introduced here.

Migration populated-upgrade and failed-upgrade rollback tests both pass. Full
original call/observation/audit/invalidation rows and rowids retained, original
trigger semantics text matched ignoring whitespace, foreign_key_check clean.
Integration fixture will use `RunService(..., patch_tools=(tool,))` for trusted
exact ToolRef allowlist and `ReadOnlyToolGateway(..., patch=journal)` unless root
chooses another explicit signature. It creates an actual catalog definition and
verifier/effect/profile artifacts; no policy mutation in fixture SQL.

Actual integration test now ready at tests/integration/test_patch_gateway.py;
waiting on common hooks/RunService patch_tools constructor. Covers real nested
human consumption, two Windows writes, before image evidence, restart reuse,
changed target, unconsumed approval, pause+guidance mid-call, partial cancel,
post-write commit failure and stale-input invalidation. Journal fences health on
SQLite/artifact failure even when C executor catches it into unknown. Additional
prewrite failure/unknown identity regression follows once common paths run.

Integration points to retain: execute's storage exceptions fence health before
C catches handler failures. No open UoW spans artifact reads or Windows writes.
Patch coverage currently explicitly only target files (`repository_complete=false`,
`git=not_observed`); full Run baseline/Git observation needs the later supervised
Git composition, so don't advertise complete baseline/undo support. Undo request
is currently rejected with PATCH_REVERT_UNAVAILABLE instead of assuming inverse.

One additional lifecycle hook needed: pre-start denial/input invalidation must
settle planned change_set/files as not dispatched (A facts, no C result). Root's
InputService directly terminalizes tool_calls on guidance, so a later patch plan
cleanup path must see that cancellation and retain its original input_id. I can
provide `retire_not_started` on journal once root specifies where to invoke it;
do not leave a planned change set forever merely because call is terminal.

Implemented minimal function `retire_patch_plan(tx, call_id, *, now)` in
patches.py: after terminal tool_calls UPDATE in same UoW, it disposes planned
files/change_set using real not_started evidence or original input invalidation
FK, with frozen events. Root invoke after _finish status update for patch
not_started and after InputService's input-superseded call UPDATE. No I/O, fake
artifact or adapter output. This handles active patch journals; return immediately
for read calls/no change_set/already retired sets. Migration file_changes records
not_dispatched_input_id for this evidence type rather than manufacturing raw data.
