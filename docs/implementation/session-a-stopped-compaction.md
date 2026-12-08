# A99: Original Stopped Role Preparation

Status: internal candidate integration. Depends on A98 `78b9a2b` and B127
`254d17b`. No production profile, public route or compiler selection changes.

## Interface

```python
coordinator = GraphCoordinator(
    original_scheduler,
    original_graph_factory,
    role_preparation_reader=StoppedRolePreparationReader,
    # Existing human/input/loop reader bindings remain composition-owned.
)
preparation = StoppedCompactionPreparation(
    coordinator, CompactionContextService(original_runtime),
)
original = await preparation.prepare_original(original_position)
summary_input = await preparation.prepare_compaction(
    original_position, unit_ids=original_whole_unit_ids,
)
```

`prepare_original` returns the original `RegisteredContext` or `ModelLoopLimit`.
`prepare_compaction` returns A98's `RegisteredCompactionContext` or that same
limit. It reacquires original context/material; callers cannot supply content,
role facts, a replacement source guard, or a constructed graph proof.

The coordinator and runtime must share the exact scheduler. The reader is
explicitly supplied by trusted composition and bound to the original stopped
driver. Its only supported pair is
`devflow-run-graph-role-preparation-v1` / state8. The original model child has
not been entered; no role/model/compactor node is added by this round.

## Checks And Ownership

The coordinator retains one original read operation from before B's first
inspection until source work and the final inspection complete. It verifies:

- The original saver binding, stopped/drained driver and all original settled
  segments. Unknown work and foreign/replaced drivers remain refused.
- The latest original segment is settled `advance`, with complete request
  `{"expected": facts.origin}`, the scheduler's operation/identity/request
  digest, original worker/epoch, and exact resulting position.
- The original role row's identity, origin, role, purpose, plan step and input
  cursor match B's actual parent/task facts. Identity uses the original plain
  canonical JSON; origin uses the original graph document envelope.
- Current Run admission, exact received/applied/context cursor and no model
  step for this original request. A97/A98 still validate current sources,
  controls, original receipts, material, measurement and immutable registration.

`prepare_at_role_boundary` accepts only a synchronous trusted producer. The
coordinator creates and retains its thread task, rather than accepting an async
callback that could detach preparation. Both B inspection tasks are also
shielded and joined. Repeated direct cancellation of the owning read cannot
release lifecycle/graph ownership before the actual SQLite query or artifact
worker ends. An actual source error takes priority over pending cancellation.
Changing the selected source units for an already bound request remains an
`IdempotencyConflict`, not a shared storage fault. The original request remains
readable after that refusal; actual SQLite/source faults still close the owner.

Passive callers may stop waiting. While original work remains, advance and
capture refuse busy ownership and lifecycle maintenance cannot acquire ingress.
Signal-stop does not abandon preparation; drain remains false until completion,
and a stopped owner cannot return a successful prepared result afterward.

Registration may have committed before cancellation or final current checks
fail. Original immutable registrations remain available; no failure-zero-write
promise is made. Returned values are source registrations, not live send or
adoption capabilities.

## Logical Limit

`LogicalModelSteps` explicitly accepts B127's new graph/state pair in its shared
`prior`, `limit` and `prepared` validation. This is an internal extension to all
three operations, not a send restriction. A99 itself invokes only original
context preparation and limit handling, rejects an already prepared task, and
does not count a step. At N+1 it returns the real original limit receipt without
building another context/material or attempting compaction.

Production FrozenRunProfile/AgentExecutionOwner/RunDriver still do not select
state8. A98's version2 compactor dispatch remains explicitly unsendable. B6 is
closed; no compactor role request, attempt, ready, successor link, adopted
transaction or replacement/send barrier is implemented here.

## Verification

Commands use `$env:PYTHONPATH='backend/src'` and `.venv/Scripts/python.exe`.

```text
python -m unittest tests.runtime.test_stopped_compaction -v
  Initial eight-case group: 96.585s; six passed, two test count assertions failed.
  Both assumed no preexisting context, but actual initialize had registered its
  control context. Corrected to compare original rows/counts; production unchanged.

python -m unittest
  tests.runtime.test_stopped_compaction.StoppedCompactionTests.test_current_input_and_pause_refuse_original_boundary_without_source_io
  tests.runtime.test_stopped_compaction.StoppedCompactionTests.test_stop_joins_preparation_and_refuses_post_stop_result -v
  2 tests, 18.527s, OK, no skip.

python -m unittest tests.integration.test_graph_dispatch
  tests.agent.test_lifecycle_receipts tests.runtime.test_logical_preparation
  tests.integration.test_architecture -v
  21 tests, 94.439s, OK, no skip.

python -m mypy --no-incremental backend/src/devflow/runtime/dispatch.py
  backend/src/devflow/runtime/logical_steps.py
  backend/src/devflow/runtime/stopped_compaction.py
  Initial, pre-final and final checks: no issues in 3 source files.

python -m unittest tests.runtime.test_stopped_compaction -v
  Final ten-case group: 10 tests, 122.714s, OK, no skip.
  Includes actual initial/final SQLite proof-query cancellation and prepared-task refusal.

python -m unittest
  tests.runtime.test_stopped_compaction.StoppedCompactionTests.test_actual_role_boundary_registers_and_reenters_without_graph_or_model_writes
  tests.runtime.test_stopped_compaction.StoppedCompactionTests.test_original_sql_fault_survives_repeated_owner_cancel_and_seals_coordinator -v
  Final business-conflict/source-fault contrast: 2 tests, 32.929s, OK, no skip.
  The first includes changed-unit refusal followed by healthy original reentry.
```

The fixture creates an explicit new state8 logical Run in SQLite from an original
input snapshot and registers real inline/projection historical results. The
historical statuses and candidate Run creation are storage fixtures, not public
creation/recovery evidence. The actual B127 compiler, coordinator, both SQLite
stores, role producer, original input/material services and artifact store are
used. No Provider request, credential read or HTTP transport is allocated.

Early single-case failures were retained: a queued template conflicted with the
one-active-Run-per-Session rule (1.456s), a copied source-column name was wrong
(1.507s), initial coordinator checks used the wrong scheduler hash scope
(7.729s) and graph envelope for a plain role identity (7.406s), and a test assumed
all source guards were in the same order (14.370s). Fixed the exact representations
and fixture assertions, without weakening the original checks.

Independent static review identified cancellation during the first/final B
inspection, outside the initial worker join. Both inspections now use the same
retained join as source preparation; permanent initial/final tests block the
actual aiosqlite query via its trace callback. Final results are recorded above.
The corrected narrow diff received a second read-only review with no remaining
concrete blocker. The subsequent business-conflict exception branch was checked
by the explicit real-source/source-fault pair above, not a repeated full matrix.
All A99 command sessions and review reads have ended. Only the eight A-owned
implementation/test/documentation/check-list paths are included in this round.
No migration, dependency, public contract, user-data or distribution change is
made; concurrent B/C/L changes are preserved.

## Next

The trusted compactor request/origin and logical receipt still need to be bound
to an actual compactor graph operation. Its active source checks cannot invoke
the settled-only A97 scope during its own attempt. Existing request/result,
retirement, input/exchange/history validation, ready, measured replacement,
successor link and adopted publication remain the next integration sequence.
Full A/B6 remain active; A-BUG-012 retains the unchanged 20-second startup gate.
