# A7 Runtime Capture Review Result

Independent read-only review of the current uncommitted capture callback on
2026-12-06. Scope: `runtime/capture.py`, capture binding/idle checks in
`dispatch.py`, execution-owner registration in `lifecycle_gate.py`, model/tool
idle checks, and `tests/integration/test_runtime_capture.py`. B independently
reviews the graph adapter's checkpoint binding port.

## Result

No remaining concrete finding in this scope after the source-path fault fix
described below. This is acceptance of the reviewed freeze-callback boundary,
not of an exporter, private staging lease, backup publication, restore or G4.
The trusted callback must retain and await all its I/O as the API states.

## Reproduced And Fixed

**P1: a disappeared bound source directory reopened healthy execution.**

The earlier `_file_identity` at `runtime/capture.py:44` directly called `lstat`.
If the original artifact root disappeared while the callback held all freezes,
`FrozenRuntime.require_held()` raised `FileNotFoundError`. Neither that exception
nor source identity-change `AdmissionDenied` belonged to the coordinator's
storage-fault handlers. It then released the checkpoint/business/artifact fences
and resumed the original supervisor while health remained healthy.

The isolated reproduction inherited `RuntimeCaptureTests` but selected only one
new in-memory unittest. It used the fixture's actual graph, saver, business DB,
owners and supervisor in its own temporary directory. Inside the capture
callback it renamed the original `artifacts` directory to an absent sibling,
then called `proof.require_held()`. A wrapper around the real checkpoint freeze
recorded health/owner states immediately before that original context released.
The directory was restored in `finally` for fixture teardown; no production or
test file was modified.

Observed before the fix (one test, 2.217 seconds):

```text
SOURCE_MISSING_BEFORE_CHECKPOINT_RELEASE [('healthy', False, False, False)]
SOURCE_MISSING_AFTER_UNWIND healthy False False False False []
```

The tuple is health, graph closed, model closed, tool closed. The additional
post-unwind boolean is whether the original supervisor task ended: it was still
running. The final list is the remaining maintenance reasons.

A changed source path checks to `StorageError`: OS lookup failures become
`CAPTURE_STORAGE_PATH_UNAVAILABLE`; invalid path types/reparse paths and changed
original identities become storage binding failures. This classifies the known
source failure before `AsyncExitStack` releases its held contexts. It does not
require treating arbitrary callback/destination `OSError` as a source fault.

Fresh-process independent retest passed (one test, 1.578 seconds):

```text
FIXED_SOURCE_BEFORE_CHECKPOINT_RELEASE [('storage_fault', True, True, True)]
FIXED_SOURCE_AFTER_UNWIND storage_fault True True True []
```

Thus the actual original graph/model/tool owners are closed before checkpoint
release, the capture reason is eventually removed, and the storage-fault state
survives unwind. The changed code is at `capture.py:44` and `capture.py:150`.

## Other Reviewed Boundaries

- The selected activity's coordinator must have an actual constructed-driver
  checkpoint binding, and it must equal the supplied live saver path and
  instance. An unrelated empty saver in the same directory is rejected. Other
  registered coordinators with observed bindings are checked too; an observed
  unbound/mismatched driver poisons capture rather than being silently replaced.
- The held execution-owner tuple keeps strong references during capture. New
  registration is refused. Every original registered owner is checked for local
  outstanding work, including graph confirmation/cleanup, model cleanup and
  tool validation/cleanup state. Activity owners must be present; mismatched
  business DB or lease objects refuse.
- `_inventory` globally checks persisted unsettled tool calls, model retirement
  joins and unretired graph segments, including history whose local object was
  lost. Nonterminal dispatched Runs need exact original watchers, matching
  worker/epoch/thread/configuration and claims. The narrow queued exception is
  checked for execution/interval history. Terminal claims and surplus/missing
  watchers refuse. Per-Run original quiescence is rechecked after all fences.
- Caller cancellation affects the passive shielded waiter, not the retained
  capture task. The synchronous storage-freeze worker has an explicit release
  event and is joined before its outer context finishes. Failed/partial watcher
  acquisition unwinds its original hold; failed original resume closes health.
- Known SQLite/artifact/source storage errors in the held body broadcast before
  storage/watch context unwind. Stores release before watcher resumption. The
  original watcher may then process a due budget failure; this does not assert
  that the newly scheduled terminal settlement has completed.
- A healthy acknowledgement timeout with successful original resume remains a
  maintenance refusal. Other maintenance reasons survive. Task-bound proof use
  and final inventory/health checks prevent a callback child or changed boundary
  from using the capability as a successful capture.

These conclusions are code inspection plus the two independent source-path
probes. The root owns the broader capture suite; this review did not duplicate
that concurrently running suite or claim additional tests had passed.
