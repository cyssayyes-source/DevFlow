# A2 Handoff: Tool Runtime And Validation

## Current Main Delivery (2026-12-09)

`3534236` is the product integration commit, merged with stable A1 main in
`6a59d86`. Named Gateway tools, exact native approval, local index management
and build/query, original production telemetry binding, workspace frozen
unittest configuration/execution/finalizer are assembled. Current independent
read/patch/process versions are12/10/9; combined versions13/11/10 avoid all
previous published/reserved definitions. Observation3, text2, index1 and
combined catalog2/3 remain explicit. No old Run or profile silently migrates.

Main keeps original dirty preparation/ledger/storage/frontend/L changes. A2
did not commit their hunks. The tested source tree can use L's queue receipt
and pacing support, but a clean checkout still requires L's source publication.
Real frozen unittest currently reports `inconclusive` when child/backend
environments differ; A-BUG-015 records the required cross-owner applicability
work. This is not machine-passed or complete formal acceptance. The remote
usage duplicate read is fixed and original production replay was accepted.

See [current product evidence](session-a2-product-integration.md) and
[progress](session-a2-progress.md). Historical entries below describe their
original rounds, not the current main merge status.

Installed normal-mode smoke:17.664s, original20s startup gate, real index and
workspace-validation clients, unconfigured policy, zero active Runs/pending
drain at exit, clients retired. The installed runtime includes the preserved
shared dirty sources. Build precompile alone now permits600s for the expanded
locked dependencies; staging and two compile helper tests passed.

Date: 2026-12-07 (Asia/Shanghai).
Status: A2-1 verified candidate, awaiting A1 review and explicit integration.
Ownership: [A parallel plan](session-a-parallel-plan.md).
Evidence and exact scope: [A2 progress](session-a2-progress.md).

Candidate branch: `codex/a2-observation-gateway`.
Stable code commit: `cd4a0ea` (15 A2 files, including allocated 0035).
Checkout: `C:/Users/24586/.codex/worktrees/a2-observation/DevFlow`.
No merge, push, shared production copy or user-data migration has occurred.

## Composition

```python
installed = NativeObservationCatalog(database, store).install(created_at=now)
observations = ObservationGateway(scheduler, runs, metadata, store,
    bindings=installed.bindings, workspace_factory=workspace_factory)
gateway = ReadOnlyToolGateway(scheduler, runs, metadata, store, bindings=(),
    observations=observations, workspace_factory=workspace_factory)
```

Imports are from `runtime.observation_catalog`, `runtime.observation_gateway`
and `runtime.tools`. `metadata` is the catalog manager's `metadata`; use exactly
the same scheduler, RunService, metadata reader, artifact store and workspace
factory for both Gateway components. Existing `call_check`, hooks, patch and
process parameters retain their meaning. The observation binding cannot overlap
any legacy/patch/process binding. Production must retain the original
ToolCallVerifier and original model group; the internal fixture does not grant
an alternative model execution path.

`ObservationBinding` is an immutable exact ToolRef/definition plus profile,
scope/item-limit/integer-field policies and a trusted synchronous handler
factory. `DirectoryObservation` delegates to T's `DirectorySearchTools`.
Handlers receive workspace/control capabilities, never business stores. They
must finish all original work before return/raise and cannot detach I/O.

## Catalog And Compatibility

| Catalog | Previous | Candidate |
| --- | --- | --- |
| Native read | 5 | 6 |
| Native patch | 3 | 4 |
| Native process | 2 | 3 |
| `devflow_native_observations` | absent | 1 |

Observation tool: `native.list_directory`, version 1,
handler `devflow_observe_list_directory_v1`, profile `directory-depth-v1`.
Implementation digest of the tested Windows CRLF package:
`d2306800b12075e3e10378f90cd3f17678edab4f7126979a9e8191e7244d36ad`.
The existing digest policy hashes actual package bytes; a different source
packaging/line-ending transform changes this digest and must not replace an
already installed same-version definition. New sources match the existing
Windows checkout convention. Migration SQL remains LF per `.gitattributes`.

