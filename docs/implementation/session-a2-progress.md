# A2 Progress: Tool Runtime And Validation

## Current Product Integration (2026-12-09)

### Unified Send Entry

Removed the retired local `Composer` and local workspace/chat creation routes.
The default surface now waits for the real workbench capability and displays
backend status instead of falling back to a permanently disabled Send button.
Existing local conversations and drafts remain readable through explicit local
history; storage bytes are preserved. `SessionComposer` is the sole task Send
surface and retains model, loop count, availability and original-receipt gates.

Production desktop build/contracts/types passed. The existing Single Send
browser consumer passed actual UI clicks, automatic metadata registration,
one send, unknown/reload/resolve, draft and session isolation, desktop/mobile.
The updated local-history browser consumer passed removal of legacy creation
and Send, unchanged historical drafts, settings and corrupt/unreadable storage.
Its first run failed because the test asserted a hidden resource panel before
opening it; after opening that panel explicitly the case passed. No real model
request or user task was submitted.

User-authorized named tools, index management, production telemetry and frozen
workspace unittest settings are merged into main by `3534236` / `6a59d86`.
The merge retains A1's stable successor work through `8fdee5c` and preserves
all unrelated dirty files; overlapping preparation hooks, native dialog work
and L worker bytes remain uncommitted. The exact165-path original/merged
manifest is under `C:/Users/24586/.codex/tmp/a2-main-merge-20261209`.

Main desktop production build and36 focused interface tests passed. A combined
main Python run had10passes and one startup deadline failure while staging
was active; the startup-only repeat passed26.612s with both original20s
startup limits unchanged. Candidate actual index Agent group passed55.471s;
required unittest SDK/mapping/approval/process/replay passed27.121s but retains
the truthful environment `inconclusive` limitation A-BUG-015. Server dedup is
closed as A-BUG-014; the original production credential binding exported one
retained usage correction, dropped its duplicate, closed, and the remote query
matched13observations/106tokens. L SDK/pacing source publication is still owned
by L, although the current shared working tree and local runtime preserve it.

Installed `logical_tools_agent` smoke passed17.664s, including real index and
workspace-validation clients and fully drained shutdown. Runtime staging passed
after raising only the build precompile timeout120s to600s (two focused tests
passed); the application startup gate remains20s. No Run was created.

Detailed scope, tests and remaining risks:
[product integration](session-a2-product-integration.md),
[validation execution](session-a2-frozen-validation-execution.md),
[server repair](langfuse-server-dedup.md),
[production telemetry](langfuse-production-wiring.md).

The earlier sections below retain the historical component handoffs and limits.

Date: 2026-12-07 (Asia/Shanghai).
Authority: [A parallel ownership](session-a-parallel-plan.md).

## A2-0 Complete / A2-1 Verified For Integration

A2 implements the tool business boundary. A1 retains normal configuration,
CLI/bootstrap, generation, graph/owner lifecycle, shared contracts, SQLite and
dependency publication. T retains actual tool/Registry/Executor/index engines.

The first increment binds T's existing `list_directory` to the original
ReadOnlyToolGateway prepare/plan/reserve/claim/result path. It uses actual native
Run confirmation, original BackendOwner and directory lease, business/checkpoint
SQLite, and Windows workspace handles. No scheduler, authorization ledger or
tool engine was duplicated. No model, network or paid request was used.

Code remains isolated in
`C:/Users/24586/.codex/worktrees/a2-observation/DevFlow`, branch
`codex/a2-observation-gateway`, based on `6e02cb0` / A62 `ed1c0e5`.
No candidate production file was copied into the shared checkout.
Stable implementation commit: `cd4a0ea` (15 explicitly selected A2 paths).

### Owned Paths

- Added `runtime/observation_bindings.py`, `observation_catalog.py`,
  `observation_gateway.py` under `backend/src/devflow/`.
- Added `tests/runtime/test_observation_catalog.py`,
  `tests/integration/test_observation_gateway.py`,
  `tests/integration/test_observation_migration.py` and the actual released-source
  fixture `tests/runtime/fixtures/native-catalog-a62.json`.
- Updated A2-owned `runtime/tools.py`, all three native catalog version constants,
  and their version/upgrade tests. No `test_observation_bindings.py` was needed;
  binding validation is covered by the observation catalog suite.
