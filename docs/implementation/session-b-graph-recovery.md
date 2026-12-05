# Session B: Unentered Human Wait Recovery

This independent graph-recovery.v1 domain covers one specific crash window:
the original child checkpoint has durably saved a wait-entry dispatch, its next
node is await_human, and no durable interrupt or resume has occurred. The runtime
owns retirement, wait-slot release, recovery policy and fresh admission.

## Interface

`runtime/ports/graph_recovery.py` contains framework-free `UnenteredWaitProof`
and `UnenteredWaitInspector`. `DurableGraphAdapter.inspect_unentered_wait(origin,
entry)` returns the proof only after that adapter has stopped and all tracked
writers are drained. The original position and WaitEntry must be the runtime's
persisted values, not caller-selected substitutes.

The proof binds the original entry, complete origin and current GraphPosition,
awaiting TaskPosition, direct parent checkpoint ID, fixed kind `unentered_wait`
and marker `human-wait.v2`. `agent/graph_recovery_documents.py` provides bounded
`encode_graph_recovery_document` and `decode_graph_recovery_document` functions.
Decoding proves consistency only; it never reads storage
or establishes writer stoppage or runtime ownership.

The inspector reads the actual checkpoint store. The ancestor task chain must
be unchanged, and the child must move directly from recheck_wait_entry to
await_human in the same namespace. Both child checkpoints carry the new marker,
same identity and wait binding. The saved entry must match the original dispatch.
Interrupts, resume records, consumption, task failures, uncertain writers or a
different checkpoint transition prevent a proof. `inspect_wait()` retains its
existing unverified result for this window; that result alone is insufficient.

## Runtime Consumption

1. Hold the original Run/epoch ownership. Stop and verify the old process and
   its writers; reopen the same trusted checkpoint store after exclusive access
   is established. Inspect the current position and call stop_and_drain on the
   local adapter. Do not interpret an advance return as stopped evidence.
2. Obtain the proof from the stopped adapter using the original business
   entry/origin. Bind the current position to the stopped, settled graph segment.
   A verifies the original dispatch, Run/thread/epoch, current withdrawal reason,
   and absence of any dispatched resume in its own transaction.
3. Append immutable retirement evidence. Do not rewrite the original dispatch
   or manufacture an interrupt or resume intent. The proof is not permission to
   release a claim, execute a tool or run a new graph segment.
4. Once current control rules permit, reconstruct the adapter at the verified
   original current position. A's inspect_wait_entry may return withdrawn_unentered
   for the retired dispatch. The graph records its unentered settlement and
   stops; A confirms that new settled position before releasing the wait slot.

The initial marker is written by the updated HumanInteractionGraph prepare
node. A must publish and fix the new graph/state version for newly created Runs.
Older checkpoints without the marker are rejected; no marker is backfilled and
no old graph is silently migrated. The frozen graph-v1 evidence schemas remain
unchanged. Publication of this domain is separate from its component checks.

## Fault Reproduction

`tests/agent/test_human_recovery_window.py` launches a real subprocess using
business SQLite and the tracked LangGraph SQLite saver. The worker signals only
after the actual child checkpoint save is readable, then waits before sync
durability permits await_human to run. The parent terminates and joins that
process, reacquires the leases, and reopens both stores. The test checks original
dispatch preservation, direct checkpoint lineage, task identity, absence of
interrupt/resume/consumption and actual drain before inspecting the proof.

This bounded test is not a full process-recovery or writable-tool acceptance
claim. A's retirement transaction and subsequent control path require their own
integration evidence before this recovery window can be declared complete.

Component verification: 6 recovery codec/process tests, 20 graph-driver and
frozen-codec tests, and 7 HumanGraph tests passed without skips. The rejection
suite includes 16 codec cases plus missing/old markers, changed lineage/task,
entry writes, pending interrupt/resume, consumption and uncertain writers.
All four changed/new production modules pass strict mypy. The public independent
schema still requires A's release baseline; no frozen schema was changed.