Consume `installed.tools["native.list_directory"]`, `installed.bindings` and
`installed.snapshot` as exact installation-local references. Artifact identities
belong to that store; do not construct a ToolRef from name/version or copy refs
from another test store. The original T input schema is unchanged, and the
runtime output envelope is `{data, error_code}`. Definition/profile/source
digests pin depth 64, scan 10000, case sensitivity, hidden entries and guard-only
exclusions. Availability starts disabled; catalog install never authorizes a Run.

All three existing catalogs include `runtime/tools.py` in their digests, so this
optional hook requires explicit versions, not old-source hash substitution.
Actual A62-source tests retain all old definitions, artifacts and availability,
resolve old metadata, reject old/new mixing and refuse unsupported old execution
bindings before Run access. This is historical read compatibility, not permission
to resume an old Run on new implementation bytes.

The observation catalog has its own owner. The accepted internal Run deliberately
uses its single-tool snapshot. Combining owners into a desktop profile is not an
implicit union and is not implemented by this increment. A1 must select explicit
reviewed catalog/profile composition before exposing the new tool. A63's current
read@5 profiles and sources remain untouched in the shared checkout.

## Migration And Lifetime

A1 allocated `0035_tool_observation.sql` in
[the migration allocation](session-a1-a2-migration-allocation.md). Only the
operation CHECK changes semantically. The original migration runner owns the
atomic transaction and keeps foreign keys enabled throughout. Its 13-table
dependency reconstruction preserves old rowids, schema objects and results;
validation reverse links are copied, cleared within the transaction and restored
before the original triggers are recreated. No migration-runner changes exist.

Requests retain exact original ToolRef/arguments/source/basis and add
`operation="observe"`, `observation_profile="directory-depth-v1"`.
The original Gateway exclusively plans, reserves, claims, executes, registers
artifacts and finishes. T runs inside its original retained worker after claim.
Success/replay, native revocation, hook veto, unknown and repeated cancellation
have actual SQLite/Windows evidence.

Observer instances are keyed by original GraphIdentity and exact binding, with
1024 bounded entries. Preflight verifies graph identity and reserves capacity
under the original Gateway owner lock; it does not invoke the handler. Factory
construction happens only after claim. Per-call authority replaces earlier
workspace/guard/control values while preserving T's instance cursor key.

Retain this component with its original Gateway. Ordinary idle/quiescence does
not discard cursors. `signal_stop(identity)` followed by verified
`drain_run(identity)` retires its cache; unknown/unsettled work cannot retire or
release the original claim. Source SQL/artifact/config corruption broadcasts
shared storage fault. Missing Run, foreign reference, ordinary schema refusal
and capacity rejection do not close unrelated Runs.

## A1 Consumption Gates

1. Review/publish 0035 and select an explicit catalog/profile upgrade window.
   Do not install read@6/patch@4/process@3 under persisted old references.
2. Construct `ObservationGateway` beside the original Gateway and inject its
   optional `observations` argument with identical dependencies. Keep original
   execution owner, verifier, capture and stop/drain ownership.
3. `runtime/tool_cycle.py:_semantic_result` still rejects `observe` with
   `AGENT_TOOL_PROGRESS_UNSUPPORTED`. `_semantic_action` and result normalization
   only strip cursor authentication for `list_files`. Before Agent enablement,
   A1 must add a generic exact-binding/profile progress consumer at these two
   existing methods. It must consume the original `_body` material/current
   authority checks, normalize T's `cursor`/`next_cursor` facts consistently,
   retain coverage/profile/inventory evidence and preserve ordinary error facts.
   No per-tool-name graph branch or guessed callback is supplied by this release.
