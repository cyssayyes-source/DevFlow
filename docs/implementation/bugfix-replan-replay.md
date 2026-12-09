# B-BUG-005: Committed Replan Replay

Commit update 2026-12-09: user-requested source commit `b158353` includes this
verified repair and its exact tests. No reporter-owned intake was modified.

## Ownership / Status

2026-12-08: source fix and focused verification complete. All paths below are
released for reporter review/integration; no command is running. Repair scope:

- `backend/src/devflow/agent/run_graph.py`: dispatch receipt replay only.
- `backend/src/devflow/runtime/ports/agent.py`: read-only replan receipt port.
- `backend/src/devflow/runtime/agent_ledger.py`: exact committed receipt lookup.
- `backend/src/devflow/runtime/agent_runtime.py`: adjacent replan forwarding
  method only; preserve A's unrelated compactor source filtering change.
- `tests/agent/test_agent_ledger_composition.py`, `tests/agent/test_run_graph.py`,
  `tests/runtime/test_agent_ledger.py`: focused replay/counter/identity negatives.
- Existing `tests/agent/logical_replan_probe.py`: executed unchanged, including
  all original assertions and timeouts. Its initial docstring describes the
  pre-fix failure; the result below describes the repaired working tree.

No graph version migration, public contract change, new-model admission bypass,
paid request or credential read is part of this repair. B/C intake remains
reporter-owned. No files are staged or committed by this repair.

## Diagnosis

The original replan transaction commits its reason and plan invalidation before
the graph saves its next trigger. Replay checks the now-current decision basis
first and returns input_sync on staleness, preserving the old trigger. The exact
ledger receipt is never reached. Original B124 failures and limits remain in
[the reporter evidence](session-b-logical-replan.md).

`AgentRuntime.committed_replan(identity, step, decision)` reads only an existing
receipt. The ledger checks current execution identity, the original Run/epoch,
complete registered decision, committed reason, and all five prepared-step
fields (request ID, step ID, role, input ref, input hash). Mismatches refuse.

Dispatch uses the original decision basis only after that exact receipt is
proven. Original role, selected step, input cursor and adopted response checks
still run. Existing legacy loop events replay through the same counter logic,
including exhausted limits; the logical graph retains its own accounting.
The receipt restores trigger_ref without another record_replan call. With no
receipt, the original fresh-basis path remains. Following input synchronization,
new work still requires current authorization and sources.

## Verification

Commands used the repository `.venv/Scripts/python.exe` from the workspace root,
with `sys.path[:0]=['backend/src','.']` for unittest. No paid endpoint, API key
file or real credentials were used.

1. Before the production patch, the new two-case SQLite/graph regression ran
   in 8.391s: committed replay failed because it returned only input_sync;
   stale-without-receipt passed. The failure was not discarded.
2. Initial implementation: full `tests.agent.test_run_graph` and
   `tests.agent.test_agent_ledger_composition`, plus the ledger exact-receipt and
   existing replan-invalidation tests, passed 33 cases in 318.911s, no skips.
3. Final hardening retained the prepared-step check previously supplied by
   current_decision_basis. Five affected cases passed in 13.947s, no skips:
   committed receipt replay, stale without receipt, exhausted-limit replay,
   changed receipt/graph binding, and actual ledger identity/decision/step
   negatives. The ledger test compares the full database dump before/after
   valid and rejected reads; revoked sources still block a subsequent plan read.
4. The unchanged original B124 actual Owner probe passed in 142.046s, no skips.
   The original max_loops=2 test intentionally ends failed with
   MODEL_LOOP_LIMIT_REACHED/not_run; this is the expected bounded outcome.
   Both the first dispatch trigger and next planner purpose equal the committed
   reason `artifact_2744b3bb1b02414c8bef9d2044748f19`, rather than old trigger
   `artifact_af73d096f5c24ccf8bdc6ecec40389ef`. It verifies exactly two logical
   steps, two attempts, 40 tokens, one replan/invalidation, no third request or
   context build, no tools, one finished event, all segments settled, both
   transports closed once, zero claims, and terminal Owner release.
5. Final strict nonincremental mypy passed all four changed production modules;
   scoped git diff --check passed.

Final targeted command:

```powershell
& .venv/Scripts/python.exe -c "import sys; sys.path[:0]=['backend/src','.']; import unittest; unittest.main(module=None, argv=['unittest','tests.agent.test_agent_ledger_composition.AgentLedgerGraphChecks.test_committed_replan_restores_trigger_after_plan_head_invalidation','tests.agent.test_agent_ledger_composition.AgentLedgerGraphChecks.test_stale_replan_without_receipt_does_not_count_or_restore_trigger','tests.agent.test_run_graph.RunGraphTests.test_committed_replan_replays_exhausted_limits_without_new_effect','tests.agent.test_run_graph.RunGraphTests.test_committed_replan_rejects_changed_receipt_and_graph_binding','tests.runtime.test_agent_ledger.AgentLedgerTests.test_replan_receipt_requires_exact_identity_and_original_decision','-v'])"
```

Actual Owner and static commands:

```powershell
& .venv/Scripts/python.exe -c "import sys; sys.path[:0]=['backend/src','.']; import unittest; unittest.main(module='tests.agent.logical_replan_probe', verbosity=2)"
& .venv/Scripts/python.exe -m mypy --follow-imports=silent --no-incremental backend/src/devflow/agent/run_graph.py backend/src/devflow/runtime/ports/agent.py backend/src/devflow/runtime/agent_ledger.py backend/src/devflow/runtime/agent_runtime.py
```

## Integration Evidence

Verification used the shared working tree; HEAD advanced from `11c6999` to
`d884d96` through another chat's compaction feature commit during this repair.
Other chats' dirty infrastructure/desktop/telemetry work was preserved. This
is local source verification, not an isolated commit or installed acceptance.
The bugfix chat did not stage or commit. B/C can update their intake after
reviewing this repair. B-BUG-004 and C-BUG-005/006 remain open.

Final SHA256 (production hashes were unchanged across the actual Owner run):

| Path | SHA256 |
| --- | --- |
| `backend/src/devflow/agent/run_graph.py` | `0852c6a8177f59e6b3e1690078252bc754f236b733a2503a7b41f3c47dcd3005` |
| `backend/src/devflow/runtime/agent_ledger.py` | `5b4bd773639b9732f0e5e0c23f4447e8cad01f69b290a4902e383505ca30fc6a` |
| `backend/src/devflow/runtime/agent_runtime.py` | `ed6a45e836784d7d20464144ef78affcc9d95f828b84f97072a928a07a17d516` |
| `backend/src/devflow/runtime/ports/agent.py` | `a0f15d2168214c3c51febee4211d25a4a60253fe0efbfcc292580fdbf06aa488` |
| `tests/agent/test_run_graph.py` | `14daf5d448c7c5f81f11e3b90f5a0f6e0144bb704bd0feae38241b874685ec7d` |
| `tests/agent/test_agent_ledger_composition.py` | `17f46f5228542c4e51fca2200935a31f0fc78877bddd14bef2f18e8767671cd5` |
| `tests/runtime/test_agent_ledger.py` | `7b6bc2b536b5de6ec6f0d5910587b325b37a3538f6f4e2cd917ac7c24ca9e242` |
| unchanged `tests/agent/logical_replan_probe.py` | `36a2ae8fd4e15b4694a4d355baeb1251a9b46132acb286e4318a5f7d4fe13a75` |
