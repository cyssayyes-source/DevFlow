# Loop-Only Execution

## Product Decision

The user superseded the earlier seven-budget/per-Run-dialog requirements:
Send starts generation, human questions and approvals stay in the conversation,
and production exposes only configurable `max_loops`. Existing Run histories
retain their original policies. API keys and multiple provider configurations
remain bound to their actual supported protocols; a UI brand does not create
runtime support.

The user explicitly selected logical reasoning rounds: one newly committed
model step consumes one loop, including planner, actor, evaluator and reporter.
Attempts retrying that original step consume no additional loops. Waiting,
pause/continue, graph replay, tools and cleanup do not count. A cancelled or
superseded committed step is not refunded; rolled-back registration counts zero.
The last admitted step may complete, apply its authorized tools and finalize its
original report. A new step beyond the maximum must follow a normal typed limit
outcome, never an unknown graph operation. There is no extra reporting loop.

Logical-step counting does not bound HTTP attempts. The new mode must not retain
the removed retry-count/deadline budgets as hidden limits. Original backoff,
retirement, source validity and cancellation still apply. Per-attempt timeout,
context/output capacity, maximum tool group size and bounded parser/artifact
storage remain technical capabilities. They are not cumulative Run budgets.

## A67 Shared Interface

`application/runs/limits.py` defines immutable `RunLimits` and `CumulativeBudget`.

- `limits_from_configuration(configuration)` checks the already-owned original
  configuration and returns an immutable value. It grants no execution.
- `read_run_limits(reader, run_id)` reads the original configuration, verifies
  its SHA256 and Run ID, and compares the duplicated SQL budget/deadline fields.
  Missing configuration is `RUN_CONFIGURATION_UNAVAILABLE`; malformed, mixed or
  inconsistent stored limits are `StorageError(RUN_LIMITS_CORRUPT)`. The owning
  service must use its existing shared storage-fault handling.
- `limits.deadline` is an aware datetime or `None`.
- `limits.require_time(now)` retains the exact old deadline boundary; loop-only
  has no Run deadline. `deadline_exceeded(now)` is its boolean equivalent.
- `limits.invocation_deadline(now=..., timeout_ms=...)` preserves the original
  legacy deadline string. For loop-only it fixes one invocation's actual
  technical timeout. Persist that result in the original reservation and reuse
  it; do not call the method to extend an existing invocation on retry/reentry.

Exact configuration representation:

```text
schema_version=1:
  budget = original frozen BudgetLimits (all seven fields)
  deadline_at = original timestamp
  execution_limits absent
  SQL budget_limits = original JSON, deadline_at = same original timestamp

schema_version=2:
  execution_limits = {"mode":"loop_only.v1","max_loops":positive exact integer}
  budget absent
  deadline_at = null
  SQL budget_limits = SQL NULL, deadline_at = SQL NULL
```

The integer uses the existing safe-integer representation bound; booleans,
floats, strings, zero and negative counts refuse. JSON `"null"` in a text column
is not SQL NULL. Missing/unknown schema does not imply an unlimited policy.

A67 routes scheduling, graph admission and graph-budget checks through the
shared reader. Normal creation still emits schema 1, so existing behavior and
published contracts remain unchanged. No production loop-only Run can yet be
created. The new-mode reader test uses an explicit in-memory SQL fixture, not a
claim that production schema migration is already complete.

## Remaining Integration

1. A68 delivers migration 0036 for nullable cumulative budget/Run deadline and
   active-time limit storage after A2's exact allocated 0035. Runtime accounting
   still needs the explicit new-mode integration below. Original rowids, FKs,
   triggers, immutable configuration bytes and receipts are retained. The
   migration uses DROP COLUMN/re-add supported since SQLite 3.35, not
   writable_schema, disabled constraints or newly added ALTER COLUMN syntax.
2. A1 owns versioned creation/intent/profile/observation contracts, model-step
   registration and loop-limit failure settlement. No fake BudgetLimits or
   far-future deadline may enter old frozen v2 wire documents.
3. B owns the explicit new graph/state with a typed normal preparation-limit
   result and diagnostic-only old event counters. Use the original step
   transaction for counting; preserve old compiled graphs and checkpoints.
4. A1 adapts models/retries, active time/supervisor/failure, inputs/Human/ledger,
   owner/driver/capture and current observation. Existing usage/reservations and
   original cleanup continue even without cumulative caps. The old SQL
   `attempt_no BETWEEN 1 AND 100` requires explicit new-mode storage treatment;
   it cannot silently cap the user's retry semantics.
5. A2 owns tools/patches/processes. Use the helper at its documented five call
   sites; preserve collection_seconds and original invocation timeout. Its
   isolated catalog sources require new immutable versions, independently of
   current A66 read@5. No in-place digest replacement or default tool enablement.
6. C owns send/main/renderer/vault and new wire consumption. No second native
   confirmation is required, but original intent, single secret upload and
   unknown-result resolve semantics remain. Do not submit hidden old budgets.
7. A1 releases new contracts/CLI composition only after those consumers and
   bounded actual owner tests pass. New Provider APIs require separate B
   adapters and verification; current OpenAI/DeepSeek support is not a generic
   promise for all UI brands.

## Verification

The initial shared reader/policy suite passed seven cases in 13.622s without
skips. After scheduler integration, 33 scheduler/limits/creation cases passed
in 28.962s without skips. Strict mypy passed both production modules. Commands
from the repository root, with `PYTHONPATH=backend/src`:

```text
.venv/Scripts/python.exe -m unittest tests.runtime.test_scheduler tests.runtime.test_run_limits tests.runtime.test_runs -v
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/run_limits.py backend/src/devflow/runtime/scheduler.py
```

Tests cover original SQLite configuration zero-write reads and corruption
faults, exact mixed/missing/type boundaries, per-invocation timeout, original
claim/epoch/pause/reservation behavior, creation rollback/replay/concurrency and
historical source preservation. No failed test attempt occurred. An initial
one-line SQLite syntax probe failed shell quoting before execution; its corrected
in-memory-only probe confirmed DROP COLUMN/re-add can preserve parent keys and
foreign references. This is design evidence, not a completed migration test.

No public schema, migration, provider request, credential read or installed
desktop test occurred in this increment. The new helper is included in the
normal strict check list. All A1 commands ended. Subagent task delivery returned
empty twice and produced no review, edits or test evidence; no independent
review is claimed. B's separate read-only design is in
[session-b-loop-only-graph-design.md](session-b-loop-only-graph-design.md).

## A68 Storage Integration

A68 imports only A2 `cd4a0ea`'s `0035_tool_observation.sql` and its migration
consumer. The SQL Git blob is exactly
`bb3b071e7d7b69468a8f3aebc5f2e4bac9ec9211`. No A2 runtime/catalog code is
imported and no observation tool is enabled. The consumer explicitly pins its
34-to-35 upgrade so its exact DDL checks remain valid after later migrations.

Migration 0036 changes only storage representation. It saves affected values
in temporary tables, reconstructs the final nullable columns in their original
order and reinstalls their immutable/accounting guards in the owning migration
transaction. Parent keys and foreign-key enforcement stay in place. Legacy
values and bytes remain exact. A null budget/deadline pair requires explicit
schema 2, no budget member, a null JSON deadline and exactly the two validated
loop-only limit members. An active-time null limit requires that same original
new-mode configuration and original claimed running Run.

The permanent upgrade test compares every old table row including rowid,
migration history, quick_check/FKs and the backup schema; advances the original
timer before and after upgrade; verifies repeat initialization and immutable
guards; and injects failure after both column reconstructions to prove complete
schema/data/history rollback. An explicit new-mode SQL fixture covers schedule
and admission without a Run deadline. It is not a production creation test.

All 53 selected cases passed without skips or failed test attempts:

```text
.venv/Scripts/python.exe -m unittest tests.storage.test_run_limits_migration -v
  3 tests, 7.435s
.venv/Scripts/python.exe -m unittest tests.integration.test_observation_migration -v
  3 tests, 38.089s
.venv/Scripts/python.exe -m unittest tests.storage.test_sqlite tests.runtime.test_active_time -v
  47 tests, 55.960s
```

The observation upgrade covers actual Windows read, approved patch and process
plus validation history. Scoped diff checks passed. No production Python
changed in A68. No independent review, full loop-only runtime, new creation
wire, model request, user data upgrade or installed desktop acceptance is
claimed. All A1 test commands ended before the round was committed.

## A69 Original Active-Time Ledger

`RunActiveTime.configure` derives the original SQL limit from `read_run_limits`.
Loop-only enrolls with SQL NULL; original budget mode keeps exact nanoseconds.
Every managed ledger read verifies that limit against the original hashed
configuration. Accounting still uses the original owner token, interval and
monotonic high-water values; rollback, confirmed idle exclusion, original close
evidence, checked integer overflow and SQLite projections are unchanged.

`RunFailureService` explicitly refuses removed time causes with
`RUN_ACTIVE_TIME_NOT_CONFIGURED` or `RUN_DEADLINE_NOT_CONFIGURED` before any
measurement, receipt or stop. Corrupt source configuration still raises
StorageError and synchronously closes the shared execution owners. Existing
due failures and their original terminal receipts remain reusable.

Six new actual SQLite tests passed in 11.631s; 28 old active-time and selected
actual graph deadline/failure tests passed in 66.741s, all without skips or
failed test attempts. Strict mypy passed both production modules. Commands use
`PYTHONPATH=backend/src`:

```text
.venv/Scripts/python.exe -m unittest tests.runtime.test_loop_active_time -v
.venv/Scripts/python.exe -m unittest tests.runtime.test_active_time tests.integration.test_active_budget_failure.ActiveBudgetFailureTests.test_before_and_exact_limit_original_proof_replays_without_clock tests.integration.test_active_budget_failure.ActiveBudgetFailureTests.test_intent_failure_rolls_back_time_but_stops_original_work tests.integration.test_run_deadline.RunDeadlineTests.test_deadline_boundary_exact_replay_and_atomic_failed_result tests.integration.test_run_deadline.RunDeadlineTests.test_not_due_and_naive_clock_do_not_record_intent_or_close_owners -v
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/active_time.py backend/src/devflow/runtime/failure.py
```

New tests insert separate explicit schema-2 records in a temporary database;
they never edit an old Run to simulate mode conversion. Actual local owners are
constructed for the no-failure and source-corruption checks; no graph/provider
factory may be called. This is accounting evidence, not a production creation
or native execution fixture. `RunActivityService` still emits frozen Budget
events and `RunSupervisor` still expects old limits; they need a versioned
accounting/observation representation before new-mode enablement. No hidden
seven-budget values or fake deadline were introduced. Subagent output was empty
and it was stopped; no independent review is claimed. All commands ended.

## A70 Transactional Logical Preparation

B98 `038e885` is the stable plain DTO/compiler dependency. The new internal
`AgentRuntimeService.prepare_logical_model_step(identity, request)` implements
that preparation port. `ModelGateway.register_logical_step` shares the original
input validation, source/catalog checks and step insertion with legacy
registration. `LogicalModelSteps` stores the receipt in `command_receipts`,
scoped by original Run and role-request ID, in the same `BEGIN IMMEDIATE` UoW
as the step. Its reference binds the full original identity, role request,
retained role row and original configuration hash. Reentry verifies the full
receipt, immutable step fingerprint, original ordinal and retained count.

Counting uses retained `model_steps` for the Run. It does not count calls to a
method, attempts, artifacts or graph checkpoints. Concurrent requests serialize
on the original SQLite transaction: only one can take the last ordinal;
repeated original requests return the same decision. Cancelled/superseded steps
remain counted. An insertion/receipt/commit rollback counts zero.

At capacity, the facade validates the original role request, current source,
Provider/catalog binding and control before writing `ModelLoopLimit`. It does
not build another context or create a model step/attempt/outcome. A concurrent
last-slot race is rechecked in Gateway's final transaction. Existing prepared
and limit receipts remain historical facts, including after Provider revocation;
they are not fresh send or termination authorization. The old preparation and
registration APIs refuse new-mode records rather than bypass their receipt.
Model preparation consumes the optional deadline helper and enforces the old
output budget only for old-mode Runs; technical dispatch limits remain checked
against the real registered context and original spec.

Eleven new tests exercise actual SQLite, artifact/source registration,
GenericContextBuilder, ModelGateway and AgentRuntimeService. The fixture inserts
separate explicit schema-2 Run and role-request records, with a real new trigger
and independent Session. It does not claim production creation, a reserved
GraphCoordinator role origin or model dispatch. New tests perform no HTTP,
credential read or provider allocation. The commit-failure test leaves FK
enforcement enabled and defers a deliberately invalid reference so SQLite's
actual COMMIT fails; both step and receipt disappear and shared health faults.
Missing/malformed/type-substituted receipts never cause a second charge.

Validation, with `PYTHONPATH=backend/src`:

```text
.venv/Scripts/python.exe -m unittest tests.runtime.test_logical_preparation tests.runtime.test_agent_runtime.AgentRuntimeTests.test_real_preparation_rebuild_keeps_original_request_context_and_instructions -v
  Final 12 tests, 70.427s, OK, no skips
.venv/Scripts/python.exe -m unittest tests.runtime.test_logical_preparation.LogicalPreparationTests.test_actual_commit_failure_rolls_back_receipt_and_step_and_faults tests.runtime.test_logical_preparation.LogicalPreparationTests.test_missing_receipt_and_type_substitution_never_recount tests.runtime.test_models tests.runtime.test_agent_runtime.AgentRuntimeTests.test_real_preparation_rebuild_keeps_original_request_context_and_instructions tests.runtime.test_agent_runtime.AgentRuntimeTests.test_role_request_requires_actual_reserved_prepare_position tests.runtime.test_loop_active_time -v
  40 tests, 62.723s, OK, no skips
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/logical_steps.py backend/src/devflow/runtime/models.py backend/src/devflow/runtime/agent_runtime.py
  Final 3 modules, success
```

There are 49 distinct cases across the final and compatibility runs (11 new,
38 old). An earlier eight-case run passed in 52.490s. The first fixture run
failed all eight setup paths in 8.053s because it reused an occupied Session;
the fixture now creates an independent Session. The initial mypy pass found
one union-narrowing error in the new return path; it was corrected before the
successful checks. Subagent task delivery was empty and produced no review or
edits; no independent review is claimed. Scoped diff checks passed and all A1
commands ended before commit.