4. Keep this as an internal Gateway increment until the preceding generic
   consumer and production bootstrap are validated. B85's graph candidate is a
   separate explicit version decision; this increment does not switch graphs.

## Reproduction

From the isolated checkout, use the existing environment with its source path:

```powershell
$env:PYTHONPATH='C:\Users\24586\.codex\worktrees\a2-observation\DevFlow\backend\src'
& 'D:\Desktop\python_learn\DevFlow\.venv\Scripts\python.exe' -m unittest tests.integration.test_observation_gateway tests.integration.test_observation_migration -v
& 'D:\Desktop\python_learn\DevFlow\.venv\Scripts\python.exe' -m unittest tests.runtime.test_observation_catalog tests.runtime.test_native_catalog_upgrade -v
& 'D:\Desktop\python_learn\DevFlow\.venv\Scripts\python.exe' -m mypy --strict --follow-imports=normal --no-incremental backend/src/devflow/runtime/observation_bindings.py backend/src/devflow/runtime/observation_catalog.py backend/src/devflow/runtime/observation_gateway.py backend/src/devflow/runtime/tools.py
```

These are reproduction commands, not a request to repeat already passed long
matrices. See progress for grouped final evidence and corrected test-only errors.
No model/SDK/paid request, installed desktop acceptance or G3/G4 completion is
claimed. Remaining A2 queue: write/edit journal, process/Git/grep retained owners,
validation applicability, explicit index jobs and managed resources.

## A2-2 Candidate Update (Not Yet Stable)

Branch `codex/a2-text-write-journal` remains isolated in the same checkout,
based on `cd4a0ea`. Do not integrate or expose its named tools yet.
See [text approval integration](session-a2-text-approval-contract.md) for the
exact user-authorized internal Human/schema extension and A1 consumers.

The named write/edit original Gateway path has passed actual approval
consumption, Windows mutation/images, BOM/CRLF/match counts, unconsumed refusal,
dirty-file refusal and post-write unknown/no-replay/claim retention. Twelve
legacy Human wait cases passed. Internal exact-name/version/call/arguments
negative checks, revocation/replay and revocation between external preparation
and transactional commit passed. Contract check against `cd4a0ea` passed
161 cases and all historical baselines; strict five-module mypy passed.
Real installed native patch write and real foreground Windows process
approval/reservation/stop/restart reuse passed together (2 cases, 18.153s).

The new A2-1 original-source fixture supplements A62 evidence. Read6->7,
patch4->5 and process3->4 compatibility tests passed; the new observation1->2
case reached a test-only nonexistent ObservationBinding attribute and is handed
over for calibration, not counted as passed. Three text-catalog cases passed.

User instruction: all subsequent defect repairs belong to the `bug修复` chat
(`01a25046-06f5-7410-9ea1-7eec45260b20`). A2 keeps new feature work and acceptance.
That chat temporarily owns only these two isolated candidate paths:

- `backend/src/devflow/runtime/approval_arguments.py`: original trusted
  `native.test_patch@1` explicit `apply_patch@1` review compatibility.
- `tests/runtime/test_native_catalog_upgrade.py`: observation binding test
  reads implementation_digest through its actual document API.

Both defects have exact reproductions and no A2 command is running against
those paths during repair. Stable commit and final checks are pending their
delivery. Do not copy the candidate to main or silently switch any old Run.
No normal desktop/Agent enablement, graph switch or G3 completion is claimed.

## A2-2 Stable Increment

The preceding candidate status is superseded by isolated commit `f71a24d`
(`codex/a2-text-write-journal`, base `cd4a0ea`). The checkout is clean, production
main is not merged, and nothing is pushed. The bug-fix chat's original generic
patch compatibility repair and observation-test calibration are included;
A2 did not repair them concurrently. Final 9 real named Gateway cases passed
in 114.383s, 12 old Human cases passed, 2 production patch/process cases passed,
13 catalog cases passed, 161 contract cases and strict typing passed. Exact
earlier failures and scoped reruns remain in the progress record.