- A1 allocated `backend/migrations/0035_tool_observation.sql` for isolated A2
  implementation in [the allocation record](session-a1-a2-migration-allocation.md).
  A1 retains final migration review/publication.
- Shared delivery records are this file and `session-a2-handoff.md` only.

### Verified Behavior

The immutable binding pins exact ToolRef, definition/schema, profile and trusted
handler. Catalog installation is initially disabled and exactly repeatable.
The original Gateway owns every durable transaction, execution reservation,
worker and result. Per-Run cursor handlers are bounded, preserve the original
cursor key, and obtain fresh workspace/control guards on every call.

Capacity is reserved before plan under the original owner lock, after validating
the original graph identity. Stop cannot create a late slot; only verified
strict retirement frees it. Unknown results keep the original slot and claim,
and repeated execute never sends the original work again. Real source/config
corruption faults shared health; missing Run and foreign source are ordinary
refusals. Revoked definitions, native authorization and before-hook veto dispatch
nothing.

`0035` extends only the `tool_calls.operation` CHECK with `observe`. It atomically
rebuilds the 13 dependent ledger tables, retains rowids, indices, all 46 affected
triggers and foreign keys, and restores validation supersession references.
No PRAGMA/constraint bypass, user-data migration or shared-tree publication was
performed. Actual old reads/unknown claim, consumed patch approval/images,
process disposal and validation capture/supersession survived upgrade. Injected
failure after reconstruction rolled back schema, rows and migration history.

### Verification

- Final observation Gateway: all 13 distinct cases passed. First run was 12 pass
  plus one test-helper name collision in 47.377s; the corrected pagination and
  stop case passed together with the three migration cases in 39.295s.
- Migration cases compare all tables including rowids, exact complete schema
  except the operation CHECK, original history, FK/integrity checks, immutable
  triggers and exact result reuse. The second already-completed validation
  record's self-reference chain is not a separate runtime scenario in this
  increment; the actual new-request-to-old-record supersession path is covered.
- Observation catalog (3), released-source catalog upgrade (3) and current read
  version case passed in the final 26.998s command. That command also named one
  nonexistent patch test class; its corrected single case passed in 2.799s.
- Original three-read Gateway plus key patch/process controls passed earlier:
  11 tests in 140.792s. Final migration fixtures again exercised actual original
  reads, approved writes and approved process/validation execution.
- Four production modules passed strict normal-import, nonincremental mypy.
- Independent final static review found no remaining concrete defect. Earlier
  capacity, source classification and false graph identity findings were fixed
  and covered. No B85 independent review is claimed.

The catalog upgrade fixture now embeds gzip/base64 original A62 source bytes
with SHA-256 and full commit provenance, so tests do not require historical Git
objects in a shallow CI checkout. Its final three cases passed in 24.847s.
New production files were formatted to the existing Windows CRLF checkout
convention; the observation catalog's final three cases then passed in 8.477s.
Implementation digests use actual package bytes, so the handoff records the
tested Windows package digest rather than treating artifact references as
portable across stores or differing package bytes.

### Next Boundary

See [A2 handoff](session-a2-handoff.md) for constructors, versions, lifecycle and
A1 consumption gates. A2-1 verifies the internal real Gateway; normal desktop
bootstrap, combined catalog/profile selection and generic Agent progress
consumption remain A1 integration work. Existing A63 read@5 profiles stay on
their original sources until an explicit upgrade.

A2's remaining queue is unchanged: write/edit through the existing journal;
managed process/Git/grep owners; machine-validation applicability; explicit
index jobs and managed resources. This increment does not complete G3/G4.

## A2-2 In Progress

Next branch: `codex/a2-text-write-journal`, based on stable `cd4a0ea`.
Reserved additions: `runtime/text_patch_catalog.py` under backend/src/devflow,
`tests/integration/test_text_write_gateway.py` and optional
focused binding/catalog tests in the existing A2 patch suites. Implementation
extends A2-owned `patches.py`/`native_patch_catalog.py` and the original Gateway's
binding collision checks only as needed; no shared A1 production path is edited.