This increment does not enable production loop-only execution. Attempt-number
storage, uncapped same-step retry, accounting/observation wire, creation/profile
selection, activity/supervisor consumers and the actual stopped-loop-limit
settlement remain separate work. In particular, the new stopped gate must be
read with B's `StoppedModelLoopReader` and checked against this original receipt
before A's terminal barrier; it must not be blindly advanced. Old Run histories,
public contracts, catalogs, packages and desktop distribution are unchanged.

## A71 Independent Attempt Envelope

Release 2.7.0 adds only `model-attempt.v1` request/result envelopes and a pure
`contracts.model_attempt_v1` codec. Both envelopes preserve the real positive
safe-integer attempt number, including 101. The nested step and input/output/
continuation artifacts remain exact `model.v2`. Old codecs and schemas still
reject new envelopes and old-protocol attempt 101. No request is rewritten or
renumbered to pass an old validator.

The new schema references the immutable old property schemas and all three
original result conditionals. The semantic codec checks original input hash,
epoch, profile, context, tool catalog/exposure, usage and continuation scope;
result validation with `request=original` additionally binds the complete
request identity. Exact counters, closed objects, canonical UTF-8, duplicate
members and the 8 MiB document bound are enforced. Errors use a fixed code and
do not echo payload values. `budget_reservation_id` retains its original field
name as the attempt's accounting reservation identity; it is not a claim that
seven cumulative budgets exist in the new mode.

B's narrow consumability review confirms SDK/ChatModels send and the paired
meter need no rewrite. Stable B100 `00aef20` separately verifies A70 preparation
through actual graph role origins and the B98 limit reader; its request-once
is an explicit unsent substitute, not Provider dispatch evidence. The next B
adapter must select the new envelope explicitly, bind old output/continuation
to that full original request, and add an explicit Retry-After codec branch
using its unchanged full canonical request hash. It must not change the shared
output/continuation version when constructing a result envelope.

Validation:

```text
.venv/Scripts/python.exe -m unittest contracts.tests.test_model_attempt_v1 -v
  Initial 11 tests, 3.559s, OK, no skips
.venv/Scripts/python.exe -m contracts.freeze 2.7.0
  New baseline only; original published fingerprints verified
.venv/Scripts/python.exe -m contracts.check --base-ref ba8e8e6
  Final 183 tests (12 new), 10.327s, OK, no skips
  30 schemas, OpenAPI and 9 release baselines verified
.venv/Scripts/python.exe -m mypy --no-incremental contracts/model_attempt_v1.py
  Final 1 module, success
```

The initial strict check found an `Any` return annotation mismatch; an explicit
cast after validated object decoding fixed it. No test failed. An extra case
binds an internally valid foreign result to its own request and then proves it
cannot bind the original request. The pure codec is in the normal strict check
list. Scoped diff checks passed. Subagent delivery was empty and it was stopped;
no independent implementation review is claimed. No SDK request, secret read,
storage migration or desktop packaging occurred; all A71 commands ended.

This is a protocol release, not new-mode enablement. SQLite attempt storage,
truthful accounting/event representation, Gateway dispatch/settlement/retry,
Provider selection, new creation/observation wire and loop-limit finalization
remain required. Old Run profiles and attempt histories are unchanged.

## A72 Mode-Bound Attempt Storage

Migration 0037 extends the stored attempt number to the protocol's positive
safe-integer range. A new insertion guard allows that range only for explicit
schema-2 loop-only configurations and `model-attempt.v1` requests. It checks
the original Run, step, epoch, request ID, attempt ID and exact JSON integer.
Legacy configurations retain their 100-attempt storage bound and cannot receive
the new envelope. This storage capability does not select the new Provider or
permit Gateway execution on new-mode Runs.

The original cyclic model-step/attempt references and their dependent ledgers
require rebuilding 20 tables. The migration saves every original rowid and
column in transaction-local TEMP tables, temporarily clears the step's cyclic
references, rebuilds the original schema and restores all saved facts before
reinstating the original 55 triggers. The existing DDL changes only at the
attempt-number CHECK; a separate mode guard is added. Foreign keys remain on;
there is no `writable_schema`, constraint disabling, migration-runner change or
implicit retirement. The original legacy adoption/replay triggers are retained;
new-envelope adoption still requires its explicit later integration.

Six new tests cover real legacy Gateway retries, adoption, usage correction and
an explicitly inserted unknown storage row; actual plan/acceptance/completion
history; and separate original tool closure and executed-read replay histories.
Every stored row, rowid, original migration entry and schema object is compared
across upgrade. Artifact hashes and original result/replay reads are retained.
Not every historical subtype is populated by these fixtures. Three injected
failures during rebuild, before index restoration and after the full script
prove atomic rollback. Reinitialization, FK/integrity checks and the backup
schema validator all pass. The previous limits-migration test is pinned to its
original 0035-to-0036 window rather than assuming it is the latest migration.

Validation, with `PYTHONPATH=backend/src`:

```text
.venv/Scripts/python.exe -m unittest tests.storage.test_model_attempt_migration tests.storage.test_run_limits_migration -v
  Final 9 tests (6 new), 55.168s, OK, no skips
.venv/Scripts/python.exe -m unittest tests.storage.test_sqlite -v
  23 tests, 18.047s, OK, no skips
git diff --check -- tests/storage/test_model_attempt_migration.py tests/storage/test_run_limits_migration.py backend/migrations/0037_model_attempt_limits.sql
  Success
```

The first collection accidentally imported existing TestCase classes directly:
49 tests ran in 112.807s, 48 passed and the new history assertion failed.
Guidance had already closed the unstarted call via its original result, so it
did not also create a tool-group closure. A second 19.268s targeted attempt
correctly created a closure through Provider revocation but incorrectly expected
a replay row without acquiring replay. The final tests separate these actual
histories, acquire replay through the production service before migration and
verify the same retained facts afterwards. No production behavior was changed
to satisfy those expectations. Imports now compose the fixtures without
collecting their unrelated test classes.

Subagent delivery again returned an empty task and it was stopped; no independent
review is claimed. All A72 commands ended before commit. All model HTTP in the
history fixtures was offline; no live secrets, paid calls, user database upgrade
or desktop distribution work occurred. B101 `46ec60c` supplies the explicit
`langchain_attempt_v1` Provider candidate over the existing ChatModels and paired
meter. The next integration still needs that exact factory/transport selection,
new-mode accounting and events, Gateway retry/settlement, creation/profile wire
and final loop-limit settlement. Production loop-only execution remains closed.

## A73 Explicit Attempt Dispatch Selection

The trusted generic dispatcher now selects B101 `46ec60c` only for the exact
`langchain_attempt_v1` profile. It requires `model-attempt.v1`, while old SDK and
`langchain_models_v1` profiles retain their original envelope and transport.
Source registration rejects the new adapter for old-budget Runs. Loading an
actual attempt checks the original hash-verified Run limits and its matching
envelope, then retains the existing registered step, context, catalog, Provider
head, artifact and exact remeasurement checks. No version or counter is rewritten.

The owner verifies exact `AttemptLangChainTransport` type, its original capture
transport and the originally injected HTTP object. The same returned Provider
is the request projector for `GenericRequestMeter`. Mutating a capture inner,
the owned HTTP inner, transport or streaming setting refuses before sending;
cleanup still closes the original injected object exactly once. Missing pinned
packages fail without selecting another adapter or allocating HTTP resources.

Five new tests compose actual source registration, SQLite, local artifacts,
the dispatcher and installed ChatModels. The positive cases use OpenAI
nonstreaming and DeepSeek streaming, with attempt 101, original result/output
binding, exact measured request bytes, a reconstructed source service and one
offline request/credential/transport close. Run and reserved-attempt insertion
are explicitly storage fixtures. After Provider completion the attempt remains
reserved with no retirement/result/adoption written by these tests: this round
does not claim the future Gateway reservation, send fence or settlement flow.

Verification, with `PYTHONPATH=backend/src`:

```text
.venv/Scripts/python.exe -m unittest tests.runtime.test_attempt_dispatch tests.runtime.test_langchain_dispatch -v
  10 tests, 94.065s: 9 passed; DeepSeek SSE fixture missing identity fields failed
.venv/Scripts/python.exe -m unittest tests.runtime.test_attempt_dispatch.AttemptDispatchTests.test_registered_deepseek_streaming_uses_exact_provider_and_meter -v
  Final corrected case, 17.844s, OK, no skips
.venv/Scripts/python.exe -m unittest tests.runtime.test_sources_v2.GenericSourceTests.test_paired_factory_real_sdk_retry_and_reuse_keep_original_spec tests.runtime.test_sources_v2.GenericSourceTests.test_external_material_read_rechecks_tool_revocation tests.runtime.test_sources_v2.GenericSourceTests.test_streaming_and_provider_configuration_cannot_replace_prepared_spec tests.integration.test_architecture -v
  7 tests, 34.356s, OK, no skips
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/model_dispatch.py backend/src/devflow/runtime/sources_v2.py
  2 source files, success
```

All 17 distinct cases passed in those final scoped runs, not in a single final
combined run. The first five-case run had four passes and one DeepSeek timeout
in 48.518s. Targeted runs in 16.252s and 16.680s confirmed the timeout, including
after replacing seven-byte test fragmentation with a complete SSE buffer.
An isolated package-import probe measured 4.507s for ChatModels. The final
fixture preloads installed packages outside the original 5s request timeout;
production timeout behavior is unchanged and cold startup performance is not
claimed. Once warm, the parser correctly rejected fixture frames lacking
`model` and `object`; adding their actual required values resolved the final
failure. No production parser, package or timeout was weakened.

The new tests enter normal runtime-suite discovery; both changed modules already
belong to strict checks. No independent review is claimed. All commands ended,
scoped diff checks passed, and only A73 paths are committed. There are no live
calls, real secrets, dependency/catalog/profile releases or desktop package
changes. Accounting/event representation, Gateway reserve/send/settle/retry and
new-mode production creation/finalization remain required.

## A74 Independent Persisted Accounting

Release 2.8.0 adds `run-accounting.v1`, a bounded 16 KiB document and pure
`contracts.run_accounting_v1.encode_accounting/decode_accounting` functions.
It carries the original Run ID, full configuration hash as `limits_ref`, the
sole cumulative limit `max_loops`, and separate logical-step, attempt, token,
graph-segment and persisted active-time counters. Reserved tokens and technical
timeout seconds remain accounting facts, not cumulative execution limits.
Counters are exact safe integers; seconds may be finite nonnegative fractions.
No seven-budget values, fake deadline, global accounting revision or execution
authorization is introduced. Original frozen schemas and release fingerprints
remain unchanged.

`infrastructure.sqlite.repositories.accounting.read_loop_accounting(reader, run_id)` requires the caller's
original SQLite snapshot/UoW and explicit hash-verified loop-only configuration.
It counts all retained `model_steps`, including cancelled/superseded ones, and
all committed `model_attempts`, including unsent reservations. An attempt's
ordinal is not its count. Account attempts, charged tokens and outstanding
reservations must match the original attempt rows; an enrolled active-time
projection must match the original persisted nanosecond total and null limit.
Missing or inconsistent ledgers fail as source errors. The reader does not
sample a clock, write, decode model payloads, verify graph receipts or authorize
future work. Token quality is unknown before retirement or where original
usage remains unknown; credible correction may reduce charged tokens.

Six runtime tests use actual SQLite/artifact storage. One consumes the actual
A70 logical preparation service: original receipt replay counts once,
supersession does not refund, and the N+1 limit receipt creates no attempt.
Others cover queued zeros, unchanged legacy Budget, persisted monotonic time
and rollback, missing/damaged accounting, and snapshot consistency while a
second connection commits. Retry/retirement/usage mutations are explicitly SQL
storage fixtures, not the future new-mode Gateway. Their original attempt
ordinals 1 and 101 count as two attempts and one logical step. There is no SDK,
HTTP, credential lookup or production creation in this round.

Validation, with `PYTHONPATH=backend/src` for runtime tests:

```text
.venv/Scripts/python.exe -m contracts.freeze 2.8.0
  New baseline only; original published fingerprints verified
.venv/Scripts/python.exe -m contracts.check --base-ref 64ed944
  Final 190 tests (7 new), 9.858s, OK, no skips
  31 schemas, OpenAPI and 10 release baselines verified
.venv/Scripts/python.exe -m unittest tests.runtime.test_loop_accounting -v
  Final 6 tests, 11.452s, OK, no skips
.venv/Scripts/python.exe -m mypy --no-incremental contracts/run_accounting_v1.py backend/src/devflow/infrastructure/sqlite/repositories/accounting.py
  Final 2 modules, success
```

Initial combined validation ran 13 tests in 10.426s: ten passed and three
fixtures incorrectly accessed `ArtifactRecord.id` instead of its nested
reference. The corrected three passed in 3.009s. The final runtime run above
also covers the added persisted active-time mismatch case and exact reservation
comparison. No production behavior was changed to accommodate the fixture.
Normal contract/runtime discovery and strict configuration include the new
files. Subagent delivery was empty again and no independent review is claimed.
All A74 commands ended before commit; other chats' files remain untouched.

Events are deliberately a subsequent integration: the business table currently
requires event schema 2 and public RunSnapshot requires legacy Budget. New-mode
events need explicit versioned storage/validation and observation negotiation;
the new document cannot be sent through the old frozen interfaces. Activity and
Gateway producers, new reservation/settlement/retry, loop-limit finalization
and production creation/profile selection remain outstanding. No public
capability, catalog, dependency, paid call or desktop distribution changed.

## A75 Transactional Accounting Events

Release 2.9.0 adds the independent `accounting-events.v1` codec and schema.
Its only event is schema-version 3 `accounting.updated`, carrying the original
`run-accounting.v1` projection. The limits are 32 KiB per event and 256 KiB per
append, with at most 100 events. Exact counters, Run identity, contiguous
sequence and one batch Run version are validated without changing frozen v2
events. A loop-only Run may retain v2 lifecycle events and v3 accounting events
in the same persisted sequence; this is not a complete replacement event catalog.