### Construction And Provenance

`NativeTextPatchCatalog(database, store).install(created_at=...)` returns
`.snapshot`, `.tools` keyed by `write_file`/`edit_file`, and `.bindings`.
Owner is `devflow_native_text_patch`, catalog/tools version 1, initially disabled.
Use the original scheduler/runs/metadata/store with
`PatchJournal(..., binding=installed.bindings[0], additional_bindings=installed.bindings[1:])`,
then inject that journal into the original Gateway's `patch=`.
Default `.binding` and construction with no additions stay compatible.
RunService must explicitly allow the exact named refs as `patch_tools`; the
catalog registration does not enable or authorize execution.

T's TextWritePreflight supplies original PreparedPatch images. Persisted ToolRef
and input arguments are unchanged; journal `operation=apply_patch` is the
existing journal class, with explicit `patch_operation=write_file/edit_file`,
`patch_profile=exact-text-images-v1` and manifest preflight provenance. Effective
edit match count, including default one, is fixed. Existing reservation/claim,
consumed approval, file ledger, guarded writer and unknown refusal remain.

The new internal `ApprovalArguments` validates original call/ref/catalog input
schema and repeats current committed authority checks in the same business
transaction. It introduces no execution or scheduler entry. Historical empty
tool-catalog review-only callers keep their legacy argument reader; named tools
need their durable original call. The additive component is
`approval-v2/approval.schema.json` (`ApprovalReview`, `Approval`, `ApprovalResponse`),
with its own baseline. Published v1/v2 API files are unchanged.

Source-bound versions are now read7, patch5, process4 and observation2. The
original A62 fixture and new actual A2-1 Windows-source fixture prove retention
of historical refs, metadata and availability; previous bindings cannot execute
new bytes. New refs start disabled. Separate catalog owners are not unioned by
this increment. No SQL migration or new dependency is introduced by A2-2.

### Remaining A1 Consumers

- Consume the A2-1 observation progress/cursor integration above.
- In the original approval producer, use
  `PatchJournal.approval_details(original_request)` for the named operation and
  exact paths; preserve original classified display/hash/basis/expiry.
- Publish an explicit current public snapshot/approval-response reader consuming
  `approval-v2` before normal desktop/Agent named-tool activation. Merely using
  the internal schema does not update old OpenAPI/RunSnapshot/renderer readers.
- Select exact catalog/profile versions deliberately, retain native confirmation
  and original lifecycle owners, and preserve LangGraph user control.

See [text approval integration](session-a2-text-approval-contract.md) for exact
API scope. A2's next feature queue remains process/Git/grep resource owners,
machine-validation applicability, explicit index jobs and managed resources.
All new bug repairs go to `bug修复`, with reproduction evidence and bounded file
ownership; A2 accepts their delivery. No automatic A1 message authorization was
inferred for this new increment; this shared record is the integration handoff.

## Managed Resource Coordination

A2 currently has no ManagedResource transaction/receipt implementation.
The existing ProcessJournal is foreground-only. B's proposed default-disabled
resource-only graph can reuse the existing ManagedProcessRef/ProcessStartedResult
and T ledger proposal; A2 is not introducing a competing protocol. The exact
original-boundary, per-operation receipt and A/C settlement requirements are in
[the resource boundary](session-a2-managed-resource-boundary.md). This is an
interface inventory and narrow candidate boundary, not production activation.

## B88 Observation Pause Repair

The user's collaboration authorization and the shared explicit file release
made A2 the writer for this repair. Completed original tool-group observation
accounting no longer re-enters fresh action admission on a pause. It retains
identity, original native authorization/BackendOwner, health, claim, deadline,
active budget, source, original adoption/mapping and complete-result checks.
New plan, model, tool and graph admission still rejects paused Runs. No broad
exception suppression, graph version switch or unknown-to-settled promotion
was added. Other A1 paths remain owned by their existing writers.

