# Required Validation Scopes

## Stable Consumer

This A2 increment follows applicability reader `86a8c52` and implements the
required-scope aggregation in design 04 section 7.2. It is a trusted read
capability over the existing SQLite ledger and registered raw artifacts.

```python
reader = ValidationRequirementsService(
    ValidationApplicabilityService(original_scheduler, original_store),
)
assessment = reader.inspect(
    original_identity,
    requirements_ref=current_registered_requirements,
    scopes=(required_unit_request, required_integration_request),
)
```

`scopes` must be a tuple of 1-16 complete `ValidationRequest` templates with
unique scope IDs and the exact supplied requirements reference. The trusted
caller owns the complete required-scope policy. Neither model text nor a
renderer-selected subset establishes required coverage. Templates are copied
into canonical bytes before reading; later changes to a request's mutable
reference dictionary cannot alter this observation. Order does not change the
selection digest.

Every request field participates in specification matching, including complete
manifest/environment selections, interpreter, discovery directories/pattern,
report directory, execution/output limits and requirements reference. Only
`supersedes_id` is normalized because it describes the individual rerun, not
required coverage. This intentionally makes differing specifications
inconclusive even if their scope IDs match.

## Result And Selection

`ValidationAssessment` is immutable and contains identity, requirements ref,
selection digest, overall `current_status`, ordered per-scope assessments,
`unresolved_scope_ids`, whole-query reasons and observation start/end times.
`atomic_snapshot` remains false.

Each `ValidationScopeAssessment` includes the required specification digest,
status/reasons, the selected original `ValidationApplicability` when available,
all original validation IDs in that scope, and `pending_call_ids`. Here pending
means the original registered call lacks a validation record; it is not a
claim that a child process is running. The original call/lifecycle query remains
authoritative for physical execution state. Missing/incomplete calls are never
executed, retried, settled or cancelled by this reader.

Selection uses explicit same-scope supersession links, verified against the
original registered request bytes and full manifest selection. It does not
choose the newest timestamp. Two incomparable completed heads remain
inconclusive. A pending rerun suppresses the superseded result; its historical
ID is retained, and the current reader does not sample that old head. A unique
completed head is inspected with the existing applicability service; a
required-specification mismatch preserves its observation and adds a reason.

- Every required scope currently passed: overall passed.
- Any applicable definite failure: overall failed, with other unresolved scopes
  retained in `unresolved_scope_ids`.
- No original requests in any required scope: not_run.
- Missing scopes mixed with passed evidence, incomplete registered calls,
  ambiguous reruns, stale specifications or uncertain facts: inconclusive.

Before returning, the whole query rechecks Run/configuration and selected
request/result metadata. A changed Run, new request/record or call transition
invalidates all scope statuses for this observation, including a previously
definite failure. Immutable source changes fault storage. Lease and health are
checked through the original owners; no new scheduling/authorization path is
introduced. Caller-owned absent/foreign requirements references refuse without
poisoning health; corrupt/missing registered bytes fault the shared health gate.

## Bounds And A1 Wiring

At most 16 required scopes and 128 total related requests are read per query.
Each selected template/original request is limited to 1 MiB; original request
documents total at most 16 MiB. The requirements document is at most 16 MiB.
Per-scope result/material/collection bounds remain those of the existing
applicability reader. These are bounded synchronous filesystem observations;
A1 must use its retained worker when exposing a public query or Agent consumer.

The selection digest identifies this query policy; it is not a durable receipt,
an execution authorization, a proof of complete policy or a Run completion
decision. A1 still owns trusted required-scope registration/selection, public
projection and redaction, formal acceptance/finalization, and storing the
terminal assessment in the original transaction. Queries after finalization
must remain separate from the saved terminal assessment. No schema, migration,
shared contract, profile, native catalog version, bootstrap or A65/A66 path is
changed here. Source files are additive and no execution backend is invoked.

The original `CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT` uncertainty remains.
This increment does not provide a trusted child-environment expectation policy
or claim real machine passed. Completed multiple-rerun selection has a pure
policy test; the actual integration exercises a pending original rerun through
Gateway, not fabricated completed ledger rows or a bypass of human approval.

## Evidence

On 2026-12-07 the combined new test modules passed 12 cases in 77.140s, no skips:
7 policy tests and 5 actual Windows/SQLite/Gateway integration tests. The latter
cover original successful execution plus missing scope/specification mismatch,
no execution and pending registration, pending explicit rerun, a pause after
the individual observation returns, and ordinary foreign-reference rejection
versus source-artifact failure. Original validation records remain unchanged.
The integration uses actual native authorization, human approval, reservation,
process execution and C collectors; its current status stays inconclusive.
Synthetic positive/negative policy observations are not machine evidence.

```powershell
.venv/Scripts/python.exe -m unittest tests.runtime.test_validation_requirements tests.integration.test_validation_requirements -v
.venv/Scripts/python.exe -m mypy --strict --follow-imports=normal --no-incremental backend/src/devflow/runtime/validation_requirements.py
```

Strict normal-import/nonincremental typing passed for the new production module.
No historical long matrix, paid request or unaffected platform test was rerun.