Migration 0038 rebuilds only `run_events`, preserving all original rowids and
columns in the original migration transaction. A new INSERT guard requires the
original explicit loop-only configuration, null cumulative budget/deadline and
matching Run/config hash/max_loops. It does not disable foreign keys or modify
the migration runner. `SqliteUnitOfWork.append_accounting_events` validates the
new envelope then shares the existing transaction/version/cursor staging logic.
The frozen `append_events` method still rejects it. Validation or SQL failure
poisons the UoW even when the caller catches the error, including a second-event
trigger failure after the first event was staged.

`infrastructure.sqlite.repositories.events.append_accounting_update` selects the original
hash-verified mode inside the caller's UoW. Legacy Runs retain `budget.updated`.
RunActivityService emits new accounting for actual persisted begin/tick/close
changes; logical preparation appends after its original step and receipt in the
same transaction. Receipt replay does not append again, and an N+1 limit receipt
does not change the count. ModelGateway's existing event hook uses the same
selector, but new-mode reservation/send/settlement is still not implemented.

New storage tests cover exact migration history/row/schema preservation,
foreign-key and integrity checks, backup schema verification, reinitialization,
and failures after table drop and after migration completion with full rollback.
Actual activity/logical-preparation consumers cover event sequence, original
clock accounting, receipt reuse and rollback of both the state and event on
failure, with shared storage-fault handling. Closure proof uses the existing
explicit fixture; this is not full new-mode Agent execution.

Validation (`PYTHONPATH=backend/src` for runtime/storage tests):

```text
.venv/Scripts/python.exe -m unittest contracts.tests.test_accounting_events_v1 tests.storage.test_accounting_events tests.runtime.test_loop_accounting_events -v
  Initial 15 methods, 19.118s: 11 passed, 4 fixture methods failed
  Corrected 4 methods: 3.980s, OK, no skips
  Strengthened failed-batch method (second event SQL guard): 5.255s, OK
.venv/Scripts/python.exe -m mypy --no-incremental contracts/accounting_events_v1.py backend/src/devflow/infrastructure/sqlite/database.py backend/src/devflow/infrastructure/sqlite/repositories/events.py backend/src/devflow/runtime/activity.py backend/src/devflow/runtime/logical_steps.py backend/src/devflow/runtime/models.py
  6 production modules, success
.venv/Scripts/python.exe -m unittest tests.storage.test_sqlite tests.runtime.test_logical_preparation tests.runtime.test_models.ModelGatewayTests.test_retry_wait_persists_retirement_backoff_and_original_input tests.runtime.test_models.ModelGatewayTests.test_usage_revision_is_delta_and_idempotent_even_after_run_terminal tests.runtime.test_models.ModelGatewayTests.test_unknown_retains_budget_until_late_actual_cleanup tests.runtime.test_models.ModelGatewayTests.test_completed_response_reused_after_restart_without_second_request tests.runtime.test_models.ModelGatewayTests.test_pause_after_reservation_allows_settlement_but_blocks_new_attempt tests.integration.test_active_time_boundaries.ActiveTimeBoundaryTests.test_pause_tail_counts_but_confirmed_idle_and_continue_only_do_not tests.integration.test_active_time_boundaries.ActiveTimeBoundaryTests.test_formal_cancellation_closes_original_time_once -v
  41 existing affected tests, 94.560s, OK, no skips
.venv/Scripts/python.exe -m contracts.freeze 2.9.0
  New baseline only; original fingerprints preserved
.venv/Scripts/python.exe -m contracts.check --base-ref cc47307
  195 tests, 10.404s, OK; 32 schemas/OpenAPI/11 baselines verified
```

The initial storage fixture used `sessions.name` instead of `title`; two activity
fixtures overlooked the real enrollment trigger's initial zero-duration event.
Only fixture expectations were corrected. All 15 new methods have passed in
the recorded runs; no single final combined run is claimed. No independent
review, paid calls, real credentials, user-data migration or desktop packaging
occurred. Commands ended before commit; only A75 paths are included.

The public v2 observation reader still rejects these new envelopes. Production
loop-only creation, profile selection and capability negotiation remain closed
until the new observation wire and original Gateway/limit settlement are wired.
B104 `13dbc5f` now supplies independent attempt-role parsing, but A must bind
the complete original request/result before role adoption; output alone has no
attempt number or request ID. The overall A goal remains active.

## A76 Explicit Attempt Gateway

`ModelGateway(protocol=ModelProtocol.ATTEMPT_V1)` now uses the independent
`model-attempt.v1` request/result and B101's exact `langchain_attempt_v1` profile.
The nested step/input/output remain model.v2. Full original attempt/result
validation and `validate_attempt_output(request=original_request)` bind retained
output and continuation; mixed old/new envelopes or adapter versions are refused.
Trusted source/tool/provider checks remain mandatory. Old constructors retain
their original protocol and production owner/profile selection is unchanged.

The existing reservation, physical send, cancellation, retained cleanup,
retirement, accounting and retry implementation is reused. Original hash-checked
RunLimits must match the selected attempt protocol. New reservations and sends
also verify the original logical preparation receipt against its exact role
request, step, limits hash and ordinal. Explicit loop-only mode has no cumulative
attempt/token/time budget or Run deadline; integer/accounting representability
and original per-call technical bounds remain. Every same-step retry retains the
original input, receives its actual increasing attempt number, and must wait for
original retirement and backoff. Logical steps are not counted again. Old mode
retains all seven cumulative budget checks and its original deadline.

Existing attempt state/usage and new accounting events commit in one UoW.
Complete missing-usage responses remain accepted once with conservative charge;
trusted late usage changes only the original charge by a single delta. Cancelling
a passive caller keeps the original runner/cleanup and outstanding reservation
until actual close. Unknown/late cleanup cannot create adoption or retry.
Current logical receipt verification belongs at new reservation/send/readiness;
late original retirement and fees can still settle after the Run epoch changes,
without granting adoption under the new epoch.

`tests.runtime.test_attempt_gateway` uses real SQLite, A70 logical preparation,
registered sources/context/artifacts, GenericModelDispatch and the actual
OpenAI LangChain adapter with offline HTTP. Run/role configuration and origin are
explicit storage fixtures; the checkpoint callback verifies a fixed prepared
step, not an actual GraphCoordinator. The 101 test seeds 100 explicit retired
storage records, then actually requests 101 (429/Retry-After), reopens the
Gateway, waits until the original due time and requests 102 successfully.
It does not claim 102 physical sends or a recovered old process owner.

Nine new methods passed in focused runs, with runtime `PYTHONPATH=backend/src`:

```text
tests.runtime.test_attempt_gateway.AttemptGatewayTests
  Initial six methods: 53.524s, all setup failed on missing role-configuration FK
  Completed/rebuild method after fixture correction: 18.661s, OK
  Other original five methods: 59.702s, OK
  New accounting-rollback and concurrent/send-fence methods: 27.657s, OK
  Late-epoch method plus receipt-refusal recheck: 28.305s, OK
.venv/Scripts/python.exe -m unittest tests.runtime.test_models tests.runtime.test_logical_preparation tests.runtime.test_sources_v2.GenericSourceTests.test_real_meter_context_register_restart_exact_reuse_and_tool_material tests.integration.test_architecture -v
  46 existing affected tests, 109.142s, OK, no skips
.venv/Scripts/python.exe -m unittest tests.runtime.test_sources_v2.GenericSourceTests.test_paired_factory_real_sdk_retry_and_reuse_keep_original_spec tests.runtime.test_sources_v2.GenericSourceTests.test_factory_validation_precedes_http_allocation_and_owned_failure_closes -v
  2 actual legacy generic SDK consumers, 27.863s, OK, no skips
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/models.py
  Final production module, success
```

The initial new fixture lacked `agent_role_configurations`; the actual FK
correctly stopped all six before dispatch. The fixture now registers the exact
instruction artifact/spec and required parent records. During local review,
current receipt validation was restricted to new admission so it cannot prevent
original late retirement after epoch replacement; the actual blocked-HTTP epoch
case above passed. No failed production run is claimed for that static finding.
An attempted subagent again received empty content and was interrupted, so no
independent review is claimed. New tests enter existing runtime discovery, and
the production module already belongs to strict checks. All commands ended.

This round does not alter AgentRuntimeService/AgentExecutionOwner selection,
ModelRetryService's graph gate, role-candidate/adoption SQL triggers, replay
acquisition, public observation/creation or the loop-limit terminal barrier.
Those need explicit consumers before normal loop-only generation can be enabled.
No new migration, dependency, public capability, paid request, actual credential,
user-data upgrade or distribution is part of A76. Only its four paths are
committed; the overall A objective continues.

## A77: Mode-Bound Role Adoption

RoleCandidateService now selects B104's PreparedAttemptRoleOutput/parser/binder
only for an original model-attempt.v1 request on a hash-verified loop-only Run.
The old generic request remains on the old parser and budget mode. Both paths
bind the complete original request/result, actual attempt number/request ID/
epoch, accepted step, local retirement and response artifact. Publication is
still outside the UoW; registration rechecks the same adoption and current source
in its transaction. Original committed candidates remain readable after source
revocation without granting fresh tool or role authority. Artifacts and native
call mappings retain model.v2/agent.v2; no request numbering or artifact format
is rewritten.

Migration 0039 changes only role_candidate_requires_adoption. Its new branch
requires explicit loop-only configuration and the original new attempt/result,
retirement and response; the old branch remains budget-bound. No tables, rows,
rowids, foreign keys or previous migrations change. Replay's trigger is not
modified because it already gates adopted retirement independently of envelope.
ReplaySourceService itself is still old-protocol-only and is the next increment.

Seven new methods passed in focused runs with PYTHONPATH=backend/src:

```text
.venv/Scripts/python.exe -m unittest tests.runtime.test_attempt_role_candidates -v
  Initial five: 73.791s, 1 passed, 4 failed methods.
  Corrected five: 73.820s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.runtime.test_attempt_role_candidates.AttemptRoleCandidateTests.test_sql_guard_rejects_mixed_or_nonretired_original_without_service tests.runtime.test_attempt_role_candidates.AttemptRoleCandidateTests.test_migration_is_atomic_and_preserves_original_history tests.runtime.test_role_candidates.OpenAIRoleCandidateTests.test_native_mapping_is_exact_durable_and_never_executes_tools tests.runtime.test_role_candidates.DeepSeekRoleCandidateTests.test_actual_text_response_uses_role_parser_without_tool_mapping tests.runtime.test_role_candidates.OpenAIRoleCandidateTests.test_adopted_retry_uses_actual_attempt_version_and_original_source tests.runtime.test_role_candidates.DeepSeekRoleCandidateTests.test_partial_mapping_failure_rolls_back_and_reuses_original_publication tests.runtime.test_role_candidates.OpenAIRoleCandidateTests.test_source_revocation_blocks_authority_but_preserves_original_readback tests.integration.test_architecture -v
  11 tests, 110.258s; 10 passed, SQL retirement fixture hit its earlier CHECK.
.venv/Scripts/python.exe -m unittest tests.runtime.test_attempt_role_candidates.AttemptRoleCandidateTests.test_sql_guard_rejects_mixed_or_nonretired_original_without_service -v
  Corrected original-retirement-reference case: 19.733s, OK.
.venv/Scripts/python.exe -m unittest tests.runtime.test_attempt_role_candidates.OriginalRoleMigrationTests -v
  Initial 18.764s failed on a test helper's additional receipt write.
  Direct read-only calls: 18.260s, OK, no skips.
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/role_candidates.py
  Success; scoped diff check passed.
```

The first run found an in-development SQL predicate incorrectly expecting a
request_id on the result (the field belongs to the request), plus two fixture
errors: an incorrect trigger name and read-file argument names. Those were
corrected without changing the frozen result contract. The SQL-only negative
test now removes the attempt's retirement reference instead of trying to violate
the retirement table's existing provider_closed=1 CHECK. The old-candidate
migration test now calls real readers directly instead of a helper which writes
its own test receipt. All original failures are retained above; no single final
full-matrix run is claimed.

New-mode cases use the actual A76 SQLite/source/Gateway/ChatModels flow with
offline HTTP. Role origin, prepared checkpoint and pre-101 history are explicit
fixtures; no full production graph or native tool execution is claimed. Tests
cover immutable reconstruction without reparsing/artifact I/O, exact native
mapping, current-source rejection, poisoned registration, request/result/SQL
identity corruption, direct SQL mixed-mode/unretired rejection and migration
rollback at two points. Old adopted native candidate upgrade preserves all
business table rows and original readback. No independent review: the attempted
review subagent again received empty messages and was interrupted. All commands
ended. No dependency, public capability, paid call, real credential, user-data
upgrade or distribution change. Only the five A77 paths are committed.

## A78: Original New-Attempt Replay

ReplaySourceService now selects the new request/result codec by the original
envelope and hash-verified Run mode. It binds actual attempt number, request ID,
epoch and accepted step before acquiring history, and validates unchanged v2
outputs with B101's full-request binding. A native tool group's scope continues
to describe model.v2 output, independently of model-attempt.v1 on the outer
result. Stored replay readback also validates the output against that original
request. No rewriting, request renumbering or new replay schema/migration is used.

The original whole-group, raw artifact, continuation, source lineage and
revocation checks remain in force. A missing tool-group result cannot become a
replay unit; the actual original ToolCycle may close an unreserved group after
guidance and then register its complete not-executed history. Replay material
never grants another tool execution.

Validation with PYTHONPATH=backend/src:

```text
.venv/Scripts/python.exe -m unittest tests.runtime.test_attempt_replay -v
  4 tests, 65.372s; 3 passed, next-context fixture lacked continuation material.
.venv/Scripts/python.exe -m unittest tests.runtime.test_attempt_replay.AttemptReplayTests.test_attempt_101_replay_and_next_measured_context_keep_original_continuation -v
  22.215s failed: fixture still lacked historical tool-exposure material.
  23.884s passed after both returned material sets were supplied.
.venv/Scripts/python.exe -m unittest tests.runtime.test_replay_sources.OpenAIReplayTests.test_full_group_has_exact_original_sources_and_restarts tests.runtime.test_replay_sources.DeepSeekReplayTests.test_unexecuted_input_superseded_group_retains_reason tests.runtime.test_replay_sources.OpenAIReplayTests.test_unknown_or_incomplete_groups_never_become_replay tests.runtime.test_replay_sources.DeepSeekReplayTests.test_original_source_revocation_rejects_acquired_replay_without_poisoning tests.integration.test_architecture -v
  8 tests, 79.828s, OK, no skips.
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/replay_sources.py
  Success; scoped diff check passed.
```