The new narrow test first reproduced `RUN_PAUSED` in 38.027s and then passed
in 48.843s. The actual retained RunDriver test pauses immediately after group
verification, before accounting: 181.541s passed, one actual patch and one
observation, original approval/model/mapping retained, settled graph segments,
then unique cancelled terminal result with cleanup before claim release.
Three existing forged-result/unknown/revocation regressions passed in 113.301s;
strict mypy passed both changed production files. No test command remains.

Files: `runtime/agent_ledger.py`, only `progress_check` in `runtime/tool_cycle.py`,
`tests/runtime/test_observation_pause.py`, and
`tests/agent/test_tool_control_driver.py`. Exact reproduction and release:
[B88 repair record](bugfix-observation-pause.md).

Future simple defects are fixed directly, complex defects go to
`bug-list-a1-a2.md`, and direct bug-chat reports stop. This supersedes earlier
blanket bug-chat handoff statements. A2 next continues A1's remaining work via
the owned validation applicability module; A65 remains with its current writer.

## Current Validation Observation

`ValidationApplicabilityService(original_scheduler, original_store).inspect(
original_identity, validation_id, requirements_ref=current_registered_requirements)`
now consumes the original validation ledger and actual current workspace/
environment samples. It returns exact scope/result provenance, parsed test
outcome and separate current status/reasons/time/fingerprints, never modifies
the historical result or authorizes execution/acceptance. Source corruption
uses the original health gate; ordinary absent/foreign caller references refuse.

Use the existing retained worker for its bounded synchronous filesystem work.
There is no new public endpoint or migration. Required-scope aggregation,
expected child-environment policy and acceptance/finalization integration are
still explicit consumers. In particular the original
`CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT` reason remains inconclusive; matching
file hashes or exit zero cannot remove it. See
[the applicability handoff](session-a2-validation-applicability.md) for exact
ownership, commands, evidence and remaining boundaries.

## Required Validation Scopes

A2 owns the new `runtime/validation_requirements.py`,
`tests/runtime/test_validation_requirements.py`,
`tests/integration/test_validation_requirements.py`, and
`session-a2-validation-requirements.md`. This increment aggregates an explicit
trusted set of full ValidationRequest templates through the existing
ValidationApplicabilityService. It does not edit A1's queries, acceptance,
bootstrap, schema or profile selection. Required scopes are bounded, frozen
for the query and matched to original request specifications; explicit rerun
lineage and a final whole-query state check prevent partial/obsolete evidence
from becoming an aggregate pass.

The stable construction is `ValidationRequirementsService(original_applicability)
.inspect(original_identity, requirements_ref=current_registered_requirements,
scopes=(required_request, ...))`. It returns immutable per-scope provenance,
status/reasons, unresolved scope IDs and a policy digest. All-scope pass is
required; an applicable definite failure retains precedence and the missing
scope list. Original parent/child environment uncertainty remains inconclusive.

Seven policy and five real Windows/SQLite/Gateway cases passed together in
77.140s without skips; strict normal-import/nonincremental typing passed.
The exact DTO, limits, source-failure semantics, query race handling and remaining
A1 trusted policy/public query/finalization consumers are in
[the required-scopes handoff](session-a2-validation-requirements.md). This is
an additive read capability, not production acceptance or an API release.

## A1 Coordination And Loop-Only Tool Boundary

The user now authorizes A2 to notify A1 of stable increments. A2 sent A1
`281e2a8` with its exact constructor, 12 passing cases, strict result and the
remaining public-query/acceptance consumers on 2026-12-07. This authorization
does not extend to automatically messaging other chats. Complex defects still
go to `bug-list-a1-a2.md` and simple defects are repaired directly.

A1 is implementing the user's send-to-start and explicit loop-only direction.
A2 offered the following owned integration boundary and is waiting for A1's
shared policy/helper and catalog version selection before editing these paths:

