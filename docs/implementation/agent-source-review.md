# Agent Source Independent Review

Date: 2026-12-06. Scope: migration 0021, `AgentSourceService`, its narrow
`GenericContextSourceService` hooks and production `AgentLedger` composition.
No production/test edits or commits were made by this reviewer.

## Finding: P2 - New Step Evidence Invalidates Unrelated Prior Acceptance

Confirmed with actual SQLite, source/role services, ModelGateway and offline SDK
requests. `agent_sources.py:81` accumulates semantic candidates for the entire
current plan; `agent_sources.py:149` hashes that complete list as the decision
evidence digest. `agent_ledger.py:212` requires every prior step acceptance's
digest to equal the latest whole-plan digest, and line 219 permanently records
`basis_changed` when they differ.

A valid two-step dependency plan cannot progress through the second evaluator:

1. Publish a plan with required `explain` and `followup` steps; `followup` depends
   on `explain`. Both use the fixture's valid semantic acceptance criterion.
2. Adopt the first actor candidate, then evaluator acceptance, and call actual
   `AgentLedger.accept_step`. `plan_snapshot.accepted_step_ids` is `{'explain'}`.
3. Adopt an actor candidate for `followup`, then its evaluator acceptance. The
   source service correctly adds the second candidate to the new role snapshot.
4. Calling `plan_snapshot` now returns an empty accepted set and commits a
   `basis_changed` invalidation for the first acceptance. Calling `accept_step`
   for the second evaluator raises `AGENT_DEPENDENCY_NOT_ACCEPTED`.

No Run epoch, input watermark, context revision, plan, original source validity,
file or acceptance prerequisite changed. The only new fact is the second
semantic candidate. This is not an unknown-effect or machine-evidence case.
It violates the dependency progression described by design 10 sections on
step acceptance and applicable evidence. Repeating the workflow cannot retain
both acceptances while each new candidate changes the shared digest.

The reproduction ran a temporary stdin `unittest` subclass of
`tests.runtime.test_agent_sources.AgentSourceTests`, using `adopt_role` for all
five actual model responses. It completed in 45.862 seconds without skips.
Observed output:

```text
accepted_before= frozenset({'explain'})
accepted_after= frozenset()
invalidations= [(<first acceptance id>, 'basis_changed')]
AGENT_DEPENDENCY_NOT_ACCEPTED
```

The initial probe used the wrong test accessor `accepted_steps`; it stopped at
an AttributeError before the second step. The corrected probe above uses the
published `accepted_step_ids` field and reproduces the production defect.

Correction should preserve exact decision-basis freshness at dispatch/adoption,
while revalidating each accepted step against its original applicable evidence
and actual current prerequisites. Simply ignoring evidence changes would lose
the existing revocation/invalidation guarantee. Add a regression that completes
two dependent semantic steps, plus original evidence/source invalidation cases.

## Other Verification

The actual first-control-context RunGraph selection and real GraphCoordinator
`apply_inputs` refresh tests both passed independently (2 tests, 22.015 seconds,
no skips). Their checks include zero control-refresh model requests and the old
plan's persisted invalidation after new confirmed input.

Code inspection confirmed separate original-lineage and dispatch-freshness
paths, immutable role snapshots/bindings, exact scope matching and rejection of
old input snapshots. No additional concrete defect was established in this
review. The documented latest-assembly callback assumes serial role preparation;
arbitrary concurrent role scheduling remains outside this delivered scope.

This review is not bootstrap AgentRuntime, machine verification, A6 recovery or
G3 acceptance. The confirmed two-step issue remains open at this review point.

## Implementer Resolution

The finding above is corrected by the optional DB-only AgentLedger
`acceptance_check` capability, supplied as `sources.acceptance_check` in actual
source composition. This keeps exact whole-snapshot freshness for model requests
and rechecks each accepted step's original registered source lineage separately.
Every original evidence entry must remain canonically identical in the actual
valid evidence set. Additional same-step candidates invalidate the acceptance;
other-step additions preserve it. Epoch/input/plan and dependency checks still
apply, and callers without this capability retain exact digest comparison.

Implementer verification completed: all11 actual source tests passed in257.720s,
the final dependent-step test passed separately in84.854s, and14 existing ledger
tests passed in31.203s, without skips. The dependent workflow completes both
steps and stages one idempotent report while retaining Run running/claim; it also
asserts that old model dispatch scope and a forged current digest are refused.
Two additional regressions prove persistent invalidation after original evidence
revocation plus fresh control context, and after a new candidate for the same
step. Strict mypy for both production modules and whitespace checks passed.
No production/public contract or migration changed for this correction. These
are implementer results; they do not rewrite the original independent finding or
claim another independent review, bootstrap activation, A6 or G3 acceptance.