Four new methods passed in these focused runs. The 101 response goes through
actual A76 Gateway settlement and A77 role registration, replay registration and
source reconstruction, then a real GenericContextBuilder/meter and registered
next context with original continuation bytes. Pre-101 rows, role origin and
fixed checkpoint verification remain explicit A76/A77 fixtures. The native case
uses original ToolCycle closure and result registration, with zero physical
tool calls. Corrupt original request/cached binding/output and invalidated
ancestors are rejected without another HTTP call. Existing legacy tests include
actual Windows reads and unknown-result rejection. These are focused consumers,
not full production loop-only RunGraph or desktop generation evidence.

The two failures were fixture material preparation: both original continuation
bytes and historical tool material are required by the unchanged strict
projector. Tests now feed the actual ReplaySourceService result; no checks were
relaxed. No independent review or full final repeated matrix is claimed. All
commands ended; only replay_sources.py, its new test and these two status files
are committed. No dependencies, paid calls, real credentials, public capability,
user-data upgrade or distribution changed. AgentRuntime/Owner selection,
retry-mode policy, loop-limit finalization and public creation/observation remain
separate required increments before production activation.

## A79: Actual Logical Graph And Attempt Runtime

AgentRuntimeService now accepts an explicitly constructed ATTEMPT_V1 Gateway in
addition to GENERIC_V2. The exact original scheduler, source, tool, role and
input service checks are unchanged; frozen legacy Gateway and mismatched
service families are still refused. No protocol is inferred or replaced, and
AgentExecutionOwner continues its existing production selection.

The new consumer composes the actual B98 graph, GraphCoordinator, tracked saver,
AgentRuntimeService, source builder/meter, A76 Gateway/ChatModels, A77 roles and
A78 replay. Only initial loop-only Run creation is an explicit SQL fixture.
Every role request has its actual reserved graph origin, and request_once uses
the original active adapter's prepared-step verifier. HTTP is offline.

The first prepared planner survives saver/facade reopening without new context,
receipt or checkpoint. Planner and actor then each send once, retire, are
adopted and register their original roles; the actor's context acquires the
planner's original replay. The evaluator's N+1 preparation yields the exact
ModelLoopLimit and stops at loop_limit_gate with no third step, attempt or
request. Accounting is 2 logical steps, 2 attempts, 40 measured tokens and no
reservation. All graph segments settle. Replaying the limit creates no event,
receipt, artifact or attempt. The Run remains running with its claim and no
formal result: terminal handling is explicitly not part of this round.

Validation, with PYTHONPATH=backend/src:

```text
.venv/Scripts/python.exe -m unittest tests.runtime.test_attempt_agent_runtime -v
  2 tests, 47.093s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.runtime.test_agent_runtime.AgentRuntimeTests.test_configuration_is_fixed_and_rebuilt_from_registered_instruction tests.runtime.test_agent_runtime.AgentRuntimeTests.test_prepared_instruction_revocation_blocks_dispatch_and_keeps_original_step tests.agent.test_logical_runtime_composition tests.integration.test_architecture -v
  8 existing tests, 50.307s, OK, no skips.
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/agent_runtime.py
  Success; scoped diff check passed.
```

No test failed. The common test fixture gained a protocol attribute with its
unchanged GENERIC_V2 default; the new fixture selects ATTEMPT_V1 and exact new
adapter. It forbids the old cumulative LoopPolicy read and does not exercise
retry. Another attempted reviewer received an empty task, so no independent
review is claimed. All commands ended. Only this round's five paths are
committed, without dependencies, migrations, paid calls, actual credentials,
public capabilities or distribution changes. ModelRetryService's separately
owned changes were left untouched. Remaining production work includes new-mode
retry, supervisor/driver/Owner profile selection, typed-limit terminal proof,
and versioned creation/observation plus desktop activation.

## A80: Original Watcher With Optional Time Limits

RunSupervisor reads the hash-verified RunLimits for its original deadline and
compares active time only when the original ledger has a nonnull limit_ns.
Loop-only mode keeps periodic measurement, the original monotonic interval,
passive-wait cancellation, freeze acknowledgements/resume and original cleanup.
It does not invent a deadline or active-time budget. Old budget mode retains
both exact due checks and the same original failure settlement. Corrupt original
configuration still broadcasts storage_fault and stops all shared owners.

The four new cases use A79's explicit SQL Run and real tracked graph initialize,
GraphCoordinator/ModelGateway/tool owners and RunActivityService. They perform
no model or tool request. They demonstrate 10,000 active seconds and a 2040 wall
clock without failure; cancelling a passive wait keeps the watcher; unchanged
ticks add no event. Confirmed pause excludes 1,000,000 idle seconds. With all
three actual store gates held, the complete business dump and checkpoint/write
rows remain unchanged; release accounts the same original interval to 10,005
seconds before returning. A corrupt config hash closes shared owners while
preserving the Run claim and absence of a formal result.

Validation with PYTHONPATH=backend/src:

```text
.venv/Scripts/python.exe -m unittest tests.runtime.test_loop_supervision -v
  4 tests, 15.495s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.integration.test_run_supervision.RunSupervisionTests tests.integration.test_supervisor_freeze.SupervisorFreezeTests.test_due_budget_refuses_freeze_then_original_watch_finishes tests.integration.test_supervisor_freeze.SupervisorFreezeTests.test_budget_reached_while_held_is_processed_before_release_returns tests.integration.test_run_supervision.StreamingRunSupervisionTests.test_teardown_storage_fault_broadcasts_before_delayed_sdk_cleanup -v
  8 existing actual-owner tests, 47.805s, OK, no skips.
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/supervision.py
  Success; scoped diff check passed.
```

No failed test or independent review is claimed. All commands ended. The
default owner/profile/desktop remains unchanged; this is not a full retained
loop-only RunDriver, real model lifecycle, public or installed-generation
acceptance. Only supervision.py, its new runtime-discovered test and these two
status files are committed. No migration, dependency, paid request, credential,
user data or distribution changed. New-mode retry and original typed-limit
terminal settlement remain required before production activation.

## A81: Original Typed Limit And Terminal Settlement

GraphCoordinator accepts an explicit narrow loop-limit reader factory. The
reader receives only the original stopped driver; original identity, saver,
latest settled segment, position and quiescence are checked before and after
the read. No reader is inferred for an existing composition.

RunFailureService.request_loop_failure(expected) consumes that checkpoint
proof, then in the original business transaction checks the exact latest
segment/drain and LogicalModelSteps receipt. Count alone is insufficient.
It records MODEL_LOOP_LIMIT_REACHED and recovering before signalling the
original model/tool/graph owners. Replay reuses that original position and
receipt. Settlement reuses the retained drain, activity closure and terminal
barrier: original evidence, one formal failed/not_run result and claim release
are committed atomically. Cancellation remains prior to failure. Failure
receipt decoding/hash/status errors are source StorageError, including before
the retained settlement task starts; health faults and original owners stop.

Six new methods passed across the initial suite and one corrected rerun. The
full positive case uses the actual A79 graph/ChatModels/Gateway/role chain and
two offline model requests, without reopening any execution owner. After the
original typed refusal, actual missing-table SQL following formal Message
insertion rolls back terminal state/result/claim release. The same original
owner retries successfully, retaining 2 steps/2 attempts/40 tokens and closing
the original interval at 4 seconds. Reentry has no new graph write, request,
event, artifact or charge. The five focused refusal/cancellation cases use real
preparation/graph receipts with an explicitly unsent stale request_once fixture:
wrong position/missing reader, missing logical receipt, malformed failure
receipt, cancellation priority and passive settlement cancellation all preserve
their required claim/owner boundaries. No production creation is claimed.

Validation with PYTHONPATH=backend/src:

```text
.venv/Scripts/python.exe -m unittest tests.runtime.test_loop_failure -v
  6 tests, 167.406s; 5 passed, one test queried nonexistent runs.validation_status.
.venv/Scripts/python.exe -m unittest tests.runtime.test_loop_failure.LoopFailureTests.test_actual_requests_limit_terminal_rollback_and_original_retry -v
  1 test, 45.355s, OK after checking the actual run.finished event instead.
.venv/Scripts/python.exe -m unittest tests.integration.test_run_failure.RunFailureTests.test_capacity_failure_atomic_result_retirement_and_lifecycle_without_replay tests.integration.test_run_failure.RunFailureTests.test_missing_cause_or_fresh_owner_cannot_fail_a_run tests.integration.test_run_deadline.RunDeadlineTests.test_deadline_boundary_exact_replay_and_atomic_failed_result tests.integration.test_active_budget_failure.ActiveBudgetFailureTests.test_before_and_exact_limit_original_proof_replays_without_clock tests.integration.test_active_budget_failure.ActiveBudgetFailureTests.test_terminal_rollback_retains_claim_and_original_cause tests.integration.test_architecture -v
  9 tests, 23.693s, OK, no skips.
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/dispatch.py backend/src/devflow/runtime/failure.py
  Success; scoped diff check passed.
```

The only test failure was the test's projection/SQL mismatch; production
settlement had already succeeded. No independent review is claimed: the
review subagent received an empty task and performed no work. All commands
ended. Only dispatch.py, failure.py, the runtime-discovered test and these two
status documents are committed. No dependency, migration, real credential,
paid request, public capability, profile selection or distribution changed.
RunDriver/Owner selection, new-mode retry, and public creation/observation
remain required; the overall A objective continues.

## A82: Retained Driver At The Original Limit Gate

RunDriver now reads the original hash-verified RunLimits for optional deadline
handling. It recognizes loop_limit_gate only for the exact logical graph/state7
and calls A81 before any generic boundary inspection or advance. Its following
turn settles the recorded cause through the same retained original owners.
Pause/continue, cancellation priority, admission and old graph paths retain
their existing ordering. Missing reader refuses with claim and gate retained.

Three new retained-loop tests passed in 113.530s, without skips. The positive
case runs actual offline ChatModels twice through Gateway, role adoption and
the original graph, then reaches one failed/not_run result with 2 logical
steps/2 attempts/40 tokens, original loop/watch identity and no claim. Repeated
wait changes no events, receipts or checkpoints. A real pause submitted as the
original coordinator returns the limit holds that exact checkpoint with no
failure intent; after a 2040 wall clock and idle monotonic advance, continue
settles without another graph write or request. Missing reader refuses before
terminal or claim release. The latter two tests use explicit unsent stale
request_once results, with actual prepared verification and logical receipts.

Initial Run/profile setup remains an explicit SQL fixture. The test's start
hook checks the already registered four role configurations instead of claiming
production configure_from_run support for loop-only profiles. Actual retained
RunDriver.start, turns, supervisor, original coordinator and cleanup are used.

Validation with PYTHONPATH=backend/src:

```text
.venv/Scripts/python.exe -m unittest tests.runtime.test_loop_run_driver -v
  10.219s and 10.843s: all three stopped in fixture setup; RunService did not
  share the original HealthGate. A first verifier-order diagnosis was incorrect.
  After constructing the fixture RunService with that original gate:
  3 tests, 113.530s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.integration.test_run_driver_boundaries.RunDriverBoundaryTests.test_legacy_profile_and_foreign_verifier_refuse_before_creating_tasks tests.integration.test_run_driver_boundaries.RunDriverBoundaryTests.test_paused_idle_holds_ingress_without_giving_loop_maintenance_access tests.integration.test_run_driver_retirement.RunDriverRetirementTests.test_cancelled_paused_loop_retires_repeatedly_without_replacing_cancelled_outcome tests.integration.test_run_driver_retirement.RunDriverRetirementTests.test_cancelled_loop_cannot_retire_before_original_shielded_turn_finishes -v
  4 tests, 47.684s, OK, no skips.
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/run_driver.py
  Success; scoped diff check passed.
```

No production check was relaxed for those fixture failures. All commands
ended. Only run_driver.py, its runtime-discovered test and these two documents
are committed. No independent review, new-mode retry, full Owner/profile
selection, public or installed-generation acceptance is claimed. Other owners'
in-progress model_retry files are preserved. No migration, dependency, secret,
paid request or distribution changed. The overall A objective remains active.

## A84: Durable Retry Decisions In Logical Mode

ModelRetryService now accepts the exact logical graph/state7 only with the
ATTEMPT_V1 Gateway. Its original stopped polling and active checkpoint proof
remain required. Before reading or replaying a retry receipt it verifies the
hash-checked RunLimits and the original logical preparation receipt through
Gateway._attempt_limits. A committed retry cannot outlive missing or corrupt
original preparation evidence.

Decision admission keeps the original owner/claim, retirement, latest attempt,
source/input and control checks. Budget-mode Runs retain their seven-limit
behavior. Loop-only retry has no cumulative attempt/token/time/deadline cap;
safe-integer accounting capacity and the original per-attempt timeout still
apply. The same step can retry beyond attempt 100 without consuming a new
logical ordinal. Original backoff remains mandatory, and ready does not bypass
Gateway's final reserve/send checks. RunDriver uses the durable retry resolver
for logical mode instead of the legacy boolean readiness path.

Four focused tests passed in 64.246s: actual offline attempt101 retires, commits
wait, replays without time/source admission, then resolves ready and sends
attempt102 on the same step/input; one logical step remains. The first hundred
retirements and graph positions are explicit storage/unit fixtures. Missing
logical preparation faults even during retry replay; a missing budget account
cannot be bypassed by changed input; mixed protocol/graph and numeric accounting
capacity are refused. Their source facade binds the original scheduler and
source checker, matching the existing focused receipt fixture; it is not a
production AgentSourceService composition.

Two actual retained-driver cases passed in 111.605s. Both use the actual logical
graph, AgentSourceService, role preparation/adoption, Gateway, offline
ChatModels, coordinator active retry proof and original loop/watch tasks:

- Wait/poll/rebuild preserves checkpoints, receipts and accounting before due.
  At the original retry_at, retry reuses step1 and input, then actor uses step2.
  Three attempts retire, two logical steps remain, and N+1 ends in exactly one
  failed/not_run result with claim release.
- While waiting, actual pause and guidance preserve the original attempt.
  Continue before due records superseded and applies the input; a new planner
  consumes step2, with no refund of step1 and no request to retry the old step.
  N+1 reaches the same original-owner terminal path, all segments settled.

Initial Run creation and start-time profile configuration remain the explicit
A82 fixture. No production FrozenRunProfile/AgentExecutionOwner selection or
public creation/observation is claimed by these tests.

