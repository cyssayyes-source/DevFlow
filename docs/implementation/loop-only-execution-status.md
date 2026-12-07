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

1. A1 owns migration 0036 for nullable cumulative budget/Run deadline and
   unbounded active-time accounting. A2's allocated 0035 remains separate.
   Preserve original rowids, FKs, triggers, immutable configuration bytes and
   receipts. Do not use writable_schema, disable constraints or depend on the
   current workstation's newly added ALTER COLUMN syntax: Python 3.12/3.13
   installations can include older supported SQLite versions.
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
