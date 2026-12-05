# A role candidate publication

Status: owner review follow-up complete; ready for root assembly review and
explicit-path commit. No commit by child.
Full dual-provider regression passed: 43 tests, 516.793 seconds, no skips.
The final removal of the original-group operation guard was verified separately
by four readback/settlement regressions (73.686 seconds), all passing.
Both adapters use actual SDKs with offline HTTP, real business SQLite and actual
persistent LangGraph checkpoints. Strict mypy with normal imports and no
incremental cache passed after the final production change.

Owned paths: migration0018, runtime/role_candidates.py,
tests/runtime/test_role_candidates.py and this document. No commits by child.

Implemented interface:

- `RoleCandidateService(scheduler, store, *, context, source_check)`.
- `context(tx, identity, source) -> RoleCandidateContext` is mandatory trusted
  database-only composition. It supplies the exact current basis, known evidence,
  criteria, plan requirements/pointer and question key. Source verification is a
  separate mandatory callback with the same signature as AgentLedger.
- `prepare(identity, outcome) -> PreparedRoleCandidate` performs adopted-result
  lookup, pure B parsing and immutable publication outside a write transaction.
  Registered replay reuses the original candidate/group/call identities.
- `register(tx, identity, prepared) -> RoleDecision` verifies process-local HMAC,
  original adoption and fresh trusted context, then stages immutable registration.
  Caller commits. It performs no filesystem, network or asynchronous work.
- `async load_role_decision(identity, outcome) -> RoleDecision` composes the two
  operations for B's port. `decision_check(tx, identity, decision)` is DB-only and
  suitable for AgentLedger's mandatory verifier.
- `group_check(tx, identity, group) -> tuple[ToolCallMapping, ...]` verifies the
  full original mapping with current source/admission facts.
- `original_group(tx, identity, group) -> tuple[ToolCallMapping, ...]` verifies
  committed adoption, original context and mapping without granting current
  authority. `async load_tool_group(identity, group_ref)` uses this readback.
  Mapping JSON is defensive on access.

This unit only accepts model.v2. It does not implement tool execution, evidence
generation, plan acceptance, recovery takeover or a complete AgentRuntime.

## Persistence and integration

`role_candidates` stores the original adopted source, role/schema-bound candidate
bytes, exact trusted context and decision, once per model step. `role_tool_groups`
and `role_tool_mappings` retain ordered original provider calls and fresh server
call IDs. Provider call uniqueness is scoped to the original attempt. Registered
replay performs DB-only validation and returns the first committed references;
competing unregistered publications cannot replace its mapping.

`PreparedRoleCandidate` is process-local, signed and immutable. A restart must
call prepare/load again; it cannot register an object issued by another service.
The native group artifact has internal format `devflow.native-call-group.v1`,
same-Run restricted classification and full source/candidate/profile/catalog/
exposure plus ordered calls. It is not a new public wire schema.

The trusted context callback must return facts for the original model step and
its original source assembly. A later actor/evaluator assembly must not replace
that basis. Changes between parsing and registration are rejected. The tests'
context callback deliberately supplies no plan or machine evidence; production
composition must provide actual verified plan/criteria/question/evidence facts.

Already registered `load_role_decision`/`prepare` replay and `load_tool_group`
decode the original persisted context and verify exact immutable adoption,
artifact metadata and mapping. They still require the held lease and exact
Run/thread/epoch/graph/state/worker identity, but do not require fresh source,
input, ready or pause eligibility. New prepare/register and fresh
decision_check/group_check retain those checks. The original context callback
is not invoked by immutable readback. No new execution permission is granted.

Follow-up verification covers source revocation, pending input, pause and changed
trusted context, with exact original decision/group/mapping replay and no fresh
source callback or artifact I/O. Forged outcome/group/epoch/thread/graph/state/
worker reads remain rejected, and new registration/current checks remain closed.
The context-change test explicitly substitutes the resolver's plan pointer; it
does not claim a real plan acceptance. The separate AgentSource owner now has
`test_planner_committed_effect_yields_comparable_current_basis` covering actual
accepted-plan readback; that owner's result is reported separately.

Owner review of the full candidate/adoption/mapping implementation identified no
additional issue within this scope. Current execution permission still requires
the production ToolCycle/Gateway verifier in the actual reservation transaction.

Integration note for the ToolGateway result-settlement callback: fresh
group_check/decision_check intentionally use UoW failure protection. Do not catch
their denial inside a transaction and then expect that same UoW to commit usage
or physical completion. The assembly must run its DB-only immutable verifier and
separate non-poisoning source-freshness predicate for late adoption settlement,
or inspect failure before entering the settlement write transaction. Reservation
failures should keep the fail-closed UoW behavior.
`original_group` is deliberately read-only without an enclosing UoW operation
guard: a caller can catch its semantic denial while committing actual settlement
facts. Any underlying SQLite execution/fetch failure still poisons the UoW through
the existing database guard. Readback regressions commit a rejected-adoption
receipt after a forged mapping is refused; they do not claim full ToolGateway
settlement integration.

`decision_check` and `group_check` are read-only database capabilities wrapped in
UoW failure protection. They do not read files, call models, execute tools or
authorize effects. They also verify same-Run artifact metadata and the exact
stored candidate/decision/mapping relationship. Future ToolCycle must separately
obtain execution admission, original approval and exact tool/schema authorization.
