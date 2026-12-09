# B Logical Replan Replay Evidence

## B124 Scope

Status: diagnostic complete; production defect B-BUG-005 remains open.
Date: 2026-12-08. Immutable production baseline: `3f7d770`.

The opt-in probe is `tests/agent/logical_replan_probe.py`. It intentionally does
not use the `test_*.py` discovery name because its final assertion currently
fails. It is not marked expectedFailure and must exit nonzero until repaired.
Final SHA256:
`36a2ae8fd4e15b4694a4d355baeb1251a9b46132acb286e4318a5f7d4fe13a75`.
The shared checkout and isolated worktree contained identical probe bytes.

The fixture reuses actual logical Run creation, registered Windows BackendOwner,
original AgentExecutionOwner/RunDriver, two SQLite stores, source/role services,
LangChain ChatOpenAI, accounting and terminal handling. Only model responses and
HTTP transport are offline fixtures. max_loops=2 permits planner and actor; the
actor returns a valid replan_request. No tool operation or paid endpoint is used.

## Controlled Replay Window

1. Hold the original coordinator just before advancing the actor's exact
   dispatch_decision checkpoint. Read that stopped snapshot through the original
   adapter and retain both checkpoint tables byte-value-for-byte-value.
2. Invoke that graph's actual dispatch runnable with the saved state. Its real
   ledger commits one replan and one plan invalidation, and returns the original
   reason as trigger_ref. No checkpoint or pending-write row changes.
3. Construct a fresh B adapter with the same original saver and identity. Its
   inspected position must equal the original position, then stop/drain it. This
   is adapter reconstruction, not replacing the coordinator or execution epoch.
4. Read the original role decision; its ledger replay returns the same reason.
   A changed reason is refused without an extra replan row.
5. Release the original coordinator to reenter the saved checkpoint. The next
   planner role request must retain the committed replan reason as its purpose.
   No third context build or model request is allowed by this probe.

This explicitly invokes one original node outside its normal saver advancement
to establish the commit-before-checkpoint window. It does not claim process
termination, a real disk failure, cross-epoch recovery or ordinary HTTP driving
of that injected window. Production decision/ledger functions are not mocked.

## Results

| Run | Result | Meaning |
| --- | --- | --- |
| Initial version | 1 passed, 102.158s | Verified replan receipt, no recount and terminal cleanup; omitted the next-planner purpose assertion and therefore did not establish correct trigger replay. |
| Purpose assertion added | 1 failed, 89.634s | Actual `artifact_7a49bf47f6344e6ca75d3d21683a04f0` differed from committed `artifact_a28c94af10d64c2aa77ebff03808a7d5`. |
| Final diagnostic | 1 failed, 89.206s, no skips | Moved the binding assertion after all terminal/accounting/cleanup checks; printed the exact mismatch below. Original test process exited 1 normally. |

Final original checkpoint: `1f1f28f8-6a95-666e-800c-36eb13062a7b`.

| Fact | Observed Value |
| --- | --- |
| Original saved trigger | `artifact_f5a1d75ae19646ef8d4322e6a17299af` |
| Committed replan reason | `artifact_7d62d34c922f4496abd28087164e88b6` |
| First dispatch returned trigger | `artifact_7d62d34c922f4496abd28087164e88b6` |
| Replayed next-planner purpose | `artifact_f5a1d75ae19646ef8d4322e6a17299af` |
| Actual model roles | planner, actor |
| Logical steps / attempts / tokens | 2 / 2 / 40 |
| Replan rows / invalidation rows | 1 / 1 |
| Driver terminal result | failed / MODEL_LOOP_LIMIT_REACHED |
| Validation / remaining claims | not_run / 0 |
| Original transport close counts | 1, 1 |

All preceding final assertions passed: no legacy loop counters, no tool calls,
no completion candidate, all graph segments settled, no active reservation,
exactly one finished event and successful terminal-owner release. Inherited
cleanup drained the original Owner before store/lease cleanup. There is no
remaining B124 command session. This records a functional binding failure;
raising observation timeouts or the initial weaker pass cannot close it.

