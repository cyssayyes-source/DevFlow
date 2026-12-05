# Held Checkpoint Absence Inspection

Status: internal B port for A's never-dispatched recovery consumer. This does not
implement epoch takeover, migrate an existing checkpoint, certify an old backend
process death, or change GraphPort or any public schema.

```python
async with saver.hold_absent_thread(graph_thread_id) as absence:
    # A performs its authorized business CAS and registers this evidence here.
    ...
```

The plain frozen `CheckpointAbsence` in `runtime/ports/checkpoint_recovery.py`
contains `store_instance_id`, `graph_thread_id`, `inspection_id`, and exactly zero
`checkpoint_rows` and `write_rows`. The store creates fresh opaque identities for
its lifetime and each successful inspection. The evidence describes only this
live hold. A binds the actual store to its checkpoint database/data directory and
must commit takeover inside the context. A persisted copy cannot authorize later
execution by itself or substitute for a new inspection after restart.

`CheckpointAbsencePort` exposes the read-only `store_instance_id`, `store_path`
and held inspection method without a framework import. `open_checkpoint_store`
binds store_path from the actual connection's PRAGMA database_list main path and
checks it equals the resolved database opened under the lease. Callers cannot
provide an unrelated evidence path. A compares this path with its trusted data
directory and original owner registration; another empty database is not proof
for the original store. No SQLite transaction remains open during A's CAS.

`TrackedSqliteSaver` requires its owning event loop, an open store and its actual
held OS lease descriptor, with unchanged lock-file identity. It refuses an active
driver, any queued/in-flight write, retained write failure, or another inspection
for the same thread. The same-loop check and hold installation occur before any
await. The gate blocks driver acquisition, checkpoint writes, pending writes and
thread deletion until context exit. Store close explicitly refuses during a hold
and preserves its existing cancellation-safe close ownership.
Queued checkpoint and pending writes snapshot their configurable location before
registration, so later caller mutation cannot redirect another thread's queued
SQL into the held thread or change its original namespace/parent checkpoint.

Under the saver SQL lock, a single read-only SELECT checks EXISTS in checkpoints
and writes, both filtered only by thread_id. This is one SQLite snapshot, covers
all namespaces, and catches orphan writes even when no checkpoint can be loaded.
It requires initialized tables and no existing connection transaction. It does
not deserialize or infer graph position. Any existing row or database error
prevents a fact. The SQL lock is released before yielding, so other threads remain
writable during A's business CAS; the inspected thread's gate remains held.

If cancellation arrives after the SQLite operation was queued, the inspector
retains the SQL lock and thread gate until that exact query and cursor close have
completed. Cancellation while waiting for the SQL lock, errors, or exceptions in
the caller's body release only that inspection's gate. The query does not leave
an explicit SQLite transaction behind. No new driver or drain is used as proof.

The supported storage layout is the pinned langgraph-checkpoint-sqlite 3.1.3 with
langgraph-checkpoint 4.3.2 and aiosqlite 0.22.1. The application-owned saver is the
only mutation route; direct connection mutation or externally unlocking its
private descriptor is outside this capability. A still independently proves old
owner death, complete empty execution history, identity/claim/epoch/watermark CAS
and control state, and preserves its own transaction and recovery receipts.

Verification: the absence and existing saver suites passed 22 tests in 3.987
seconds, including a real second-process OS lease refusal and a SQLite authorizer
read failure. Strict mypy passed both changed production files. A final focused
immutability assertion passed separately. The actual GraphAdapter suite also
passed 10 cases in 17.407 seconds against the updated driver/write guards.

Independent review found a queued mutable-config redirection window. After fixing
both write entry points and adding actual queued-write races plus connection-path
binding, the combined absence/saver/GraphAdapter suites passed 34 cases in 22.014
seconds without skips. Strict mypy passed both final production files. These
checks cover the held local capability; A's takeover transaction remains separate.
The location snapshot also preserves an explicitly null parent checkpoint; its
focused compatibility case and the queued mutation race passed in 0.457 seconds.
