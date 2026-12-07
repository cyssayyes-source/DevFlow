# A2 Managed Resource Boundary

Date: 2026-12-07. Interface coordination only; no enabled runtime capability.
This answers B's minimal-boundary inquiry without publishing another tool or
resource protocol. The A2 stable source remains `cd4a0ea` / `f71a24d` in its
isolated branch, with merge and desktop integration gates recorded separately.

## Existing Implementations

A2 has no ManagedResource business transaction, command receipt, resource
registry or managed-resource Gateway candidate yet. Existing `ProcessJournal`
owns approved foreground execution and its original stop/drain evidence; it
does not implement background launch or query/terminate ownership.

Reuse these existing types and tool-side proposal:

- `runtime/ports/tools.py:ManagedProcessRef`, `ProcessStartedResult`, `ArtifactRef`.
- `runtime/ports/graph.py:GraphIdentity`.
- `tools/managed_process.py:ManagedProcessLedger`, `ManagedProcessFacts`,
  `ManageProcessTool`, and its explicit query/terminate input/output proposals.
- `runtime/ports/execution.py:ProcessIdentity` and `ProcessObservation`;
  C owns the actual execution backend and writer/Job retirement facts.

T's ledger protocol is a consumer port, not a resource ledger implementation.
A2 should implement it through the original Gateway/SQLite/admission family
when resource launch, graph gate and C ownership are ready. No second registry,
execution dispatcher, authorization service or PID-selected management path is
needed. A2 does not define competing graph DTOs in advance of B's candidate.

## Minimum B Candidate

B can independently introduce an explicit, default-disabled resource graph
candidate and its plain boundary/decision port, using the existing types above.
The following is the minimum semantic boundary; exact B-local names, graph
version and serialization remain B's responsibility.

The boundary fixes the original GraphIdentity, original launch call ID, exact
ManagedProcessRef and immutable original launch-result reference. The launch
call must equal the reference's `launch_call_id`; Run and execution epoch must
match the original graph. Workspace, backend, execution workspace, original
reservation/PID/creation-time/Job and policy are checked by A against original
durable records and C identity evidence. B must not reconstruct them from a PID,
model output, current catalog, filename or a newly selected profile. The
current tool-side port requires the original launch epoch; recovering under
another epoch needs a separately explicit business protocol.

Every boundary inspection consumes A's explicit decision for that exact original
boundary. It does not infer a decision from tool output text, a local clock or
`state=stopped` alone. Candidate decisions can distinguish:

- Wait: remain at the original resource gate. No automatic model poll, timer
  query, new tool operation, graph completion or input application.
- Query or terminate: consume one A-fixed operation identity and its original
  receipt/result. Bind operation, resource, graph identity and the original
  invocation to that identity. A changed decision or replay cannot send again
  under an already-used identity. Query permission never implies terminate.
- Settled: return to the original input-sync path only after A confirms the
  original durable result and complete stop/writer settlement evidence.
- Unknown: retain the original gate/operation/result and recovery block. It
  cannot become wait, a fresh query or a repeated terminate through an implicit
  retry. Explicit recovery/reconciliation is a separate future business gate.

After each query/terminate segment, recheck A's current decision before any next
action. A successful query that observes a running process stays in the resource
gate. It is not resource settlement. A timeout, cancellation or thrown exception
does not justify repeating a possibly dispatched operation.

B does not call T or C directly, create business receipts, choose authorization,
own rate/budget policy or send model requests in this resource-only segment.
Fixture ports can demonstrate graph parking and original-receipt reuse only;
they do not prove production exactly-once execution, background support or C
cleanup. All ordinary tool/input/validation/completion paths remain blocked
while this original resource is unresolved.

## A And C Settlement Gate

A owns transaction admission, original committed reservation/claim, operation
receipts, current resource revision/CAS, query rate and byte/item/cursor limits,
lifetime/resource count, Run budgets, policy, authority and cancellation cleanup.
An earlier authorize response is never a cached dispatch grant; query/terminate
must atomically recheck their own operation and current resource gate.

C evidence must bind the original complete ProcessIdentity and show stopped
state, verified tree stop, drained writers, zero active processes and a recorded
exit code. A must additionally commit the original operation/result and finish
its retained cleanup owners. A row status, an expired PID or a graph Boolean
alone cannot permit input-sync, release a claim/lease or declare Run completion.

Cancellation, deadline or storage-fault cleanup stays with the trusted original
runtime owner. It cannot require a new model decision or another model-issued
manage_process call. Unknown/not-stopped work retains ownership and claims.
Only settled evidence may release the resource gate, after which ordinary
current input/control admission is still checked by the existing path.

## Next Consumption

B's stable candidate should publish its exact plain port signatures, original
operation/receipt identity and graph/version markers in its shared handoff.
A2 can then implement the existing T ledger port and real Gateway consumer
against that boundary; A1 owns shared scheduler/capture/execution-owner/SQL
migration integration. New migration numbers and frozen contract publication
remain A1-coordinated. C supplies actual retained process/Job/output evidence.

No production profile, catalog, frozen tool schema, current graph or desktop
capability is selected by this record. No new test is required for this
documentation-only interface inventory; production acceptance remains open.
Any discovered defect is routed to the dedicated bug-fix chat per user policy.
