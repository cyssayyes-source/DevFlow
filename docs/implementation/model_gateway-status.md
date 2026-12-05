# A4 model gateway status

Component complete for root review; no commit made. Owned files:

- `backend/migrations/0009_model_ledger.sql`
- `backend/src/devflow/runtime/models.py`
- `tests/runtime/test_models.py`

Consumer follow-up resolved: SourceGuard.context_sha256 now binds canonical
request.context, independently of ModelInputBundle/input_ref hash. Preparation
requires the exact role-specific role-output schema URI, with all four mappings
checked against B role_output_schema. A production runtime keeps these public
schema references locally to avoid importing B's optional Provider SDK through
role_output -> infrastructure.models.__init__; integration tests use B directly.
The new real ContextBuilder -> SQLite adoption -> decision_source ->
prepare_role_output -> registered bytes -> bind_role_output test passes. Whole-input
hash substitution, input hash substitution and wrong-role/arbitrary schema are
negative tests. Python 3.12 and 3.13 now each pass 28 tests; strict mypy passes.
A fresh runtime.models import confirms `openai` is absent from sys.modules.

2026-12-06 verification: 24 tests pass on Python 3.12 and 3.13, real SQLite,
ArtifactStore and async owned-provider fixtures. SQLite migration/storage suite
22 tests passes. `mypy .../runtime/models.py` passes strict checks, including imports
after B's two typing fixes. Root fixed nullable Run optional projection during testing.

Constructor: `ModelGateway(database, scheduler, artifacts, provider_factory,
source_check=..., checkpoint_check=..., tool_check=None, clock=..., jitter=...)`.
`source_check(tx, basis,
server_now)` is a trusted database-only validity check; no external I/O inside UoW.
`checkpoint_check(identity, PreparedModelStep)` is an async read-only coordinator
capability that verifies the immutable prepared step is present in the durable
checkpoint before any attempt reservation. It is required, never inferred from a
Provider result or supplied by an HTTP caller. Root must wire both to real facts.

Preparation persists role, expected output schema, exact input hash/profile,
DecisionBasis and conservative input bound. Provider factory creates one dedicated
provider per attempt; Gateway owns, joins and closes it before recording local
retirement. Root context/role integration remains separate.

Frozen Run budget has token/attempt/time limits, no currency/cost ceiling. Gateway
will record currency cost as unknown, never invent a configured price or promise a
monetary maximum. Active time reservation uses attempt timeout plus retained retry
delay; shared graph/tool active accounting must later use the same account.

## API and invariants

- `register_step(identity, request_id, frozen_v2_step_request, role=...,
  expected_output_schema=..., basis=DecisionBasis, input_token_bound=...,
  counter_version=...) -> PreparedModelStep`: actual artifact read before UoW,
  same-Run raw ownership/hash, exact ModelInputBundle/profile, immutable preparation
  and idempotent request binding. Compactor rejected. Non-actor tools rejected.
- `request_once(identity, prepared) -> ModelOutcome`: verifies durable checkpoint,
  reserves with CAS and immutable actual request, calls one dedicated Provider,
  joins request and closes Provider before independent runtime retirement facts.
  Repeated scheduling returns accepted or unsettled state without another request.
- `retry_ready(identity, prepared, outcome)`: checks persisted retirement/retry
  identity, backoff timestamp, exact source, current health/lease/claim/config and
  admission. No sleep or internal request loop. Known transient B error codes only.
- `record_usage(attempt_id, evidence_id, revision=..., usage=...)`: trusted billing
  source, strictly sequential revision and identity collision checks; updates only
  delta, including after terminal Run, without changing adoption or terminal state.
- `decision_source(identity, outcome) -> (Role, expected_schema, DecisionSource)`:
  only current completed adopted response. Superseded accepted history remains
  stored but cannot authorize downstream parsing/execution.
- `budget(run_id)` returns frozen v2 Budget, includes graph segment count.
- `drain(timeout)` joins tracked request/cleanup tasks and also rejects any own
  unresolved durable reservation, including a Provider.close failure.

Tables: budget_accounts, model_steps, model_attempts, model_retirements,
model_usage_evidence. Response and retirement evidence are immutable; FK ownership,
one unretired local attempt per Run, immutable preparation and retained history are
DB constrained. Budget and model completion events share the settlement transaction.
Cached tokens are a subset, never added to input total. Unknown billing settles to
the conservative input+maximum output bound, then later evidence corrects by delta.
An unverified close retains the reservation and prevents another attempt; a late
successful close settles fees but never adopts a previously unknown attempt.

## Required integration

Root must inject actual source ledger checks and checkpoint reader; test callbacks
are explicit fixtures, no default production success. Nonempty tool exposure is
rejected unless `tool_check(tx, frozen_request, run_config)` verifies the trusted
exact C catalog/availability/provider-name mapping. There is no inference from a
tool name to authorization. Root should reuse that callback at model preparation,
reservation, sending and adoption (already invoked at all those points).

ContextBuilder/role parser preparation, complete model-sourced Message integration,
shared graph/tool active-time meter, orchestration aliases for ModelCallRuntime,
and runtime recovery of a process-crash reserved/requesting attempt remain root
integration work. A crash reservation is held, never reissued automatically.

Frozen v2 Provider result contains no Retry-After field. Backoff is persisted with
bounded exponential jitter; respecting a provider Retry-After needs a new explicit
Provider boundary from B, rather than reading SDK details in A. No currency ceiling
exists in frozen Run budget; currency_cost/price_version remain null until a trusted
price/billing source is wired. No paid requests were made.