Validation with PYTHONPATH=backend/src:

```text
.venv/Scripts/python.exe -m unittest tests.runtime.test_loop_model_retry -v
  First run: 4 setup errors in 64.355s. Reused GenericContextSourceService lacked
  the scheduler-bearing facade required by the focused retry fixture.
  Corrected fixture: 4 tests, 64.246s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.runtime.test_loop_retry_driver tests.runtime.test_model_retry tests.integration.test_architecture -v
  23 tests, 84.860s; 21 old retry/architecture tests passed. Both new tests failed
  because their extra checkpoint inspection competed with the retained driver's
  original read, correctly producing GRAPH_OWNER_ACCESS_BUSY.
.venv/Scripts/python.exe -m unittest tests.runtime.test_loop_retry_driver -v
  After observing the original driver's read instead of issuing another:
  2 tests, 111.605s, OK, no skips.
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/model_retry.py backend/src/devflow/runtime/run_driver.py
  Success, two source files. Scoped diff check passed.
```

Thus six new and 21 existing cases passed across the stated final groups;
this is not a claim of one all-green combined invocation. Neither fixture
repair weakened production admission/ownership. The review subagent again
received an empty task and did no work, so no independent review is claimed.
All commands ended. Only two production files, two runtime-discovered tests
and these two A status documents are committed. No migration, dependency,
secret, paid request, public capability or distribution changed. B111 7d36888
separately verifies last-allowed-report finalization, and was not rerun here.
Production profile/Owner selection and new creation/observation remain next;
the overall A objective continues.

## A85: Real Logical Run Creation And Profile

`contracts.logical_run_v1` and `schemas/logical-run-v1/run.schema.json` add an
independent `logical-run.v1` request, frozen in contract release 2.10.0. Its
closed shape contains text, controlled_local, the exact ModelConfig including
configuration_ref, explicit loop_only.v1/max_loops and optional ordered source
message IDs. The document bound is 128 KiB, with a positive exact safe-integer
limit. Old v2 creation and the new request reject each other; budget, deadline,
credentials and caller-selected graph/profile are not request fields. Existing
HTTP bounds/routes/capabilities are unchanged.

FrozenRunProfile.create requires an explicit loop_policy=None to build schema
version2. This variant has no LoopPolicy document and requires exactly
devflow-run-graph-loop-only-v1/state7 plus langchain_attempt_v1. It retains the
original provider, catalog, role instructions, acceptance requirements, model
capacity and per-call output/timeout settings. Version1 retains its original
LoopPolicy bytes and old request checks; it cannot silently select the logical
graph. A profile is configuration, not authorization to execute.

RunService.prepare_profiled/create_profiled reuse the actual preflight and
creation transaction. They select the new branch only from the validated
contract_version. The original workspace, catalog availability, provider head,
source eligibility, active-session exclusion and issuer/body checks remain.
Run configuration schema2 and execution-policy schema2 contain execution_limits
and no budget; both SQL budget_limits and deadline_at are NULL. Original text,
ordered source versions, hashes, profile, policy, queued Run, creation events
and idempotent receipt commit together. No claim, graph or model operation is
started. Migration0036 already admits this exact form; no new migration is used.

Original receipt replay precedes current-profile selection and external reads,
including after provider revocation or an empty current profile registry.
Changing max_loops or reusing the key for a legacy request conflicts. Reopening
the service reads the original profile/configuration, including after the
provider head changes. A source StorageError injected after staging the initial
message rolls back all creation facts and faults the shared health gate.

Validation (PYTHONPATH=backend/src for backend modules):

```text
.venv/Scripts/python.exe -m unittest contracts.tests.test_logical_run_v1 tests.runtime.test_logical_runs -v
  First smoke: 18 tests, 27.549s, OK. Six old tests were also discovered through
  an imported TestCase; switched to a module import to avoid duplicate discovery.
.venv/Scripts/python.exe -m unittest contracts.tests.test_logical_run_v1 tests.runtime.test_logical_runs tests.runtime.test_runs tests.runtime.test_run_profiles tests.runtime.test_profiled_runs tests.integration.test_architecture -v
  Final: 54 tests, 123.401s, OK, no skips (13 new, 41 existing).
.venv/Scripts/python.exe -m contracts.freeze 2.10.0
.venv/Scripts/python.exe -m contracts.check --base-ref dccb418
  200 tests, 10.850s, OK; 33 schemas, OpenAPI and 12 immutable baselines.
.venv/Scripts/python.exe -m mypy --no-incremental contracts/logical_run_v1.py backend/src/devflow/runtime/run_profiles.py backend/src/devflow/runtime/runs.py
  Success, three production files. Scoped diff check passed.
```

The creation tests use actual RunService/SQLite/catalog registration and the
production profile factory; only workspace observation/tool definitions are
explicit fixtures. They do not insert a Run/configuration directly, select an
Owner, call the SDK, or claim native tool/installed generation acceptance.
Historical source and tool-disable refusal, schema/graph mixing, exact numbers,
UTF-8/duplicate members, original source order, rollback and no-I/O replay are
covered. The review subagent received an empty task and did no work; there is
no independent review claim. No dependencies, tool catalogs, old baselines,
secrets, paid requests or distributions changed.

Next integration is explicit logical-profile configuration in AgentRuntime/
AgentLedger and an ATTEMPT_V1 production Owner with the original loop-limit
reader. Public prepare/send/observation and A2 technical invocation deadlines
remain separate outstanding work. B111 7d36888 supplies independent last-report
finalization evidence on the earlier fixture and was not rerun. All commands
ended before this round's commit; the overall A objective remains active.

## A86: Original Execution Owner And Real Profile Configuration

AgentExecutionOwner now accepts an explicit constructor model_protocol. The
default retains GENERIC_V2/profile1; ATTEMPT_V1 accepts only profile2 and the
exact logical graph/state7. Construction fixes the whole service family,
including the actual Gateway, compiler, original coordinator and stopped
loop-limit reader. It does not switch a live owner or choose a protocol from
an HTTP request. The reader requires the original DurableGraphAdapter/saver.

AgentRuntime.configure_from_run reads the actual immutable profile and creates
the original four role configurations and exposure. Profile2 requires no
LoopPolicy and the ATTEMPT_V1 Gateway; profile1 retains the original policy.
AgentLedger stores an explicit loop_only.v1 marker with the original limits
hash and max_loops in agent_configurations, with no agent_loop_states row.
Original configuration replay creates no new facts, exposure or model work.

The new integration fixture delegates only platform/storage/response setup to
the existing Owner fixture. It creates the Run through A85's real profile
factory and RunService before constructing the production Owner. It does not
insert a Run/configuration or replace configure_from_run. Windows BackendOwner,
both SQLite stores, source/role services, actual offline ChatOpenAI, retained
Driver/Supervisor and original finalizers are exercised. The original scheduler
and activity clocks are retained; this is not new timing accuracy evidence.

Already completed validation, PYTHONPATH=backend/src:

```text
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_execution_owner.LogicalExecutionOwnerTests.test_default_owner_refuses_logical_profile_before_any_claim_or_request tests.integration.test_logical_execution_owner.LogicalExecutionOwnerTests.test_logical_owner_refuses_legacy_profile_and_unintegrated_native_tools tests.integration.test_logical_execution_owner.LogicalExecutionOwnerTests.test_logical_profile_cannot_be_reconfigured_with_legacy_loop_policy -v
  3 tests, 29.773s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_execution_owner.LogicalExecutionOwnerTests.test_created_run_uses_original_profile_and_reaches_limit_with_two_actual_requests tests.integration.test_logical_execution_owner.LogicalExecutionOwnerTests.test_original_cancel_keeps_claim_until_actual_transport_cleanup -v
  2 tests, 136.170s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.runtime.test_agent_ledger.AgentLedgerTests.test_semantic_plan_acceptance_restart_and_candidate_never_terminalize tests.runtime.test_agent_ledger.AgentLedgerTests.test_loop_cas_duplicate_and_restart_keep_original_counts tests.integration.test_execution_owner.ExecutionOwnerTests.test_construction_never_starts_queued_work_and_empty_cleanup_changes_no_facts tests.integration.test_execution_owner.ExecutionOwnerTests.test_partial_configuration_retries_original_claim_and_retained_driver tests.integration.test_architecture -v
  8 tests, 28.624s, OK, no skips.
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/agent_ledger.py backend/src/devflow/runtime/agent_runtime.py backend/src/devflow/runtime/execution_owner.py
  First run rejected a concrete reader constructor at the GraphPort factory
  boundary. The explicit original-adapter wrapper fixes this; final strict3 OK.
```

Two actual requests consume two logical steps and 40 tokens; N+1 reaches the
typed gate and the original failure service produces one failed/not_run result
and releases the claim. Delayed transport close retains the original claim and
reservation; original cancellation settles and retires once after cleanup.
The last-allowed-report consumer completed through the production Owner and
retained Driver: planner/actor/evaluator/reporter use exactly four attempts and
80 tokens, the fourth report reaches formal succeeded/not_run, one registered
projection contains the expected original report bytes/hash, one run.finished
event and result remain, and the original claim is released. No fifth step,
legacy loop counter or failure receipt is created; original Driver/Owner
re-entry changes no facts or HTTP calls.

```text
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_execution_owner.LogicalExecutionOwnerTests.test_last_allowed_report_finishes_through_original_owner_without_an_extra_step -v
  First run: 336.144s, error after successful terminal/accounting assertions.
  The test incorrectly queried command_receipts with the Run-scoped rows helper;
  that table has no run_id. Changed only the assertion to the original failure
  scope, and read the result through its registered projection reference.
  Final: 1 test, 303.945s, OK, no skips; original 360s wait unchanged.
```

All six new cases and eight selected existing cases passed in the stated
groups, not one combined invocation. All commands ended before commit.

This owner currently refuses nonempty logical actor_tools with
EXECUTION_LOGICAL_TOOLS_UNAVAILABLE before claiming or requesting. The tool
Gateway and observation accounting still need their explicit mode consumers.
There is no new public generation/observation/CLI capability or desktop package.
No independent review is claimed: the review subagent received an empty task
and did not run commands or edit files. No migration, dependency, tool version,
real credential or paid request changed. The overall A objective remains active.

### A2 Tool Deadline Integration Handoff

The stable helper is `infrastructure.sqlite.repositories.accounting.read_run_limits(reader, run_id)`. It
checks the original configuration hash and its SQL budget/deadline projections.
Use require_time(now) for the optional cumulative deadline, and
invocation_deadline(now=..., timeout_ms=original_definition_timeout) for the
frozen ReservedInvocation string. Budget mode returns its original deadline
bytes; loop_only.v1 derives only that call's technical deadline. Do not persist
a fabricated Run deadline or re-admit a model step while settling a tool.

A2 owns tools._basis/_execute_call/_finish, patches._running and
processes.verify_reservation plus their focused consumers. A1 retains
AgentLedger._observation_basis, Owner/profile selection and shared releases.
The A85 create_profiled path is the real creation fixture; no SQL-edited Run or
invented budget is needed. Original reservation, approval, source, retirement,
unknown effects, cancellation and per-call timeout rules remain in force.

Reserve fresh native versions read8/patch6/process5 for this integration,
beyond isolated f71a24d's read7/patch5/process4. A2 should keep the candidate
isolated until its exact source digests and compatibility evidence are ready;
do not replace shared read5 or rewrite old ToolRefs. Additional isolated
observation/text catalogs affected by the shared tools.py digest need their own
next exact versions in A2's candidate, not an implicit union into the desktop
profile. Catalog installation remains disabled by default. A1 will explicitly
consume the final candidate and enable a new profile in a later round.

B114 separately owns the three loop-only deadline consumers in human.py and
inputs.py after a real question-path NULL deadline failure. A1 will consume its
stable narrow fix and evidence; those files are not part of A86 or A2's tool
assignment. No question-chain acceptance is inferred from this semantic test.

## A87: Logical Generation Over The Original Authenticated Transport

Contract release2.11.0 adds desktop-generation.v2. Its independent schema and
codec accept logical-run.v1 inside PrepareRequest/PreparedGeneration, both
explicitly marked contract_version=desktop-generation.v2. Model summaries
require langchain_attempt_v1; original provider/model/source/instance bindings
and exact integer checks are shared with the unchanged v1 semantics. There is
no fake budget, cumulative deadline or silent adapter/graph selection.

The common IntentReference/ConfirmRequest/ResolveRequest/RevokeRequest/status
and fixed Error shapes reference their immutable v1 definitions. Generation
status's Run remains the original queued receipt, not today's RunSnapshot.
Request limit stays16KiB, response256KiB and printable non-space ASCII secret
1..4096 bytes; no body truncation or global HTTP limit change is made.

GenerationService(..., contract_version="desktop-generation.v2") requires the
original ATTEMPT_V1 execution owner; the default service requires GENERIC_V2.
GenerationApi binds this original service to desktop-generation.v2 and only
POST /desktop-generation/v2/{prepare,confirm,resolve,revoke}. The shared server
uses its existing authenticated dispatch/body-clearing/error path. Old paths
and request versions are refused, and a v1 intent cannot be installed/resolved
through the v2 service. The intent's original BackendOwner instance stays
distinct from the current authenticated desktop connection.

The same retained control task performs original confirmation transaction,
single credential installation and start_confirmed. Confirmation is the
trusted main's exact user send intent, not a requirement to display a per-Run
dialog. The stored field names/old receipts retain their existing identities.
No renderer-provided scope or successful profile/probe is itself authority.
Secretless resolve never starts, renews or installs; lost memory cannot be
reinstalled from the durable receipt, and unknown submission cannot be resent.

Validation (PYTHONPATH=backend/src for backend modules):