T's `TextWritePreflight` returns the existing `PreparedPatch`, so writes use
the original internal `apply_patch` journal operation with separately fixed
`patch_operation=write_file/edit_file` and exact named ToolRef/original arguments.
This is an explicit journal-class mapping, not substitution of an old ToolRef
or an ad hoc diff. Manifest, approval, match-count profile and history must retain
that named provenance. Source-digest changes require explicit catalog versions
and compatibility evidence before integration; A2-1 remains separately available.

B86 `1542064` is received dependency evidence for B85 candidate pause/continue
and guidance semantics. A2 has not independently reviewed it and does not select
that graph in production. It does not prove FrozenRunProfile/bootstrap/G3.

Actual dispatch is blocked by v2 ApprovalReview's alias to the frozen v1
six-tool name enum. The first six actual fixtures produce one refusal pass and
five pre-write contract errors in 26.597s. No validator mock or name alias is
used. Exact A1 contract/producers/test proposal is in
[the text approval dependency](session-a2-text-approval-contract.md).

User steering questions the six-name freeze. The proposal now removes that
current-interface enum in favor of bounded generic identity/version and original
ToolRef/catalog/schema authority. A second actual gate exists in A1-owned
`human.py:stage_approval`'s legacy argument validator, so deleting only the enum
is insufficient. Historical v1 evidence remains readable. No approval to edit
A1 shared paths or send this new coordination request has been inferred.

Independent preparation: 3 catalog cases and 2 original patch approval/write
cases passed in 16.402s; 3 existing-catalog upgrade cases and the actual new
directory observation regression passed in 19.408s. Three changed production
modules passed strict normal-import nonincremental mypy; static review found no
new concrete defect. The six named Gateway cases remain blocked by real shared
approval validation. Candidate files remain uncommitted and isolated.

### Direct Internal Validation And Bug Ownership

The user's later instruction explicitly authorizes A2 to implement the narrow
internal approval argument check instead of waiting for A1 to edit the old
six-name validator. This supersedes the earlier no-shared-path-edit statement
for this candidate's `runtime/human.py` integration only. The isolated candidate
adds `runtime/approval_arguments.py`, `contracts/schemas/approval-v2/approval.schema.json`,
its additive component baseline and `contracts/tests/test_approval_v2.py`.
Published v1/v2 API schemas and their historical baselines are not rewritten.

Actual named write/create and edit/BOM/CRLF, unconsumed approval, dirty-file
refusal and post-write unknown/no-replay cases now pass. Twelve old Human wait
cases pass. The first combined 21-case run took 92.243s with one new negative
test expectation failure: display/source mismatch correctly preceded the
expected call mismatch. The test now uses its own matching classified display;
the two updated negative/precondition cases passed. Contract check against
`cd4a0ea` passed 161 tests, 29 schemas and 8 baselines in 4.068s. Strict normal-import,
nonincremental mypy passed all five changed runtime modules.

New source-compatibility evidence uses original `cd4a0ea2333feaedab6a74cefc2f7283abdf3b4d`
Windows checkout bytes, encoded/hash-verified in
`tests/runtime/fixtures/native-catalog-a2-1.json`. Read6->7, patch4->5,
process3->4 and observation1->2 preserve earlier exact refs and availability;
the associated tests are in progress. This supplements the A62 source fixture.

The user then assigned all future bug fixes to the `bug修复` chat
(`01a25046-06f5-7410-9ea1-7eec45260b20`). A2 retains feature implementation,
reproduction and acceptance. Confirmed defects are handed to that chat with
specific files and evidence; A2 does not patch them concurrently.

One candidate compatibility defect has been handed over: old legitimate
`native.test_patch@1` uses an explicit PatchJournal binding with the `apply_patch@1`
review, which the new exact-name heuristic rejects. The original two patch
cases failed before write in a 4-case/12.920s run; both new negative cases
passed. `runtime/approval_arguments.py` in the isolated checkout is temporarily
owned exclusively by the bug-fix chat until its fix is delivered. No A2
production source is copied to main or represented as ready before this clears.

B88's separately reported control/observation defect has already been handed
over by B; do not duplicate its repair or count B88 as proof it is fixed.

### A2-2 Stable Delivery

Stable isolated commit: `f71a24d` on `codex/a2-text-write-journal`, directly after
`cd4a0ea`. Exactly 18 candidate paths were committed; the isolated worktree is
clean. Shared handoff-only commit `8d947d7` recorded the earlier intermediate
status; this section supersedes that candidate status. Main production sources
were not copied or merged, and no push was performed.

