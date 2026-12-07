# B93: Resource-Only Graph Candidate

Date: 2026-12-07. Internal, default-disabled child graph. This is not a
background process launch, resource ledger, production RunGraph or capability.
The A2 boundary is recorded in session-a2-managed-resource-boundary.md at
`48cfe56`; T's existing ManagedProcessRef/ReservedInvocation are reused.

## Plain Port

`runtime/ports/resource_graph.py` has no framework dependency. Frozen dataclasses
carry the original values; nested tool facts are detached and validated at the
graph boundary before and after calling the runtime.

```text
ResourceBoundary(identity, process: ManagedProcessRef, launch_result_ref)
ResourceOperation(boundary, sequence, operation_id, operation,
                  invocation: ReservedInvocation, receipt_ref)
ResourceOperationResult(operation, status, result_ref)
ResourceDecision(boundary, decision_ref, disposition,
                 operation=None, settlement_ref=None)

async inspect_resource(boundary, previous_result, position) -> ResourceDecision
async execute_resource_once(operation, position) -> ResourceOperationResult
```

The exact driver dispatch GraphPosition is passed to both methods. A must bind
that origin to its reserved segment and persist the decision idempotently.
After a decision commit but before graph save, the same origin returns that
original decision, even if the next desired operation has changed. Operation
IDs, invocations and receipts are stable; query does not authorize terminate.
The graph checks the original Run/epoch/workspace, complete boundary equality,
argument reference/hash, restricted original references and positive sequence.
A verifies the actual reference bodies, original launch call/result, resource
registry, complete C identity, catalog and execution policy.

`execute_resource_once` first reuses an original durable result. A owns the
atomic final authority, resource revision/CAS, budget, rate/lifetime limits,
original reservation and retained cleanup. Exceptions do not establish that an
operation was never dispatched. A must keep uncertain operations blocked;
graph replay is not permission to repeat a physical effect. Full-history call
and operation-ID uniqueness belongs to A's durable ledger, not this child's
last-result channel.

## Explicit Candidate

`agent/resource_graph.py:compile_resource_graph(runtime, max_operations=...)`
inherits the parent saver. The candidate identity is
`devflow-run-graph-resource-v1`, state version `6`, with marker
`resource-graph.v1`. Old identities and absent/changed markers fail before any
runtime callback. There is no production root compiler, profile selection,
checkpoint migration, stopped-boundary reader or Gateway wiring in this round.
Future parent integration must explicitly select the new version and retain
the original boundary and result channels; it cannot reinterpret old state.

The graph has static boundaries before inspection, one operation, settlement
and blocking, plus a boundary after the operation:

- `wait` parks at inspection with no process query, timer, model or input work.
- `query` and `terminate` each park before exactly one runtime operation.
- `observed` returns to inspection. Observing a running process is not settled.
- `unknown` from a decision or result remains blocked across advances/reopens;
  no runtime callback can silently turn it into wait or another operation.
- `settled` requires the explicit original settlement reference, parks before
  its consumption, then returns `resource_route=input_sync` through END.

The fixed maximum is 1..1024 management operations. The immediately following
proposal can be retained at the blocked boundary but cannot be executed.
Bounds and call sequences do not grant or release a reservation. The original
runtime must dispose any outstanding reservation through its own protocol.

A settlement decision requires committed original results, complete actual
tree stop, drained writers, zero active processes, recorded exit code and
finished cleanup. The graph cannot infer these facts from a status string.
Settlement without any management operation is allowed if the original launch
has already been conclusively settled by its owner. The returning parent must
still check current inputs/control; this return never means Run completion,
machine passed, claim release or permission for another tool.

Cancel, deadline and storage-fault cleanup remains independent of the graph and
model. The trusted original owner must be able to stop and drain the resource
without receiving a model-generated terminate call. Explicit recovery of an
unknown result is a future business protocol, not an implicit loop here.

## Verification

`tests/agent/test_resource_graph.py` uses a real tracked SQLite saver and a
second durable SQLite fixture ledger. Its test-only parent has no model,
ordinary tool, validation or completion node. Management dispatch/results,
artifact bodies, authority and settlement are fixtures, not real managed C
processes or A resource transactions.

Nine tests passed together in **72.081s**, without skips:

1. Repeated wait, valid input-application refusal, query park/reopen, one query,
   a distinct terminate, settlement park/reopen and unchanged input/completion.
2. Actual child death after decision commit: identical origin/decision/query
   reused even when the reconstructed runtime now prefers terminate.
3. Actual child death after observed result commit: result reused without a
   second fixture dispatch, with original receipts unchanged.
4. Actual child death after unknown result: repeated reopen/advance remains
   blocked even when the fixture later asks for settlement.
5. Original launch settlement with no management operation or result.
6. Runtime throws after committing result: original operation remains, no graph
   retry, input application, additional decision or completed resource claim.