```text
.venv/Scripts/python.exe -m unittest contracts.tests.test_desktop_generation_v1 contracts.tests.test_desktop_generation_v2 tests.api.test_logical_generation -v
  22 tests, 61.378s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.api.test_logical_generation.LogicalGenerationHttpTests.test_protocol_capability_auth_and_limits_refuse_before_any_mutation tests.api.test_logical_generation.LogicalGenerationHttpTests.test_committed_reply_loss_keeps_original_logical_receipt_and_revoke tests.api.test_generation tests.integration.test_generation.GenerationTests.test_prepare_replay_and_start_failure_preserve_only_original_receipt tests.integration.test_generation.GenerationTests.test_revoke_unused_and_consumed_uses_current_version_not_historical_receipt tests.integration.test_generation.GenerationTests.test_corrupt_original_receipt_and_source_sql_fault_close_shared_owner tests.integration.test_generation_shutdown.GenerationShutdownTests.test_shutdown_rechecks_inventory_after_original_confirmation_worker tests.integration.test_architecture -v
  After adding mixed-intent/route and lost-memory/reinstall assertions:
  12 tests, 87.529s, OK, no skips.
.venv/Scripts/python.exe -m mypy --no-incremental contracts/desktop_generation_v1.py contracts/desktop_generation_v2.py backend/src/devflow/runtime/generation.py backend/src/devflow/api/generation.py
  Success, four production modules.
.venv/Scripts/python.exe -m contracts.freeze 2.11.0
.venv/Scripts/python.exe -m contracts.check --base-ref aa59c4b
  207 tests, 10.777s, OK; 34 schemas/OpenAPI/13 immutable baselines.
```

The actual Windows/socket fixture uses A85 creation, A86 production Owner,
original SQLite/saver/intent/credential services and an offline ChatOpenAI
transport. Commit-then-disconnect retains the original queued receipt and
one worker, rejects secret resend, and permits current-version revoke. The
start-failure case explicitly injects the start refusal. The separate real
start consumer enters one model request; original shutdown blocks the slot,
retains claim through delayed transport close, then produces cancelled/not_run
and releases the credential/claim once. Durable rows/artifact bytes contain
neither the fake secret marker nor its hash; no real credential is accessed.

All commands ended and scoped diff check passed. No independent review is
claimed. No migration, dependency, tool catalog, old schema/baseline or desktop
package changed. Normal CLI/bootstrap still declares only the existing mode:
new logical observation/SSE, selected profile/CLI activation and A2's tool
deadline consumers remain necessary before exposing a usable desktop chain.
This is a released backend protocol and explicitly composed socket consumer,
not installed Electron/native-tool or full G3 acceptance. A's goal continues.

## A88: Logical Snapshots And Contiguous Mixed Events

Contract2.12.0 adds logical-observation.v1, independently composed with
LogicalObservationApi(original_session, RunQueries(original_database)) and
DesktopHttpServer(..., logical_observation=api). The same session must declare
logical-observation.v1. run.observe/generation alone does not enable it, and
normal bootstrap/CLI has not yet been changed to declare this capability.

GET /logical-observation/v1/runs/{id} returns an explicitly versioned snapshot
with original Run/HITL/input/message/tool/change facts and run-accounting.v1
under accounting instead of budget. The original read-only SQLite transaction,
pagination/cursor authentication and lifecycle/provenance validators are shared.
The accounting read verifies original config hash/projections and ledgers, never
samples a clock or mutates a reservation. Its limits_ref is the original config
hash; logical_steps counts preparations, model_attempts counts reservations,
not ordinal or HTTP sends. Repeated waiting/retry does not consume another loop.

GET /logical-observation/v1/runs/{id}/events uses the same original durable seq
for schema2 lifecycle events and schema3 accounting.updated. Both are checked
explicitly; budget.updated/unknown events are refused. Every accounting payload
must bind the original Run/config hash/max_loops; future event Run versions are
rejected. Both old and new readers reject the opposite Run mode even for empty
pages. HTTP409 RUN_OBSERVATION_PROTOCOL_MISMATCH never grants migration/recovery.

Snapshot limit remains4MiB, event JSON256KiB-6, frame1MiB and server page32.
Snapshot query grammar remains the frozen getRun grammar (limit1..100, default50,
three collection cursors); SSE uses after_seq/Last-Event-ID with original cursor
rules. Inputs/messages/artifacts remain their existing independent v2 routes.
Errors use the original v2 ErrorResponse even for header/auth/framing failures.
Bad source JSON/schema/SQL/config binding faults shared health. After SSE headers,
a bad later event only closes the stream; it neither emits another response nor
advances a fabricated cursor. Original server stream capacity/close worker waits
are reused, and there is no separate event bus or snapshot-specific write owner.

Validation (backend commands use PYTHONPATH=backend/src):

```text
.venv/Scripts/python.exe -m unittest contracts.tests.test_logical_observation_v1 tests.api.test_logical_observation tests.api.test_observation -v
  14 tests, 22.397s, OK, no skips (before the extra live-corruption case).
.venv/Scripts/python.exe -m unittest tests.api.test_logical_observation.LogicalObservationHttpTests.test_live_stream_ends_on_foreign_accounting_binding_without_emitting_or_skipping_it -v
  1 test, 6.302s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_observation_owner -v
  1 test, 37.884s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.runtime.test_queries tests.api.test_server tests.api.test_artifact_listing tests.integration.test_architecture -v
  30 tests, 53.093s, OK, no skips.
.venv/Scripts/python.exe -m mypy --no-incremental contracts/logical_observation_v1.py contracts/api.py backend/src/devflow/runtime/queries.py backend/src/devflow/api/logical_observation.py backend/src/devflow/api/observation.py backend/src/devflow/api/server.py
  Success, six production modules after final production edits.
.venv/Scripts/python.exe -m contracts.freeze 2.12.0
.venv/Scripts/python.exe -m contracts.check --base-ref 5d6306c
  210 tests, 10.759s, OK; 35 schemas/OpenAPI/14 immutable baselines.
```

The HTTP tests use actual A85 creation/configuration plus real SQLite and
authenticated sockets. They prove concurrent commits cannot split a snapshot,
uncommitted events stay invisible, mixed sequences resume exactly, capability/
mode/cursor failures make no writes, and corrupted sources fault before headers
or terminate a live stream without skipping. The actual Windows owner consumer
uses A85/A86, one offline ChatOpenAI request, original driver/supervisor and held
transport close: reservation/claim remain while cancelling; original retirement
produces one cancelled/not_run result, clears reservation/claim, and final SSE
matches every original durable row. It does not run another full four-role chain.

Initial test-only failures are retained in this record: the first16-test run
34.581s imported the fixture TestCase and unnecessarily discovered its8 tests;
POST omitted Content-Type (415 correctly preceded method405), legacy creation
used the already-active session, and corruption injection hit the immutable
configuration trigger. Fixed only fixture imports/headers/session/injection.
The first owner run32.262s failed its whole-DB equality assertion because the
original active watcher legitimately ticked between two reads. Final tests use
per-snapshot facts while active and exact no-write replay after original watcher
retirement; no clock policy or timeout was changed. All original resources joined.

No independent review is claimed: a delegated reviewer received an empty task
and did no work. No migration/dependency/catalog/real credential/paid request or
desktop package changed. B1142379af5 separately fixed the three Human/Input NULL
deadline consumers and is stable; A88 does not repeat that question matrix.
Next: explicit logical desktop preset/CLI activation and A2 tool deadline/new
catalog integration. No full installed desktop/native-tool/G3 acceptance yet.
All A88 commands have ended; scoped diff check passed. Only this round's exact
15 owned paths are included, with other chats' changes and staged state retained.

## A89: Explicit Logical Desktop Profile Registration

Contract2.13.0 adds desktop-profiles.v2. Trusted composition uses
DesktopProfileRegistry(original_database, health, lease, installed_catalog,
metadata, logical=True), then DesktopProfilesApi(original_session, registry,
contract_version="desktop-profiles.v2"). The default remains the original
budget registry/v1 API. Dynamic current_on_prepare additionally requires the
original intent loader and matching ATTEMPT_V1 execution owner. This round
does not change compose_desktop_execution, bootstrap or normal CLI flags.

New registration builds desktop-readonly-logical-v1: FrozenRunProfile schema2,
devflow-run-graph-loop-only-v1/state7 and langchain_attempt_v1, retaining exact
supplied catalog/ToolRefs, provider binding, original role instructions and
technical output4096/timeout60/tool-call4/context bounds. It has no LoopPolicy,
budget, cumulative deadline or preset max_loops. The request chooses its actual
max_loops later through logical-run.v1. PlanRequirements.max_steps remains the
bounded plan document capacity, not a cumulative execution-loop gate.

The original SQLite transaction, provider CAS/head, in-use check, receipt scope,
canonical proposal and source classification are reused. Same key/body replay
precedes the selected current policy even across modes: a logical API may
return the exact old budget receipt. Only an explicit CAS next version changes
policy; neither historical bytes nor old Run configurations are rewritten.
snapshot validates all current managed source records before filtering to its
own mode; opposite-mode profiles are not selected or silently upgraded. The
total current-head bound spans both modes. Invalid stored FrozenRunProfile
shape now becomes DESKTOP_PROFILE_RECORD_CORRUPT/shared storage_fault even if
the malformed record would otherwise be excluded by mode.

The seven authenticated POST paths are:

```text
/desktop-profiles/v2/register
/desktop-profiles/v2/resolve-register
/desktop-profiles/v2/revoke
/desktop-profiles/v2/resolve-revoke
/desktop-profiles/v2/get
/desktop-profiles/v2/list
/desktop-profiles/v2/history
```

Request/proposal/CAS/receipt/fixed error definitions reuse immutable v1.
Responses explicitly carry contract_version=desktop-profiles.v2 and
registration_mode=loop_only.v1; each original record carries limits_mode as
budget.v1 or loop_only.v1. The digest still hashes the full persisted profile,
not this summary. Read/list/history include original mixed-mode records and
revoked heads. v1 refuses a logical record with409
DESKTOP_PROFILE_PROTOCOL_MISMATCH without faulting healthy source storage.
Successful registration/replay is not mode conversion, activation or a Run
grant. Resolve is read-only; absence does not prove an in-flight writer failed,
and does not authorize an automatic new key, other route or repeated mutation.

Capability desktop-profiles.v2 is independent of generation/observation and
v1 profiles. Request16KiB/response256KiB/page50 bounds remain. Pagination counts
the complete versioned envelope, including the final null cursor, before
accepting a record. Remaining records follow the last actually returned key.
HTTP framing/auth errors retain the original desktop envelope; domain errors
retain {error_code}. Original cancellation/worker/lifecycle ownership is reused.

Validation (backend commands use PYTHONPATH=backend/src):

```text
.venv/Scripts/python.exe -m unittest tests.runtime.test_logical_desktop_profiles tests.runtime.test_desktop_profile_preset tests.runtime.test_desktop_profiles -v
  24 tests, 192.705s, OK, no skips.
.venv/Scripts/python.exe -m unittest contracts.tests.test_desktop_profiles_v2 tests.api.test_logical_profiles -v
  Initial10 tests, 30.682s:9 passed,1 test-fixture failure (GET with a body).
  Corrected only the GET request to empty body; added a source SQL consumer.
.venv/Scripts/python.exe -m unittest tests.api.test_logical_profiles.LogicalProfilesHttpTests.test_explicit_protocol_capability_and_closed_requests_precede_mutation tests.api.test_logical_profiles.LogicalProfilesHttpTests.test_actual_source_sql_failure_faults_health_without_disclosing_details tests.api.test_desktop_profiles tests.runtime.test_desktop_profile_intents -v
  17 tests, 172.379s, OK, no skips. Covers the corrected and added cases.
.venv/Scripts/python.exe -m unittest tests.integration.test_architecture -v
  4 tests, 1.276s, OK, no skips.
.venv/Scripts/python.exe -m mypy --no-incremental contracts/desktop_profiles_v2.py backend/src/devflow/runtime/desktop_profile_preset.py backend/src/devflow/runtime/desktop_profiles.py backend/src/devflow/api/profiles.py
  Success, four final production modules.
.venv/Scripts/python.exe -m contracts.freeze 2.13.0
.venv/Scripts/python.exe -m contracts.check --base-ref f7bc5fb
  215 tests, 11.131s, OK;36 schemas/OpenAPI/15 immutable baselines.
```

Actual SQLite/HTTP evidence covers old receipt replay, explicit policy upgrade,
mixed history, mode/capability refusal, byte-exact48+1 tail pagination, rollback
after original receipt staging, current logical Run blocking replacement and
revocation, source fault classification, and repeated HTTP cancellation while
the original committed worker retains the lifecycle/lease. Run creation uses
the real registered preset and RunService.create_profiled, with fixture-owned
workspace identity observation; it does not dispatch an Owner, SDK or tool.
No real credential, model HTTP request, tool invocation or paid work occurred.

Independent review is not claimed: delegated task delivery was again empty,
and the reviewer ran no commands. All commands have ended; scoped diff check
passed. Only13 owned paths belong to this round. No migration, dependency,
native catalog, legacy baseline or desktop package changed. Current native
definitions are only fixture registration inputs here, not logical execution
approval. A2's isolated read8/patch6/process5 deadline integration is pending;
normal logical desktop activation must use its exact stable catalog and original
owner integration, not reinterpret this round's old fixture ToolRefs. A1 next
owns that explicit CLI/bootstrap/profile activation and observation/control
assembly. The full A goal and installed/native-tool/G3 evidence remain open.

## A90: Original Logical Owner With Native Reads

A2's ba1e70e50d50146b49088d85990c07a1f127ce52 was integrated explicitly as
c073b90 (13 A2 paths). It releases read8/patch6/process5 and the five original
tool/journal limit consumers described in session-a2-loop-only-tools.md. The
observation/text candidates are not merged. Installation remains disabled by
default; no existing profile or Run is rewritten. A90 only composes native
reads in AgentExecutionOwner, not patch/process execution or new CLI policy.

AgentLedger._observation_basis now reads the original hash-checked RunLimits
and applies its optional deadline. The original completed-group accounting
still checks health, authorization, owner, claim, current sources and adopted
results; it does not re-admit a new action after a pause. The logical Owner's
temporary blanket rejection of actor_tools is removed. Original exact profile,
ToolRef, registry availability, handler and implementation digest checks remain;
a missing native binding still refuses before any claim or request.

The new actual consumer creates the Run through create_profiled and uses the
original BackendOwner, SQLite stores, Windows workspace, AgentExecutionOwner,
RunDriver, logical graph and langchain_attempt_v1/OpenAI transport. Two offline
requests produce the plan and original native read call. At max_loops=2, the
last allowed actor step completes that physical read, original result adoption,
group result and observation verification. The original root checkpoint retains
the exact group/evidence and ready result. N+1 returns ModelLoopLimit without a
third HTTP request, step or attempt, then the original finalizer commits one
failed/not_run result and releases the claim. Repeated driver/tool result reads
and terminal-handle release leave the business dump unchanged.