The bug-fix chat repaired the historical generic patch alias in
`approval_arguments.py`, retaining exact Run/catalog/ref/schema checks and
explicit named text-write refusal. It also calibrated the observation upgrade
test to the actual binding document and unchanged T v1 input schema. Its two
original patch regression tests and the observation1->2 test passed; the latter
took 8.902s. A2 consumes those repairs and does not claim their implementation.

Final affected-path acceptance:

- All 9 real text Gateway cases passed in 114.383s after the repair, no skip:
  original native confirmation/BackendOwner/lease, real SQLite/Windows,
  approval consumption before write, create/edit exact images, BOM/CRLF/matches,
  wrong/unconsumed refusal, revocation/replay/race, dirty files and post-write
  unknown/no replay/claim retention.
- Original installed native patch and real Windows foreground process
  approval/reservation/stopped-tree/restart reuse: 2 passed, 18.153s.
- Read/patch/observation catalog registration/restart/refusal: 13 passed,
  101.212s. A2-1 read6->7/patch4->5/process3->4 and three text catalog cases
  passed in the earlier 7-case run; its sole observation test-only error was
  then repaired/passed by the bug-fix chat.
- Contract full check against `cd4a0ea`: 161 passed, 4.068s, 29 schemas,
  8 baselines including additive `approval-v2`; historical baselines untouched.
- Strict normal-import/nonincremental mypy: five runtime modules passed;
  repaired approval module passed again. `git diff --check` passed.

The component schema is internal-ready. Normal named Agent/desktop selection
still requires A1's approval producer and explicitly versioned public
snapshot/response consumers from the handoff. This does not reopen old Runs or
switch any B graph candidate. Subsequent defects remain assigned to `bug修复`.

### Managed Resource Interface Inventory

B asked whether A2 already has managed-resource transactions/receipts. Source
inspection confirms it does not: the stable ProcessJournal is foreground-only;
T supplies the original ManagedProcessRef/ProcessStartedResult and an ordinary
ManagedProcessLedger consumer port. The bounded shared response is
`session-a2-managed-resource-boundary.md`. It supports an independent disabled
B resource graph candidate without defining another A-side graph protocol.
Every management operation retains its original identity/receipt, rechecks A
decisions, and can leave the gate only after A's committed settlement and C's
original stopped-tree/writer evidence. Unknown retains the gate and ownership.
No production files, new migration, graph selection or extra tests changed.

### B88 Observation Pause Repair

The user authorized A2 to collaborate on repairs. The bugfix chat released
`runtime/agent_ledger.py`, `tests/agent/test_tool_control_driver.py`, focused
observation tests, and only `ToolCycleService.progress_check` to A2. A65 files
remain with their recorded writer. The exact release, original failure and
repair are in [the B88 record](bugfix-observation-pause.md).

A new real Gateway test reproduced `RUN_PAUSED` after complete group
verification (38.027s). Completed observation accounting now retains original
identity/authorization/claim/health/deadline/budget/source/adoption checks while
avoiding fresh-action pause admission. Its original-group verifier retains
candidate/retirement/mapping/result provenance. New action admission is unchanged.
The repaired narrow case passed in 48.843s; the actual retained RunDriver early
pause case passed in 181.541s with one patch, one observation, settled graph
segments and original-owner cancellation. Two-module strict passed; all three
focused forged-result/unknown/revocation regressions passed in 113.301s. All
test command sessions ended. No legacy SDK matrix or paid request was repeated.

The user's latest routing rule supersedes earlier blanket bug-chat handoffs:
fix simple bugs directly; write complex bugs to `bug-list-a1-a2.md`, and do not
send future defects directly to the bugfix chat. After this repair, A2 continues
sharing A1's remaining work in its tool/validation ownership. A1 currently owns
the A65 retry integration; A2 is inspecting the existing validation journal's
missing applicability consumer without touching A65 or production bootstrap.

### A2 Validation Applicability Consumer

