# A6 Gateway Ownership

Implementation and focused verification complete, 2026-12-06. Only runtime/models.py,
runtime/tools.py and tests/runtime/test_execution_retirement.py are changed by this
increment. No commit, public capability activation, epoch takeover or Run terminal
writer. The four documented signatures are stable for root's integration/review.

The following signatures are implemented for root's cancellation composition:

```python
gateway.signal_stop(identity: GraphIdentity) -> None
await gateway.drain_run(identity: GraphIdentity, timeout: float = 5.0) -> bool
gateway.retirement_check(tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any]

await tool_gateway.cancel_planned(identity: GraphIdentity, call_id: str) -> ToolCallResult
```

Stop is permanent for the exact identity and does not wait for intent persistence.
The actual instance retains model runner/cancel events and late cleanup, or tool
task/thread stop events. Model events are signalled on their owning event loop;
thread stop events are directly set. New reservation/send is fenced, including
after checkpoint preflight. Existing results remain readable without execution.
Global drain/stop APIs retain their existing behavior.

drain_run requires a closed gate, boundedly joins the original tasks without
cancelling them, and checks exact current Run graph identity/worker/epoch and
matching durable results. Timeout/caller cancellation retains ownership. Completed
operation IDs are retained compactly for this same-process path. A fresh Gateway
cannot certify historical attempts/calls, even when their rows are terminal; an
identity with no prior work can prove only that this Gateway has no such work.
retirement_check is database-only and repeats the owner gate/ledger check in the
terminal UoW; it returns canonical identity, worker and ordered attempt/call facts.
Unknown tools and planned/started calls remain rejected. A locally retired unknown
model remains unknown but carries actual retirement and conservative fee facts.

cancel_planned requires this stopped Gateway's original owned call, matching
identity/current worker/epoch, no active call task and null reservation. It reads
the original immutable request/config and writes not_started/cancelled evidence
without prepare, execute or physical adapter entry. Concurrent calls join one owned
disposition task. The existing patch helper retires planned files with real evidence;
no fake input invalidation is created. For process plans the original result commits
before release_unstarted; disposal failure is retained as a local cleanup barrier,
and an explicit same-call retry repeats only disposal. Success never overwrites an
unknown or already-started call and does not create a process result for an unstarted
process.

Root must separately verify graph writers, process/file facts, inputs/waits, claim
and the terminal transaction. This is not restart recovery or complete cancellation.

Final verification, no skips:

- `python -m unittest tests.runtime.test_execution_retirement -q`: 16 passed,
  71.770 seconds. Includes actual provider cancellation/close/fees, preflight and
  reservation/send races, late cleanup timeout/retry/repeated waiter cancellation,
  two-Run model/read isolation, old/fresh owner rejection, unknown refusal, real
  read thread, patch file disposition, process preparation cleanup retry and an
  actually running Windows process with stopped-tree/writer/disposal facts.
- `python -m unittest tests.runtime.test_models tests.runtime.test_tools
  tests.integration.test_readonly_gateway -v`: 60 passed, 256.851 seconds.
- `python -m mypy backend/src/devflow/runtime/models.py
  backend/src/devflow/runtime/tools.py`: both production modules pass strict checks.
- `git diff --check` passes for both production modules.

No paid or live provider request was made. Cancellation of a Run is still root's
composition responsibility; these results do not certify restart takeover, user
resolution of unknown effects, or the full A6 capability.