Budget/deadline configuration projections stay NULL. Logical accounting still
uses the existing budget_accounts storage table for measured consumption and
reservations: two steps, two retired attempts,40 tokens and zero reservations.
There are no legacy agent_loop_states/events and no call to the old LoopPolicy
gate. The observation spy delegates to the original method; no model, tool,
source, graph or finalization service is replaced by a success stub. The active
clock is unchanged. Actual model transport is offline; no real credential or
paid/network provider call is made.

Validation (PYTHONPATH=backend/src):

```text
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_execution_read -v
  Initial1/132.493s: test incorrectly expected a legacy agent_loop_event.
  Second1/113.499s: corrected checkpoint proof passed; test then incorrectly
    expected no budget_accounts row, despite its retained accounting role.
  Final1/117.890s: OK, no skips. Only those test assertions were corrected;
    production code and the360s observation bound were not changed.
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_execution_owner.LogicalExecutionOwnerTests.test_logical_owner_refuses_legacy_profile_and_missing_native_binding tests.integration.test_logical_tool_gateway.LogicalReadGatewayTests.test_null_deadline_read_adoption_and_original_receipt_replay tests.integration.test_logical_tool_gateway.LegacyInvocationDeadlineTests.test_budget_mode_keeps_original_invocation_deadline_bytes tests.runtime.test_observation_pause -v
  4 tests,78.220s, OK, no skips.
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/agent_ledger.py backend/src/devflow/runtime/execution_owner.py
  Success, two final production modules.
```

A2's31 focused tests and strict6 evidence remain in its handoff; they were not
all repeated. Merged tools/patches/processes resource hashes match that report.
run_limits.py has the same Git content and normalized text but LF in this main
checkout versus CRLF in A2's isolated checkout. Its actual main SHA256 is
9b65961c7cc151371b63c954b2de150de42c032da13dc5cbe1b3be20918f7742.
These local native definitions are therefore not claimed byte-interchangeable
with A2's previously installed test definitions. The new original Gateway and
Owner tests use definitions built from the actual main resources. No source
normalization or same-version overwrite was introduced. A packaged build still
requires its own exact resource/profile verification.

All commands and original resources finished. Scoped diff check passed. No
independent review is claimed: delegated task delivery was empty and performed
no review. The follow-up A1 commit contains only six owned paths. No contract,
migration, dependency or desktop package changes belong to that commit. Next is
explicit logical desktop composition/normal CLI activation with generation.v2,
profiles.v2 and logical observation, preserving old versions and original
shutdown ownership. Broader tools, installed execution and full A/G3/G4 remain
open.

## A91: Normal Logical Desktop CLI And Bootstrap

The normal source CLI now supports an explicit logical read-only mode:

```text
python -m devflow --desktop --data-dir <absolute-owned-directory> --owner-fd 3 --desktop-logical-agent
```

This is the original main-owned child protocol, not an interactive shell
command: main supplies the private v2 startup frame and fd3 liveness pipe.
The new flag and --desktop-readonly-agent are mutually exclusive and require
the original owner descriptor before storage is opened. Metadata-only startup
remains the default. No startup schema, secret environment inheritance,
arbitrary configuration path or dependency changes were introduced.

DesktopExecutionOptions now explicitly selects ModelProtocol.ATTEMPT_V1 or
the default GENERIC_V2. Composition checks the same original registry/database/
health/lease/catalog and initial profile snapshot, including its limit mode.
Logical profiles require schema2 and devflow-run-graph-loop-only-v1/state7;
legacy profiles retain schema1 and their existing graph selection. The Owner
receives this exact protocol. Neither path rewrites profiles or checkpoints.

The logical CLI uses A89's current logical profile loader and the integrated
read8 bindings. Only pristine initial catalog entries are enabled; later
operator disable/revoke remains an explicit refusal. Initial availability
evidence names desktop-readonly-logical-v1 and original_main_send. Registration
does not create a Run or read a credential. The actual main send authorizes its
original intent; the backend does not require or invoke a per-Run dialog.

The original DesktopSession declares desktop-profiles.v2,
desktop-generation.v2, logical-observation.v1 and run.control. The existing
metadata/workbench/artifact capabilities remain for original history. Logical
snapshot/SSE is explicitly bound to the existing LogicalObservationApi; the
old getRun route rejects a logical Run with RUN_OBSERVATION_PROTOCOL_MISMATCH.
The six same-Run controls reuse original Run-only receipt shapes and owners.
No run.recover, new-Run retry, patch/process execution or machine validation
capability is implied. Legacy startup declares its original v1 domains only.

Two distinct validation layers passed. A real Node parent launches the original
Python CLI with fd3 and HMAC-verified v2 Listening, registers a canonical v2
profile, prepares/revokes an unused logical intent, exits safely and reopens
the same exact profile/receipt/intent. No credential or model send occurs in
that child test, and its audit guard rejects non-loopback connections. The
existing 20-second child listening gate is unchanged.

A separate actual run_desktop/socket consumer selects logical mode, registers
and prepares through HTTP, uploads one fake credential and starts the original
LangChain attempt Owner/Driver. Listening output is captured by the test and
the model HTTP transport is offline. It validates logical accounting and every
received schema2/schema3 SSE frame, pause/continue/guidance, active profile
replacement/revoke refusal, cancellation and historical secretless resolve.
Repeated bootstrap cancellation retains the original transport close worker,
claim and directory lease with no formal result until cleanup is released.
Then one cancelled/not_run result commits, reservations and claim are released,
and one request/close remains. Fake secret and its hash are absent from business
storage and artifacts. No real secret or paid provider call occurred.

Validation (PYTHONPATH=backend/src):

```text
.venv/Scripts/python.exe -m unittest tests.runtime.test_logical_desktop_policy tests.runtime.test_desktop_readonly tests.integration.test_logical_desktop_bootstrap -v
  8 tests,111.180s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_desktop_generation -v
  2 tests,48.511s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.integration.test_readonly_desktop_bootstrap tests.integration.test_dynamic_desktop_generation tests.integration.test_architecture -v
  8 tests,82.773s, OK, no skips.
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/desktop_execution.py backend/src/devflow/runtime/desktop_readonly.py backend/src/devflow/bootstrap.py backend/src/devflow/__main__.py
  Success, four final production modules.
```

The old CLI fixture now derives its native version from the actual returned
catalog instead of asserting obsolete read5. The shared helper adds only the
explicit logical mode; metadata tests reject both generation/profile versions.
The self-reviewed production diff changes four composition/entry files. No
independent review is claimed. All commands and test resources ended, and the
scoped diff check passed. This round contains eleven owned paths only.

Actual source CLI and authenticated root/socket evidence do not constitute an
installed Electron end-to-end run. C must select the new flag and require its
exact capabilities, bind current profiles and credential sources, then consume
logical observation with the original main send/unknown/exit semantics. A90's
native read consumer is reused without repeating its model/tool matrix. Broader
tools, recovery, telemetry composition, installed delivery and full A/G3/G4
remain open; no release package or frozen protocol changed in A91.

## A92: Explicit Patch Binding In The Original Logical Owner

AgentExecutionOwner now accepts the optional trusted keyword
patch_binding: NativePatchBinding | None. The default remains read-only. A
patch binding requires ATTEMPT_V1, the exact original RunService patch allowlist,
and an identity distinct from every read binding. The original frozen profile
must select the exact ToolRef and required capabilities. At start, the original
catalog availability, handler and implementation digest are checked before a
claim or graph operation. A changed digest or omitted binding refuses.

The Owner constructs one PatchJournal from its original scheduler/RunService/
metadata/store, then passes that same journal to the existing Gateway and
ToolCycleService. No separate executor, approval path, reservation, writer,
cleanup task or ledger was added. The Gateway retains physical patch execution
and result registration under the original model-call mapping and consumed
Human approval. Owner stop/drain still waits on that original Gateway. Native
patch6 implementation resources, directory definitions and defaults are not
changed. A91 desktop options and both CLI presets remain read-only; this is the
explicit internal owner assembly needed before a later writing preset.

The new actual consumer uses create_profiled, the original registered Windows
BackendOwner, dual SQLite stores, logical Owner/RunDriver and two offline
LangChain OpenAI requests. The second and final allowed logical step produces
one native patch call. Before original approval consumption there is no tool
reservation or write. A real pause at after_wait preserves the settled approval
and exact recheck_after_wait checkpoint with the file unchanged and no patch
authorization. Continue on the same driver/watcher consumes the same original
facts and writes that exact file once. Original before/after artifacts retain
the real bytes; the call is succeeded/adopted and its full group is verified.

Only after that group is finished does N+1 return ModelLoopLimit. The original
finalizer records one failed/not_run result and releases the claim. There are
two completed/retired attempts, two logical steps,40 measured tokens and zero
reservations, with NULL Run budget/deadline and no legacy loop counters. The
original approval, mapping and attempts remain unchanged. Replaying approval,
tool result, driver result and terminal-handle release creates no new durable
facts or HTTP request. The real clock is retained. Model transport and secret
are offline fixtures, not paid/provider access or native desktop confirmation.

Validation (PYTHONPATH=backend/src):

```text
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_execution_patch.LogicalExecutionPatchTests.test_patch_binding_requires_original_allowlist_and_explicit_logical_mode tests.integration.test_logical_execution_patch.LogicalExecutionPatchTests.test_missing_patch_binding_rejects_before_claim_or_graph tests.integration.test_logical_execution_patch.LogicalExecutionPatchTests.test_mismatched_patch_implementation_rejects_before_claim_or_graph -v
  3 tests,32.690s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_execution_patch.LogicalExecutionPatchTests.test_last_actor_approval_pause_then_one_patch_precedes_model_loop_limit -v
  1 test,179.808s, OK, no skips.
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/execution_owner.py
  Success, one production module.
.venv/Scripts/python.exe -m unittest tests.integration.test_execution_owner.ExecutionOwnerTests.test_construction_never_starts_queued_work_and_empty_cleanup_changes_no_facts tests.integration.test_execution_owner.ExecutionOwnerTests.test_unsupported_profile_and_missing_binding_refuse_before_claim tests.integration.test_execution_owner.ExecutionOwnerTests.test_partial_configuration_retries_original_claim_and_retained_driver tests.integration.test_architecture -v
  7 tests,29.357s, OK, no skips.
```

The positive test checks exact journal identity and actual physical write plus
artifact bytes; it does not replace source/role/model/approval/ToolCycle or
finalization services with fixture decisions. Its wrappers only count/delegate
the real write and request a real pause before the original after_wait method.
A2's original fault/unknown/cancel journal evidence is reused, without rerunning
all catalog or provider matrices. Independent review is not claimed: the
delegated task arrived empty and executed no review. Process composition,
combined catalogs, public writing activation, installed approval and full
A/G3/G4 remain subsequent work.

All A92 commands and test resources ended. The scoped diff check passed; only
the Owner, its new logical patch consumer and these two A records are included.
Concurrent changes from other sessions remain outside this round.

## A93: Original Process Journal And Windows Job Lifetime

AgentExecutionOwner adds optional process_binding: NativeProcessBinding | None.
It requires ATTEMPT_V1, the original RunService's exact process allowlist and a
ToolRef distinct from read/patch bindings. Profile capability, availability,
handler and implementation checks still precede claim. The Owner constructs the
original ProcessJournal with WindowsExecutionBackend and that journal's real
committed-reservation verifier. The same journal is passed into the original
Gateway; ToolCycle uses its existing process approval path. This does not add a
second executor, call ledger or approval mechanism. Process5 and its immutable
source digest are unchanged. Direct foreground commands only are supported;
shells, public execution and the A91 read-only CLI remain outside this round.

Construction closes the unused process backend if later composition fails.
After stop, actual original graph/model/tool work must retire before backend
close begins. Close runs in a retained lifecycle task that joins its physical
thread despite repeated cancellation. Timeout returns false while retaining the
task; an unverified close retains the original backend for a later explicit
drain attempt. Capture refuses the pending/failed close, and ExecutionShutdown
includes it in the actual pending work inventory. A successful close is reused.
Physical cleanup does not manufacture or change an unknown persisted result.
Existing no-process drain behavior is preserved.

Two actual create_profiled/Windows BackendOwner/dual SQLite/logical Driver
consumers use two offline ChatOpenAI requests each. The positive case reaches
the final actor's real process approval, pauses after original consumption with
no process started, then continues the same driver/watcher. It starts exactly
one Windows Job, verifies PID/FILETIME, stopped tree, drained writers, exit0,
original stdout bytes and disposed resources. Only then does N+1 typed limit
finalize failed/not_run and release the claim. Two logical steps/attempts and
40 measured tokens remain, with zero reservations and NULL budget/deadline.
Original approval/mapping and result/driver replay remain unchanged.

The shutdown case starts an actual sleeping Python process. Desktop shutdown
stops that same Job, while a barrier retains the real output collector after
tree stop. Passive timeout/cancellation leaves Run cancelling, the started call,
claim and original worker in place; backend close has not begun. Releasing the
collector permits original result/disposal, one cancelled/not_run result and
claim release, followed by exactly one backend close. Replaying shutdown and
the original result produces no new facts or execution.

Validation (PYTHONPATH=backend/src):

```text
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_execution_process.LogicalExecutionProcessTests.test_process_binding_requires_original_allowlist_and_logical_mode tests.integration.test_logical_execution_process.LogicalExecutionProcessTests.test_missing_process_binding_refuses_before_claim tests.integration.test_logical_execution_process.LogicalExecutionProcessTests.test_changed_process_digest_refuses_before_claim tests.integration.test_logical_execution_process.LogicalExecutionProcessTests.test_backend_close_is_retained_through_timeout_and_repeated_cancellation tests.integration.test_logical_execution_process.LogicalExecutionProcessTests.test_unverified_backend_close_refuses_and_retries_original_backend -v
  5 tests,58.207s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_execution_process.LogicalExecutionProcessTests.test_failed_composition_closes_original_unused_backend -v
  1 test,10.170s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_execution_process.LogicalExecutionProcessTests.test_last_actor_process_approval_pause_and_original_job_finish_before_limit -v
  Final 1 test,193.320s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_execution_process.LogicalExecutionProcessTests.test_backend_close_is_retained_through_timeout_and_repeated_cancellation tests.integration.test_logical_execution_process.LogicalExecutionProcessTests.test_unverified_backend_close_refuses_and_retries_original_backend tests.integration.test_architecture -v
  Final 6 tests,22.160s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_execution_process.LogicalExecutionProcessTests.test_desktop_shutdown_retains_original_job_output_worker_and_claim -v
  1 test,159.546s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.integration.test_execution_shutdown.ExecutionShutdownTests.test_queued_shutdown_never_constructs_driver_and_replays_without_stores tests.integration.test_execution_shutdown.ExecutionShutdownTests.test_partial_configuration_shutdown_uses_original_claim_without_graph_start tests.integration.test_execution_shutdown.ExecutionShutdownTests.test_historical_business_conflict_does_not_become_a_storage_fault -v
  3 tests,30.462s, OK, no skips.
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/execution_owner.py backend/src/devflow/runtime/execution_shutdown.py
  Success, two final production modules.
```