After B88 stable repair `34fce81`, the user asked A2 to continue sharing A1's
remaining work. A2 registered and implemented the independent
`runtime/validation_applicability.py` and its actual integration tests. The
read-only service consumes original validation request/capture/result and raw
artifact closure, validates the original report and samples the original scope
with C's existing collectors. It separates observed test outcome from current
applicability and retains all prior uncertainty, changed requirements/inputs,
explicit pending rerun and concurrent-state reasons. It never executes tests,
changes historical results, grants Agent acceptance or releases claims.

Four actual Windows/SQLite/Human/Gateway cases passed in 103.001s; initial
success passed in 26.541s. The earlier 95.893s four-case run had three passes and
one test-only fixed approval-key conflict before a second execution. The final
rerun case tests actual pending registration, not fabricated completed history.
Final skip/source-state checks passed in 51.992s; all five new cases passed in
the scoped runs without skips, and final strict typing passed. All commands ended.
Exact constructor, bounds, failure history and A1 consumers are in
[the applicability handoff](session-a2-validation-applicability.md).

This remains a single-scope current observation. Aggregate required validation,
trusted expected child environment, Agent acceptance/finalization and public
projection remain explicit A1/A2 integration work. The existing collector's
parent/child mismatch is preserved, so it cannot be mistaken for production
machine passed. No schema, catalog source version, dependencies or A65 files
changed. A2's stable named-tool candidate is still isolated and not merged.

### A2 Required Validation Scopes

The user's next request to continue sharing A1 work is implemented in the new
`runtime/validation_requirements.py` and its owned policy/integration tests.
The service aggregates complete trusted ValidationRequest templates through
the original applicability reader. Full specifications, explicit supersession,
current requirements and whole-query Run/history checks determine the result;
one passed scope cannot cover another missing/different required scope.
Immutable per-scope provenance and unresolved IDs make the public query and
formal acceptance consumers smaller without moving their A1 ownership.

All 12 new cases passed in 77.140s without skips: seven policy cases and five
actual Windows/SQLite/Gateway cases. Strict normal-import/nonincremental mypy
passed. No existing production source, schema, catalog version or old profile
changed. The positive aggregate policy tests use synthetic observations; real
machine evidence retains the original environment uncertainty and remains
inconclusive. No repeated long matrix or paid request was needed. Construction,
limits and remaining integration are in
[the required-scopes handoff](session-a2-validation-requirements.md).

### A1 Stage Notifications And Next Shared Increment

The user explicitly authorized stage notifications to A1. A2 sent the stable
`281e2a8` delivery and precise acceptance limits to A1, then inspected A1's
current send-to-start/loop-only work. A2 identified five owned tool/journal
deadline consumers and offered to implement them against A1's shared explicit
policy/helper. The source/digest/version collisions with isolated `f71a24d`
and the original targeted compatibility tests are recorded in the handoff.
No production code or tests changed during this read-only dependency inventory;
A1 owns the common policy/schema and must fix that interface before A2 wires it.

### A2 Loop-Only Tool Integration

A1 released the stable A85-A88 helper/creation boundary and reserved
read8/patch6/process5. A2 created `codex/a2-loop-only-tools` from `f7bc5fb`,
independently of the unmerged `f71a24d` named-tool candidate. The five owned
Gateway/patch/process readers now use the original `read_run_limits`. Legacy
deadline bytes remain exact; loop-only invocations receive only the original
tool definition's technical timeout and never populate the Run deadline or
budget. Invalid persisted limit projections fault the shared health gate and
retain unsettled ownership. The helper's source joins all three catalog digests.

The actual creation/SQLite/Windows consumer tests passed: eight initial new
cases in 135.266s, three additional boundaries in 35.988s, 17 catalog/legacy
regressions in 137.191s and three main-version catalog transitions in 30.199s.
All 31 distinct cases passed without skips; six-module strict nonincremental
mypy and scoped diff checks passed. Initial fixture failures (26.544s) were a
wrong model table name and an example Run identity in deterministic graph
decisions; only the fixture was corrected. No SDK/paid request was made.

The stable candidate retains default-disabled installation and exact original
ToolRefs. Production profile/Owner/CLI selection stays with A1. The real Human
approval graph uses deterministic model fixtures, so this narrow increment
does not claim a complete Agent tool chain or consumed-model-loop completion.
Source hashes, construction and follow-on assembly boundaries are in
[the dedicated handoff](session-a2-loop-only-tools.md). All commands ended;
only A2's candidate paths are committed, with the shared workspace untouched.