## Diagnosis And Repair Boundary

`agent/run_graph.py:dispatch` loads the accepted role decision, obtains the
current basis and validates freshness before it reaches record_replan. The
replan's own committed plan invalidation changes that basis. The stale branch
returns only route=input_sync, preserving the old checkpoint trigger.
`prepare_role` then passes that trigger to
`AgentRuntimeService.prepare_role_request`, which persists it as purpose_ref.

`AgentLedger.record_replan` already has an exact prior-row branch that validates
the stored original decision and returns its reason; the probe verifies both
its successful replay and changed-ref refusal. The graph's earlier freshness
branch bypasses this receipt restoration. A repair needs an explicit distinction
between already-committed facts and authorization for a new stale decision,
including the ordinary input/source-change case with no committed receipt.

Only the wrong next-planner binding is established. Because the N+1 step hits
the typed limit before context construction or HTTP, this probe does not show
what a later prompt would include, whether a later model would still see the
reason through other sources, or any unsafe downstream action.

No production changes or independent review are claimed. This complex boundary
is listed in bug-list-b-c.md, with no assigned writer and no direct bugfix-chat
message. B owns graph/probe paths; A owns ledger/facade paths. No frozen schema,
dependency, credential-file access or public capability changed. B6 remains
disabled and the overall B goal is not complete.

## Reproduction

Use the isolated worktree at
`C:\Users\24586\.codex\worktrees\b124-logical-replan\DevFlow`, detached at
`3f7d770`, with the exact probe bytes above. The existing repository virtualenv
contains the locked production dependencies. Expected current result: exit 1,
one purpose-ref assertion failure after cleanup checks.

```powershell
& 'D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe' -c "import sys; sys.path[:0]=['backend/src','.']; import unittest; unittest.main(module='tests.agent.logical_replan_probe', verbosity=2)"
```

## B157 Committed Repair Acceptance

B-BUG-005's original commit-before-checkpoint trigger defect is closed at source.
The previous failures remain historical evidence. The repair is committed in
b158353; B independently reran the unchanged original probe on clean36f4aea in
the reused b155-fallback-approvals checkout (branch codex/b157-repair-consumers).
No new worktree, production edit, network request or dependency change occurred.

The original Owner/SQLite/LangChain offline probe passed1/39.213s/no skips.
Checkpoint1f1f3912-9ae3-614a-800c-47058159b19f retained the old trigger
artifact_1e73e28ff99640838d5b6b5d77a2365b. The actual committed reason,
first dispatch trigger and replayed next planner purpose all equal
artifact_dae655c8c77243a6bedd9f76e0e68b4a. One replan/invalidation, two logical
steps/attempts,40tokens, no third context/request/tool call, one finished event,
settled segments, no reservation or claim and two original transport closes
all passed before terminal-owner release. The expected result remains
failed/MODEL_LOOP_LIMIT_REACHED/not_run, not semantic task success.

Three additional original regressions passed3/4.134s/no skips on the same clean
source: stale replan without a committed receipt cannot restore/count; changed
receipt/graph binding rejects; original ledger requires exact identity/decision/
prepared-step and remains read-only on valid or rejected receipt reads. No
source/authorization gate was disabled to make replay pass.

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.agent.logical_replan_probe",verbosity=2)'
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module=None,argv=["unittest","tests.agent.test_agent_ledger_composition.AgentLedgerGraphChecks.test_stale_replan_without_receipt_does_not_count_or_restore_trigger","tests.agent.test_run_graph.RunGraphTests.test_committed_replan_rejects_changed_receipt_and_graph_binding","tests.runtime.test_agent_ledger.AgentLedgerTests.test_replan_receipt_requires_exact_identity_and_original_decision","-v"])'
```

This closes only the original same-owner unchanged-checkpoint replay defect.
It does not establish process-kill/old-epoch recovery, later planner prompt
quality, machine validation, installed behavior or G3. Production repair and
author review evidence remains in bugfix-replan-replay.md; no new writer or
inter-chat message was needed for this independent consumer acceptance.