| A2 path | Exact existing consumer | Required distinction |
| --- | --- | --- |
| `runtime/tools.py` | `_basis(..., reserved=True)` | Original reserved work must consult the explicit Run mode instead of unconditionally parsing a cumulative deadline. |
| `runtime/tools.py` | `_execute_call` ReservedInvocation construction | The frozen tool port still requires an absolute `deadline_at`; an actual per-call timeout may supply this for a no-Run-deadline mode, without inventing a fake Run deadline. A1 must select the policy and binding. |
| `runtime/tools.py` | `_finish` adoption | Completed original tool facts must remain adoptable after the last admitted model attempt; no removed cumulative deadline/loop admission may discard them. Other current authority/source/control checks remain. |
| `runtime/patches.py` | `_running` | Keep original approval/claim/journal checks and per-call control; distinguish optional Run deadline by the explicit policy. |
| `runtime/processes.py` | `verify_reservation` | Read exact original Run policy with the committed reservation; keep original process/epoch/authority/stop evidence. |

`validation_records.py`'s `collection_seconds`, `ToolExecutor`'s definition
timeout/output bounds and original execution stop/drain are per-operation
technical limits, not the seven removed cumulative Run budgets. A2 does not
remove them or modify T's Executor/port. The legacy Run mode retains its old
deadline behavior and historical execution facts.

Targeted existing compatibility consumers are
`ToolGatewayTests.test_late_deadline_retains_success_without_adoption`,
`PatchGatewayTests.test_deadline_after_first_file_stops_remaining_work`, the
`ProcessGatewayTests.test_real_approval_spec_reservation_stop_and_restart_reuse`
and native catalog upgrade tests. No tests were rerun for this read-only
inventory. New-mode cases require A1's real creation/policy fixture,
not edited configuration rows or an invented unlimited budget.

All three native catalog implementation digests include `runtime/tools.py`;
patch/process also include their respective journals. Main currently has
read5/patch3/process2, while isolated `f71a24d` has read7/patch5/process4 and is
not merged. A1/A2 must choose fresh versions beyond those occupied candidates
before publishing changed source; old ToolRefs must not bind new bytes. A2 has
not changed those sources, versions, schemas or A1's limit implementation as
part of this coordination record.

## A2 Loop-Only Tool Candidate

A1 released the exact five consumers after A85-A88 and reserved
read8/patch6/process5. A2 implemented them in the isolated
`codex/a2-loop-only-tools` worktree based on `f7bc5fb`. Owned paths are
runtime tools/patches/processes, their three native catalogs, the existing
catalog version/upgrade tests, new `tests/integration/test_logical_tool_gateway.py`
and A2 handoff/progress/evidence documentation. The shared worktree retains its
old read5 and no old profile/Run is changed. The earlier `f71a24d` candidate is
not merged here; its observation/text catalog bytes and versions stay unchanged.
Future composition with this candidate requires fresh versions for those
source-bound catalogs as well. New limits readers consume A1's committed
configuration hash/projections and never create another limit policy.

The candidate is ready for explicit A1 consumption. All five deadline readers
use the original Run limits: budget calls preserve their original deadline
bytes; loop-only calls receive only their definition's technical invocation
deadline. Run deadline/budget remain NULL. All three implementation digests now
include `runtime/run_limits.py` as well as the original sources.

31 distinct focused tests passed without skips (11 in the new Gateway module,
17 existing catalog/legacy consumers, three additional main-version catalog
transitions). Strict nonincremental mypy passed all six production modules.
Actual logical creation, Windows reads/writes/processes, approval consumption,
timeout/drain, original result replay, revocation/unknown and corrupt-limit
retention are covered. The approval graph uses deterministic model fixtures;
this does not prove production Agent/Owner tool assembly or last-loop model
completion. All commands ended. Exact tests, source hashes and limitations are
in [the loop-only tool handoff](session-a2-loop-only-tools.md).
