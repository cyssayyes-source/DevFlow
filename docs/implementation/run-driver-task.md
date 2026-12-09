# A51 Retained Run Driver

## Ownership

- Root: `runtime/run_driver.py`, focused driver tests and integration/documentation.
- Coordinator subtask: only `runtime/dispatch.py` and new
  `tests/integration/test_graph_owner_access.py`.
- Independent review: read-only review of driver/callback/capture ownership.
- No changes to B/C production paths, frozen contracts, or public capabilities.

## Coordinator Access

Expose internal callbacks `verify_prepared_step(identity, step)`,
`inspect_stopped_boundary(expected)`, and
`verify_completion_candidate(expected, candidate_ref)`. Delegate to the exact
original adapter, never the last global adapter for another Run. Model proof is
only from the unique current active driver. Boundary/completion proof uses the
original latest settled driver and exact position/drain/segment identity, with
business checks before and after awaits and lifecycle coverage. Retain only the
latest stopped reader per Run; existing original cleanup ownership is unchanged.
Fresh coordinators do not invent retirement proof from historical rows.

The stopped reader comes from B63 `e5974e4`. Current control reasons are usable
only when verified. No raw checkpoint dictionaries or framework state escape to
the driver. Unsupported adapter methods fail closed without changing GraphPort.

## Driver

The driver binds the actual same scheduler, runtime, coordinator, activity,
supervisor, pause, cancellation, failure and finalization services for one Run.
It retains one loop task and current segment/position; passive waiter cancellation
must not cancel that task. Idle polling is bounded and does not write graph state.
Only each real operation is registered with lifecycle ingress. No permanent
operation token may make human/paused capture impossible.

Start only an originally profiled/configured Run with no previous segments.
Initial state comes from the original trigger. Repeated requests use the original
segment identity. Normal advance, explicit input application, exact pending human
intent, durable retry time, pause confirmation, cancellation and verified success
use existing services. Retry polling must not repeatedly advance the graph.
Storage fault closes all original owners. Unknown/control refusal never becomes
success or implicit retry. Existing verified capacity/deadline/active failure
paths may be reused; other fault/control reasons retain claim and explicit stop.

Capture must see real turns and pending cleanup. Idle driver must not acquire
maintenance privileges or dispatch during capture. Unverified cleanup stays
owned and retryable. Public execution and backend credential bootstrap remain
closed pending the complete product assembly.