7. Six original-binding counterexamples, including boundary hash, sequence,
   workspace, argument hash, restricted workspace ref and returned operation.
8. Operation ceiling and explicit unknown decision block without execution.
9. Marker, old boundary identity and invalid compile-time limit refusals.

Each kill test requires the committed marker and live child, then kills, joins
and closes its pipes before reopening. The blocking stdout reader is retained
and joined during cleanup. This is graph-worker process death, not evidence
of managed process/Job shutdown or a production epoch takeover.

Initial fixture calibration is retained: the first main test used an invalid
input-ID digest and failed before the intended input-sync gate (5.592s); its
corrected rerun passed (10.526s). The initial eight-case run passed six cases
but both child workers received text instead of the graph codec's required
bytes (54.283s). Both corrected kill tests passed together (24.985s) before the
final nine-case suite. No production legacy check was relaxed.

Strict normal-import nonincremental mypy checks both new production modules.
Four architecture tests passed in 3.340s. No usable independent review was
returned, so none is claimed. No existing production file, frozen schema,
dependency, credential, paid endpoint or public capability changes.

```text
python -m unittest tests.agent.test_resource_graph -v
python -m unittest tests.integration.test_architecture -v
python -m mypy --strict --follow-imports=normal --no-incremental --cache-dir .local/mypy-b93 backend/src/devflow/runtime/ports/resource_graph.py backend/src/devflow/agent/resource_graph.py
```

A's resource ledger/receipts, real Gateway/C execution ownership, explicit root
composition and compatibility reader, profile/catalog publication and product
acceptance remain required. B's remaining retry/completion business integration,
old-history recovery, machine applicability, G3 and B6 are not closed by B93.

## B94: Original Stopped Resource Reader

The new independent `runtime/ports/resource_boundary.py` defines
`StoppedResourceFacts(position, task, phase, boundary, decision, operation, result)`
and `ResourceBoundaryReader.inspect_resource_boundary(expected)`.
`agent/resource_boundary.py:StoppedResourceReader(original_adapter)` implements
that plain capability over the actual retained DurableGraphAdapter. It does not
change GraphPort, the old stopped-boundary DTO or any production compiler.

This candidate only accepts the explicit resource graph/state6 and exact
`resource -> child` task/namespace path. It requires the stopped driver, no
active writer/failure, the actual original saver binding and the full current
GraphPosition. Under the existing exclusive driver hold it reuses the exact
serial checkpoint inspection, rejects pending task writes, verifies the child
parent checkpoint/marker/root boundary, and checks the one expected branch
channel separately from public state. Decision, operation, result and phase
must agree; returned nested facts are detached from stored state.

Phases are `inspect`, `execute`, `settle` and `blocked`. The reader preserves
the difference between explicit unknown, an unknown operation result and a
blocked next proposal after an observed operation. It does not certify the
configured numeric ceiling, actual resource state, business receipt validity
or authority. Those are independently checked by the compiler and A. It does
not accept the root input-sync return as another resource boundary or prove
that the parent may advance. Production parent/owner and original-result
settlement consumption remain separate work.

Six resource-reader tests and four architecture checks passed together in
**55.738s**, without skips. Both new production modules pass strict mypy.
Coverage includes all four phases, repeated wait after an observed result,
direct settlement with no operation, explicit unknown, operation ceiling,
reconstruction against the same store, stale/foreign position/namespace/task,
non-stopped/other active driver, substituted saver, and seven child-state or
pending-write counterexamples. Full checkpoint/write table rows are compared
before/after reads and runtime callback counts must remain unchanged. Mutating
a returned nested invocation cannot alter the next read.

Caller cancellation is tested with an actual delayed saver read. The existing
owned read task keeps the original thread occupied, zero-time drain cannot
claim stopped, and another driver cannot acquire it. Only after the original
read finishes does drain succeed; both tables and all receipts remain unchanged.

The first new-reader probe incorrectly compared all raw checkpoint channels
with the public StateSnapshot and rejected the ordinary branch channel
(4.335s). The reader now checks the public values and exact one branch channel
separately. The five-case intermediate suite passed in 37.241s; the two expanded
phase cases passed in 22.846s before the final combined suite. No independent
review is claimed because delegation returned no usable review content.

```text
python -m unittest tests.agent.test_resource_boundary tests.integration.test_architecture -v
python -m mypy --strict --follow-imports=normal --no-incremental --cache-dir .local/mypy-b94 backend/src/devflow/runtime/ports/resource_boundary.py backend/src/devflow/agent/resource_boundary.py
```

This round adds only the new reader/port/tests and B records. The separate
active-retry proof currently being repaired in graph_adapter.py is not part of
this change. No production profile, public API, frozen schema, paid call or
managed process capability is enabled.
