# Agent ledger independent review

Review complete, 2026-12-06. Read-only production review; no code or test files
modified by this reviewer. Scope: migration 0017, AgentLedger and its actual B
RunGraph consumer. This document is the communication fallback if tool messages
arrive empty.

## Confirmed finding

- P2: accepted planner decisions cannot be reloaded across the business commit /
  graph checkpoint window. `runtime/agent_ledger.py:243-245` always obtains the
  latest plan pointer with `_basis` and compares the original decision with it.
  After `accept_plan` commits, that pointer is the newly accepted plan while the
  decision basis still contains the preceding plan (or None for the first plan).
  B `agent/run_graph.py:195` calls `load_plan_proposal` before replaying
  `accept_plan`, so the latter's idempotent branch does not cover this window.
  Reproduction using the real AgentLedgerTests SQLite/ModelGateway/parser fixture:
  call `decision, plan = await fixture.plan()`, reconstruct the ledger, then
  `await ledger.load_plan_proposal(identity, decision)`. Result:
  `DecisionError STALE_DECISION_BASIS`. The proposed minimum fix is an exact
  already-accepted-plan lookup in the loader, checking original registered
  decision, Run/identity, artifact and immutable document, then returning that
  original plan without trying to publish it again. Separately coordinate B's
  planner dispatch retry: it may see the newly committed head and synthesize a
  `:plan-revision` counter for the first plan, or fail its current-basis precheck.
  An actual business-commit-before-graph-save regression is needed for the whole
  consumer path; direct `accept_plan` replay alone is insufficient.

## Verification

- `python -m unittest tests.runtime.test_agent_ledger
  tests.agent.test_agent_ledger_composition`: 15 tests passed, 35.261 seconds,
  no skips.
- One supplemental read-only fixture case reproduced the accepted-plan reload
  failure, 0.892 seconds. It ran through unittest cleanup; no repository test
  file was created.
- A second supplemental case invoked B's real compiled RunGraph
  `dispatch_decision` node twice with the original accepted planner decision.
  First invocation committed one plan and returned input_sync; second invocation
  failed with `DecisionError STALE_DECISION_BASIS`. Counters remained empty. This
  case used the actual checkpoint-store context and passed its reproduction
  assertions in 1.350 seconds; it did not simulate a process kill.
- Original-plan retention/fresh acceptance evidence changes match the B
  PlanSnapshot contract. Machine/human evidence, observation provenance and
  Run terminalization remain deliberately unavailable and are not findings.
- No other confirmed defect found in 0017's transaction, immutable-history or
  loop CAS paths. Remaining verification gaps: production candidate/source
  composition and a true process-kill test after plan acceptance are still
  outstanding.

## Owner resolution

The A owner added exact already-accepted plan reload with original registered
decision, Run identity and artifact/document matching. A new regression reopens
the ledger, reloads then accepts the original plan, and checks unchanged plan
rows/head plus rejection of a substituted attempt. Final A14+B2 tests passed
(16 tests, 35.861s). B is separately correcting the graph's revision-event
condition to use the original planner basis and testing the checkpoint window.