The first positive test failed in149.197s because its continue command reused
pause generation0. The service correctly returned PAUSE_GENERATION_CONFLICT;
no process had started. Its old local-only test cleanup also returned false
with the planned call still present. The fixture now reads the current pause
generation and uses the original ExecutionShutdown for nonterminal cleanup.
The successful rerun above uses those exact paths; the failure is not counted
as process execution evidence. Test SQL field names were checked before that
rerun. No production admission was relaxed to make it pass.

Eight new distinct methods and seven compatibility/architecture cases passed.
All command sessions and resources ended; scoped diff check passed. Five owned
paths only, preserving concurrent work. The delegated reviewer again received
an unreadable task and did not review, so no independent-review claim is made.
No paid call, real secret, new dependency, migration, A2 implementation change,
catalog republishing or shared desktop package is included. Combined catalogs,
explicit write/process presets and installed approval/exit remain subsequent
delivery work; full A/G3/G4 is still incomplete.

## A94: One Explicit Catalog For Reads, Patch And Process

NativeAgentCatalog(database, store).install(created_at=...) publishes the new
devflow_native_agent@1 catalog. It first reopens the packaged read8/patch6/
process5 definitions through their original managers, then publishes read9,
patch7 and process6 ToolRefs under the combined owner. Description, schemas,
effect, permission, verifier and definition resources all belong to that owner.
The schema bytes/IDs, executable handler and implementation digest remain the
original component values. This is a new immutable publication of the same
reviewed implementation, not a replacement of an old definition or a union of
foreign-owner references. Future component upgrades require explicit review
and new combined publication versions; the pinned component check rejects them.

All five definitions start disabled. Installation/reopen preserves original
component definitions and availability and never reenables a combined entry.
Like the existing component managers, installation uses multiple transactions;
a failure may retain committed disabled definitions or artifacts. No atomic
whole-install or failure-zero-write claim is made. The caller holds the original
data-directory lease. New catalog APIs are trusted local composition only.

InstalledAgentCatalog returns immutable read bindings, patch_binding,
process_binding and copy-on-read tools/snapshot. build_desktop_agent_profile
selects desktop-agent-logical-v1, the existing logical graph/state7 and
langchain_attempt_v1, five actor tools in the existing exposure's canonical
name order, and workspace_read/workspace_write/process_execute capabilities.
Its profile ID has a separate desktop_agent_ prefix. The unchanged technical
request capacity/output/timeout/tool-call settings are shared with the read
builder; there is no cumulative seven-budget or old LoopPolicy. Construction
performs no storage, credential or HTTP work. Old read profile values remain
unchanged.

DesktopExecutionOptions adds optional agent_catalog. It requires ATTEMPT_V1,
that exact catalog's read bindings and explicit static profiles. The existing
dynamic read registry is rejected in this mode. compose_desktop_execution
requires the profile's exact combined snapshot, checks each original native
handler/digest, constructs combined-owner metadata, and gives the original
RunService exact patch/process allowlists. The same original Owner then owns
the PatchJournal, ProcessJournal and Windows backend from A92/A93. No new
executor, reservation, authorization or cleanup chain is introduced. Actual
availability is still enforced by prepare/confirm/start and each invocation.

Normal CLI, desktop profile registry, public contracts and renderer choices
remain read-only in this round. This static Python composition does not
silently grant existing configurations write/process authority. Public preset
registration, explicit startup activation and installed approval/exit will
consume this new catalog separately; full A/G3/G4 remains incomplete.

The first combined startup rejected before any
model request with AGENT_RUN_PROFILE_MISMATCH because the new preset placed
patch/process after reads while freeze_tool_exposure sorts provider names.
The new builder now uses that same ordering, preserving the strict equality
check and all old presets. The 33.410s failed test and its original shutdown
completed. Initial test-only failures also retained: four directory tests used
the nonexistent tool_audit table (correct table tool_availability_audit); a
refusal assertion expected TOOL_ while the actual prepare error was
EXECUTION_CAPABILITY_UNAVAILABLE. Neither production refusal was weakened.

An independent narrow static reviewer inspected the three production modules,
reported no concrete blocker and explicitly noted partial installation. It did
not run tests or verify installed/public execution. Its follow-up also checked
the canonical order correction, the new consumer and the type-check entry.

The final actual consumer uses compose_desktop_execution, original
prepare/confirm/credential installation, registered Windows BackendOwner,
dual SQLite, logical Driver and two offline ChatOpenAI requests. The final
actor returns three original calls, in read/patch/process order. The read sees
the original file; the patch waits for its own approval and changes it once;
the process waits for a separate approval and reads the patched bytes in one
real Windows Job. All three original calls succeed and are adopted. The
original process evidence proves tree stop, writer drain, disposal and exact
stdout. Only then does N+1 typed limit produce one failed/not_run result and
release the claim, with two steps/attempts and no third model request. Original
tool results and Driver result replay without database writes. This is internal
trusted composition with an offline model/secret and actual native tools, not
an installed desktop or provider-network result. A92/A93 retain the separate
pause/cancellation/unknown/lifetime evidence; those matrices were not repeated.

Validation (PYTHONPATH=backend/src):

```text
.venv/Scripts/python.exe -m unittest tests.runtime.test_native_agent_catalog tests.runtime.test_desktop_profile_preset -v
  Initial 11 tests,84.460s: seven old preset cases passed; four new fixture setup errors as described above.
.venv/Scripts/python.exe -m unittest tests.runtime.test_native_agent_catalog tests.integration.test_desktop_agent_composition.DesktopAgentCompositionTests.test_combined_catalog_requires_explicit_mode_and_exact_original_bindings tests.integration.test_desktop_agent_composition.DesktopAgentCompositionTests.test_composition_grants_no_availability_and_confirm_rechecks_revocation -v
  Six tests,185.542s: four catalog cases and exact binding refusal passed; the refusal-code assertion failed as described above.
.venv/Scripts/python.exe -m unittest tests.runtime.test_native_agent_catalog.NativeAgentCatalogTests.test_explicit_profile_is_pure_logical_and_has_a_distinct_policy_identity tests.integration.test_desktop_agent_composition.DesktopAgentCompositionTests.test_composition_grants_no_availability_and_confirm_rechecks_revocation tests.runtime.test_logical_desktop_policy tests.integration.test_architecture -v
  Final nine tests,86.179s, OK, no skips.
.venv/Scripts/python.exe -m unittest tests.integration.test_desktop_agent_composition.DesktopAgentCompositionTests.test_last_actor_executes_all_three_original_tools_before_the_loop_limit -v
  Final one test,223.977s, OK, no skips; initial ordering refusal33.410s retained above.
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/native_agent_catalog.py backend/src/devflow/runtime/desktop_profile_preset.py backend/src/devflow/runtime/desktop_execution.py
  Final success, three production modules. Initial three static typing issues were corrected before final validation.
```

Seven new distinct methods and fourteen old preset/policy/architecture methods
passed across these runs. Existing CI discovers both new test modules; the new
catalog is also in the strict mypy file list. All command sessions and native
test resources ended. Eight A1-owned paths only; no A2 implementation,
dependency version, migration, public wire or shared desktop package changed.

Next product entry work is explicit combined profile registration/selection and
normal startup activation. It must freeze a new profile for new Runs, preserve
old catalog/profile receipts, retain operator disable/revoke and advertise only
the actually composed execution capabilities. C's mixed-history protocol choice
remains: only exact authenticated RUN_OBSERVATION_PROTOCOL_MISMATCH plus an
independently advertised alternate observation capability permits one alternate
snapshot GET, followed by a pinned per-Run protocol. Commands never fallback.

## A95 - Combined Dynamic Profiles And Explicit Python Bootstrap

The A94 combined catalog can now back DesktopProfileRegistry with logical=True.
The registry verifies all five exact original definitions/handler/digests and
builds desktop-agent-logical-v1. Original budget/read-only profiles and receipts
remain readable; another valid policy is excluded from selection, unknown policy
is refused, and changing policy requires a new explicit key/CAS version. Replaying
an old key returns the original historical profile, never an implicit upgrade.
The dynamic Owner composition checks the original data/health/lease/catalog and
initial snapshot before installing its original profile loader.

prepare_desktop_agent enables only pristine combined disabled@1 entries, with
same-owner committed evidence followed by one availability transaction. A later
disable/revoke prevents any partial activation. Component catalog availability
and old Runs remain unchanged. Installation itself retains A94's multi-transaction
semantics; failure can retain disabled metadata/artifacts. No atomic installation
claim is made.

Release2.14.0 adds desktop-profiles.v3 and its seven fixed routes under
/desktop-profiles/v3/. Request fields, body limits, CAS, original-key resolution,
bounded pages and errors retain their original semantics. Responses identify v3
and allow original budget/logical-read/combined records. Frozen v2 restricts
logical policy to readonly, so it is not changed: reading a valid combined record
through v2 returns409 DESKTOP_PROFILE_PROTOCOL_MISMATCH with healthy storage.
V3's matching policy/capability_version remains exact. No desktop generated bundle
or C source is changed; C must consume the independent capability explicitly.

Trusted Python run_desktop(logical_tools_agent=True) creates the dynamic registry,
original Owner/journals and v3 API; it retains generation.v2/logical-observation.v1
and the original six same-Run controls. The normal CLI remains unchanged.

### Verification And Failed Candidate

Commands use PYTHONPATH=backend/src and .venv/Scripts/python.exe from repo root.

```powershell
.venv/Scripts/python.exe -m unittest contracts.tests.test_desktop_profiles_v2 tests.runtime.test_desktop_agent_policy tests.runtime.test_logical_desktop_policy -v
.venv/Scripts/python.exe -m unittest contracts.tests.test_desktop_profiles_v3 contracts.tests.test_desktop_profiles_v2 tests.integration.test_desktop_agent_composition.DesktopAgentCompositionTests.test_combined_catalog_requires_explicit_mode_and_exact_original_bindings -v
.venv/Scripts/python.exe -m unittest tests.api.test_combined_profiles -v
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_desktop_generation.CombinedDesktopGenerationTests -v
.venv/Scripts/python.exe -m mypy --strict --follow-imports=normal --no-incremental contracts/desktop_profiles_v3.py backend/src/devflow/api/profiles.py backend/src/devflow/runtime/desktop_agent.py backend/src/devflow/runtime/desktop_profiles.py backend/src/devflow/runtime/desktop_execution.py backend/src/devflow/bootstrap.py backend/src/devflow/__main__.py
.venv/Scripts/python.exe -m contracts.freeze 2.14.0
.venv/Scripts/python.exe -m contracts.check --base-ref 41ec491
.venv/Scripts/python.exe -m unittest tests.integration.test_logical_desktop_bootstrap.LogicalDesktopBootstrapTests tests.integration.test_architecture -v
```

- Initial13 checks176.270s passed: four new actual registry/activation cases,
  three original policy cases, and six codec cases at the temporary candidate.
  One temporary v2 policy-extension case was then removed when the immutable
  baseline rule required independent v3. Final v2 source/schema/tests are unchanged.
- Final nine-case group24.359s passed: three v3 codec cases, five original v2
  cases and A94 exact composition refusal. Original runtime proofs are reused.
- Two new actual HTTP cases plus five original logical HTTP cases86.262s passed:
  original receipt/CAS/canonical profile, mixed history pagination, all seven
  routes, revoke/resolve, old-reader409 without fault, capability/auth/instance/
  secret/size refusals, and zero Run/model/tool creation. The five old cases were
  picked up by an imported TestCase name; import was changed to a module to avoid
  repeated discovery. No runtime/test semantics changed by that correction.
- Combined Python bootstrap/socket two cases72.771s passed: real dynamic register,
  prepare/main send, original credential/SDK task, current observation/events,
  pause/continue/guidance, in-use profile mutation rejection, cancel and retained
  shutdown/claim. Original HTTP close is held before final accounting/claim
  release; one request/one close, unique cancelled/not_run and no secret persistence.
  The same unchanged source consumer now runs for read-only and combined modes.
- Strict seven modules passed. Full contracts check passed218 tests12.467s,
  37 schemas/OpenAPI and16 immutable baselines. No skips in the reported groups.
- Original logical read-only CLI and architecture six cases36.199s passed,
  including actual Node fd3/HMAC startup, registration/prepare/revoke, safe exit,
  restart and exact original profile/availability. Original20s gate is unchanged.
- Independent narrow static review of the final v3/registry/helper/bootstrap
  diff found no concrete new blocker. The reviewer ran no tests and made no
  installed/CLI claim. All original command sessions and native resources ended.

The first v3 test wrongly expected unchanged Proposal to be rejected by the old
codec; corrected its test classification. The combined CLI candidate failed the
original20-second startup gate twice (36.228s five-case run including cleanup;
35.173s isolated repeat). No gate was increased. Actual cProfile measured the
helper22.712s, including21.149s combined install and1464 SQLite opens14.437s.
This complex connection/verification cost is A-BUG-012 in bug-list-a1-a2.md.
Candidate __main__ and CLI test changes were removed, not published as passing
normal startup. The72.771s socket test does not substitute for that external gate.

Next: resolve the recorded startup cost with preserved original source/transaction/
close/lease semantics before publishing a normal combined CLI mode and C installed
selection. A94's actual read/patch/process approvals and A92/A93 lifecycle evidence
remain valid and were not repeated. Full A, G3/G4, additional providers and machine
validation success remain unfinished. No paid call, user-data migration, A2 source
edit or shared package rebuild is part of this round.
