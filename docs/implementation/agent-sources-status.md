# Agent source composition

Implementation available for parent review. No public activation or child commit.

Migration0021 is now in the normal migration chain after0019/0020 landed.
An early noncontiguous publication was moved to candidates immediately, tested
there with its exact DDL, then returned once the predecessors existed. Final
verification uses normal full-chain initialization.

Production class: `AgentSourceService(scheduler, store, *, catalog)`.
It uses the same source versions and generic assembly ledger, with migration0021
binding each role assembly to its exact original plan, selected step, known
semantic evidence snapshot, next planner identity and stable question key.

The source boundary must distinguish two operations:

- `source_check` is the ModelGateway freshness gate: exact original assembly plus
  current plan/evidence/input checks before dispatch and adoption.
- `ledger_source_check` checks original immutable lineage and current source
  validity for AgentLedger. A planner source cannot become stale merely because
  its own plan acceptance advanced the head; this is not execution permission.
- `current_basis` supplies AgentLedger's latest registered role assembly; it does
  not replace the immutable original PlanDocument basis.
- `role_context` supplies RoleCandidateService from the original assembly's
  persisted requirements/criteria/evidence/question facts, then rechecks current
  eligibility. Candidate publication never selects its own facts.

Plan/evidence input is generated from actual ledger records as explicitly marked
data and registered to a same-Run immutable artifact. Machine/human evidence and
model/tool continuation remain closed. Tests compose the actual builder,
source service, Gateway, role service and AgentLedger with offline model I/O.

Coordinator setup: `refresh_control_context(identity, request_id, dispatch=spec)`
uses an exact planner/empty-exposure dispatch spec and the actual meter/builder
to register trigger, all confirmed inputs, and verified plan/evidence state before
the first graph segment. Call again after real apply_inputs or source changes,
before plan inspection. It creates no model attempt or external request. New
role preparation uses `prepare_role_state` plus ordinary generic context build;
`register_context` requires exactly one selected mandatory state source and
persists the immutable basis; `basis_for` retrieves its dispatch-eligible basis.

`current_decision_basis(identity, PreparedModelStep)` rechecks the original step,
returning its original basis while still eligible. After a committed plan effect,
it returns real fresh plan/evidence facts with the verified source guard for B to
compare and route input_sync. After source/input invalidation, the coordinator
must first register a fresh control context; missing current facts fail closed.

B startup/input concerns have focused production evidence now: actual RunGraph
start/advance stops at prepare_role after reading the measured control context;
real GraphCoordinator apply_inputs commits a guidance batch, then a new measured
control context lets plan_snapshot invalidate the old plan and select planner.
No new model request occurs in either refresh. The original-planner-commit basis
adapter returns a real new head with the original verified source guard; B's
decision comparison reports STALE_DECISION_BASIS as intended, while the immutable
candidate read uses the original accepted outcome. An intermediate test passed
Gateway's correctly stale outcome as though it were the original accepted
outcome; that test was corrected, with the original failure retained here.

Verification: 27 combined agent-source/generic-source tests passed before
the added control-context cases (282.847s); control initial graph and real input
refresh cases passed separately. Final eight agent-source cases passed in
105.942s, no skips. A final snapshot-watermark review added rejection of an old
snapshot after real apply_inputs; the two affected tests passed in24.148s.
Production agent_sources/sources_v2 strict mypy passed after the final change.

First four-role integration passed with actual OpenAI SDK MockTransport,
GenericModelDispatch/ModelGateway, durable checkpoint stores, RoleCandidateService
and AgentLedger. No source/candidate/criteria callbacks are fixture allowlists.
Original planner state revocation and exact scope tamper cases also passed.
Initial pending-input test found graph_control admission was too permissive for
role state preparation; explicit context-watermark checks now apply during both
preparation and registration, with actual apply_inputs regression.

Only input/graph/SDK transport orchestration is fixture composition; business
sources, candidate authority, requirements/criteria, adoption, artifact ownership,
plan acceptance and current-basis checks are production services. The tests do
not claim bootstrap AgentRuntime, machine verification or G3 success.

Parent integration concern: AgentLedger currently asks its current_basis callback
without a specific decision. Current implementation selects latest bound assembly;
this matches serial graph role preparation, but cannot identify a delayed original
decision after another assembly is prepared. Current decision methods should
derive the exact original step basis and independently refresh facts, while
plan_snapshot/completion probes use latest role state. Please review this before
claiming arbitrary concurrent role scheduling. No public scheduler is enabled.

## Acceptance Scope Correction

AgentLedger now accepts optional DB-only
`acceptance_check(tx, accepted_basis, current_basis, server_now)`. Composition
using AgentSourceService must pass `sources.acceptance_check`; omission retains
the previous conservative exact global digest comparison for other callers.
The new checker requires both registered bases and current dispatch scope,
retains every original evidence item byte-for-byte in the actual valid set,
and rejects additional candidates for the already accepted step. Append-only
evidence for another step does not invalidate unrelated acceptance. Original
source revocation, input/epoch/plan changes and dependency checks remain active.

The final two-step dependent workflow passed (84.854s, no skip), including exact
old-dispatch rejection, tampered current-basis rejection, two retained acceptances,
idempotent completion staging and a still-running Run with its claim. Original
evidence revocation after real control refresh and new candidate for the same
accepted step both retained durable invalidation in their targeted runs. Existing
14 AgentLedger tests passed (31.203s); strict checking of both production modules
passed after the final canonical evidence comparison. All11 source regressions
passed (257.720s, no skips). The first targeted run had one test-only accessor error
(`AcceptStep.step_id` instead of `AcceptStep.source.basis.step_id`); it was fixed,
and the final two-step run above passed.
