# Agent ledger implementation

Implementation verified for this component. Owned migration0017_agent_ledger.sql,
runtime/agent_ledger.py and tests/runtime/test_agent_ledger.py.

Implemented constructor: AgentLedger(scheduler, store, *,
current_basis: Callable[[SqliteUnitOfWork, GraphIdentity], DecisionBasis],
source_check: Callable[[SqliteUnitOfWork, DecisionBasis, datetime], None],
decision_check: Callable[[SqliteUnitOfWork, GraphIdentity, RoleDecision], None]).
All three are mandatory trusted composition capabilities. The ledger separately
checks actual model_steps accepted_attempt_id/response_ref/role/basis and retired
completed attempt. decision_check must bind the registered candidate bytes to
that adopted output (the role-output producer), not authorize model text.

configure(identity, requirements, policy) fixes immutable perRun requirements and
loop policy. AgentRuntime async methods cover plan_snapshot,
load_plan_proposal, accept_plan, acceptance_evidence, accept_step, record_replan,
completion_ready, stage_completion, loop_snapshot and persist_loop_update.
Machine/human acceptance stays rejected without its authoritative ledger.
Semantic evidence derives only from adopted evaluator acceptance and current
criterion membership. Completion only inserts a candidate, never terminalizes.

Original plan artifacts and active plan views retain the exact original model
basis, including the planner assembly. PlanSnapshot.current_basis is that basis
after its current input/context/epoch and source validity have been verified.
Step acceptance separately checks the fresh evidence digest and its original
evaluator sources. Input/replan invalidate old step acceptances by append-only
records, without erasing provenance or counters.

Loop events derive exact stable event identity/digests from adopted role decisions
using B run_graph conventions; unknown observations and absent tool-group mapping
remain rejected. B helper is record_loop_event/verify_loop_update (there is no
apply_loop_event symbol). No caller-selected counters are accepted.

`register_decision(identity, decision, role=...)` is mandatory after the trusted
role parser publishes its exact candidate. It stores the immutable role DTO and
canonical candidate after checking the actual adopted/retired attempt and the
mandatory decision callback. It rejects conflicting reinterpretation of one
model_step. Async ledger methods consume only this registered decision.

Current tests: real business SQLite, ModelGateway offline Provider, B
prepare_role_output/bind_role_output and actual artifact storage. They exercise
semantic plan/evaluator/reporter chain, candidate-only completion retaining the
Run/claim, rejected machine acceptance, source revocation, receipt tamper,
loop replay/restart/concurrent CAS, replan/input invalidation and SQL immutable
history. Input watermark advancement is an explicit fixture, not proof of
GraphCoordinator input application. Source/candidate verifier callbacks are
trusted fixtures for this unit; production composition must supply concrete
source and role parser registry verification. No bootstrap activation.

Final A14 + B2 consumer tests passed (16 tests, 35.861s, no skips), including
different role assemblies, fresh evidence, reopen, original-plan-only source
revocation and accepted-plan reload before graph checkpoint persistence.
Root nonincremental strict mypy passed for47 source files before the final
accepted-plan loader change; the changed module was rechecked before commit.
Each test initializes the full migration chain including
0017. The migration adds SQL retention/immutability, adopted role binding and
monotone event-backed loop-version guards. No committed migration was modified.

Remaining deliberately closed boundaries: human/machine evidence writers,
tool-group observation provenance, approval-refresh/report-revision counters,
Run terminalization, public projection/event publication for this independent
ledger. Current event support matches existing B run_graph actor/question/replan
paths. Full graph/source-v2 composition remains root-owned.

Independent review found an accepted-plan reload failure after business commit
but before graph persistence. The loader now checks exact prior plan/decision/
artifact and reuses the immutable plan. It does not update the head or authorize
another effect. B owns the related graph counter rule and actual checkpoint
fault regression; component reuse is not a complete crash recovery claim.
