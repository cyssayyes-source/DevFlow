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

`runtime/run_limits.py` defines immutable `RunLimits` and `CumulativeBudget`.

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
