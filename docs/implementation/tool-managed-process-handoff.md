# Managed process candidate and owner handoff

Date: 2026-12-07. Component proposal only; production remains blocked.

`tools/managed_process.py` contains an explicit query/terminate schema proposal,
`ManagedProcessLedger` ordinary capability and `ManageProcessTool` consumer.
There is no resource registry, backend, detached worker, PID input or background
startup implementation. Tests use immutable artifact fixtures and mocked port
responses to verify validation and dispatch only, not real process management.

## A ledger and reservation consumption

A must supply the injected port from its actual durable managed-resource ledger.
Every method receives the original `ReservedInvocation` and `ExecutionControl`.
`resolve(invocation, resource_id, control)` obtains the fixed `ManagedProcessRef`;
the model cannot provide run/workspace/epoch/backend/PID/Job or launch identity.
The tool rejects a different resource, Run, workspace or execution epoch before
authorization or observation. Recovered resources with another launch epoch need
an explicit A protocol extension; this candidate does not guess their authority.

`authorize(invocation, process, operation, control)` must independently validate
query/log-read or terminate authority and the original committed reservation,
scope, live availability, policy, current graph resource gate and resource state.
Query permission never permits terminate. Each actual query/terminate operation
must atomically recheck those facts with its ledger action; the separate check is
not a cached grant or permission to widen the resource. A retains management CAS,
rate/lifetime/resource count bounds, command receipts and unknown operation facts.

`query(..., cursor, max_entries, max_output_bytes, control)` validates that its
cursor belongs to the exact resource and log stream revision, respects all
runtime bounds, and returns saved evidence/observation refs plus bounded ordered
log lines. No arbitrary path or artifact query is accepted by this tool.
`terminate(invocation, process, control)` accepts no log fields and consumes its
own termination authority. The port must retain original C cleanup through
cancellation and deadline handling; no thrown exception permits replay.

The tool checks exact original tool and argument artifact/hash, invocation item
bounds, resource ownership, launch `ProcessIdentity` against the immutable
identity artifact, result `ProcessObservation` against that whole identity,
restricted evidence artifact integrity and bounded log records. A additionally
validates same-Run ledger/artifact ownership and exact execution workspace/policy
bindings; artifact digest validation by itself cannot prove those database facts.

Only state=stopped, verified tree stop, drained writers, zero active processes and
a recorded exit code constitute verified stop. Running/unknown/incomplete stop
after terminate returns a candidate `unknown` with `EXECUTION_STOP_UNVERIFIED`.
A's handler must persist it as `AdapterResult.unknown`, never a success envelope.
Malformed or foreign facts after termination are also unresolved side effects:
the existing Executor/Gateway unknown evidence path must retain them, not retry.
Verified cleanup facts can be returned after cancellation intent for original
runtime settlement; they do not authorize new work or declare the Run complete.

## B and C gates

B must provide the resource-only graph execution segment and durable recovery
position. While a resource/writer is active, only bounded query/terminate may run;
ordinary tools, input application, validation and completion stay blocked.
Pause waits for the safe resource boundary; unknown stop remains recovery-blocked.
Cancellation/deadline/storage cleanup remains a trusted runtime operation and
must never depend on another model call to this tool.

C must provide real original PID/creation-time/Job identity, tree stop and output
writer drainage. A ledger transition or expired PID alone is not stop evidence.
No PowerShell or other capability gate is bypassed; see tool-powershell-handoff.md.
Neither the frozen process_started shape nor these schema/fixture checks enable
background execute_shell or installed production manage_process.

## Production consumption proposal

After A/B/C acceptance, publish an independent immutable manage_process definition
and versioned effect/permission/resource profiles, initially disabled. Register a
trusted Executor handler around this consumer, with original reservation gating,
data/evidence publication and unknown mapping. Query and terminate require
operation-derived authorization; no tool-wide read_only claim is valid. Retain
old catalogs/approvals and review provider exposure only after this contract is
published. No runtime/shared port/frozen contract files are changed by T here.

## Verification record

`.venv/Scripts/python.exe -m unittest tests.tools.test_managed_process -v` passed
14 component cases in 1.340 seconds without skips. Strict normal-import mypy
passed the production candidate module; scoped whitespace checks passed. Tests
cover exact original invocation/arguments, resource/run/workspace/epoch identity,
separate query/terminate authority, item/byte/cursor limits, swapped PID/backend,
corrupt artifact, unknown stop and cancellation without retries. Schema subset
compilation and mocked port fixtures are included only as component evidence.

The initial run exposed a test fixture construction error: the frozen execution
schema already rejects stopped-with-undrained-writers before serializing it. The
negative now deliberately stores that malformed wire document and verifies its
rejection after one original terminate call; no production assertion was relaxed.
Initial strict mypy also required literal TypedDict field access and a validated
JSON object cast, both fixed without changing resource semantics.

Independent review then reproduced `1.0`/`100.0` reaching the integer ledger
parameters. Query bounds now require exact Python integers before resolution,
and both counterexamples reject without any ledger call. The final 15 component
cases passed within the 86-case affected run in 14.356s, without skips. These
remain mocked-ledger evidence, not background production acceptance.
