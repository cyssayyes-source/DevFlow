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
