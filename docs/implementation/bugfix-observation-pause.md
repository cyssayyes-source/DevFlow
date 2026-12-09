# Observation Pause Bugfix

## Ownership

The bugfix chat coordinates this handoff from A1 and B. A2 is the sole writer
for the following implementation scope from 2026-12-07. The bugfix chat has no
in-flight edits or tests on these paths and releases them to A2:

- `backend/src/devflow/runtime/agent_ledger.py`
- `tests/agent/test_tool_control_driver.py`
- `backend/src/devflow/runtime/tool_cycle.py`: only `progress_check`, if needed
  to verify completed-group accounting against the original adoption/mapping.
  No current A1 or bugfix work owns this method; A2 is its sole writer for B88.
- Focused observation tests under `tests/runtime/` if required.
- A2 may append reproduction and validation evidence to this record.

A1's in-progress scheduler, inputs, human, execution owner, desktop controls,
API and bootstrap files are excluded. B handed over its tool-control driver
fixture and is not editing the graph or this fixture for the defect.
Additional production files will be recorded here before editing.

## Reported Failure

Baseline B88 `614e294` pauses after the observation loop update commits.
Moving the second pause to immediately after the actual `verify_tool_group`
returns produces `RUN_RECOVERY_REQUIRED` with an unknown graph segment and
`GRAPH_OPERATION_UNVERIFIED`. The original result must be allowed to finish
accounting and checkpoint settlement without granting another operation.

Status: transferred to A2 for narrow reproduction, inner exception capture,
and the minimal fix. No B88 production or test code was changed by the bugfix
chat before this transfer. A65 remains with the bugfix chat.
No paid model requests, credential file reads, checkpoint version replacement,
or relaxation of unknown-segment verification is authorized by this fix.

## A2 Reproduction And Fix

Stable commit: `34fce81`, six A2-owned source/test/progress/handoff paths only.
No shared staged changes or other in-progress repairs were included.

The actual source/SDK/Gateway fixture completed and verified its original read
group, then requested pause before reading observation progress. The new focused
test failed in 38.027s with `RUN_PAUSED`, directly at
`AgentLedger._basis -> RunScheduler._admit -> check_admission`.

The fix gives completed-group accounting its own basis check. It retains the
original identity, lease, native authorization, BackendOwner, healthy gate,
running/non-stopping state, deadline, workspace claim, active budget and source
facts. Pause does not authorize a new action and does not invalidate this
already completed group's accounting. Plan/decision publication and graph,
model and tool admission retain their original pause checks.

`ToolCycleService.progress_check` retains `original_group`, which verifies the
original adopted model candidate, retirement, exact mapping and source. It then
verifies complete/current group results and all original artifact material.
Its duplicate fresh `decision_check` was removed. The ledger still validates
its stored ToolDecision, current basis, original model adoption and source,
using the complete-group verifier for original candidate provenance. Other
decision paths keep the full fresh verifier. No generic AdmissionDenied is
caught or ignored, and no unknown result is promoted.

Evidence so far, all with no paid requests and no skips:

- New narrow real Gateway regression: passed in 48.843s. Original progress
  remains exact, one loop event survives replay, claim stays held, new admission
  still refuses `RUN_PAUSED`, and later tool revocation still refuses progress.
- New real retained RunDriver regression: passed in 181.541s. Pause moves to
  immediately after actual `verify_tool_group`, before observation accounting.
  Original approval/mapping/model attempts stay unchanged, the actual Windows
  patch runs once, one observation is recorded, all graph segments are settled,
  and original-owner cancellation produces the unique terminal result and
  releases the claim only after cleanup.
- Strict normal-import, nonincremental mypy passed both changed runtime modules.
- Focused existing forged-result, unknown-result and revocation regressions:
  all three passed in 113.301s. All test command sessions ended.

Subsequent simple bugs are fixed directly by A1/A2; complex bugs are recorded
in [the A intake list](bug-list-a1-a2.md). This supersedes the earlier blanket
handoff rule. No further direct bug-chat messages are part of this increment.
