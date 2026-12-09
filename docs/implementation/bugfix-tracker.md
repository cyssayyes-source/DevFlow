# Bugfix Tracker

This list records defects handed to the bugfix chat. Each item keeps its
original scope and validation evidence.

Reporter-owned intake lists (initialized on 2026-12-07):

- [A1 / A2 intake](bug-list-a1-a2.md): only A1 and A2 write after initialization.
- [B / C intake](bug-list-b-c.md): only B and C write after initialization.

The bugfix chat reads those lists and maintains implementation evidence here.

Current scope: B/C bugs only, per the user's latest instruction. The original
unfinished A65 transfer is preserved in [bugfix-a65-handoff.md](bugfix-a65-handoff.md).
The A1/A2 repair chat subsequently completed it; A1 accepted and committed the
active retry proof in `e0d9278`. The old transfer is not the current status.

The user assigned the Send-to-start, in-session approvals, configurable maximum
loop count (no production budgets), and existing model/API Key integration
feature work entirely to C. All related paths are released to C. This chat
continues only B/C bug repairs; see [feature handoff](bugfix-send-flow-task.md).

## Current Queue

Reconciled against the reporter-owned intake on 2026-12-09. Only B/C edit
that intake; this file records repair work and current verification.

| ID | Current disposition | Evidence / Next owner |
| --- | --- | --- |
| B-BUG-001 | Fixed and committed | A2 `34fce81`; [pause evidence](bugfix-observation-pause.md) |
| B-BUG-002 | Fixed and accepted in A65 | A1 `e0d9278`; [active proof and verification](model-retry-resolution-status.md), [repair results](bugfix-a1-a2-results.md) |
| B-BUG-003 | Fixed and accepted | A64 `48f163b`; [control evidence](desktop-controls-status.md) |
| B-BUG-004 | Worker/replay/supervisor and lineage fixes committed; current-source/acceptance replay and validation preparation compatibility verified; broader synchronous delays remain open | `b158353`, supervisor `41a1cc7`, lineage `34017c3`; [acceptance follow-up](bugfix-acceptance-replay.md): 4 focused + 18 original regressions; [validation specialization](bugfix-validation-preparation.md): 2 focused + original Owner success 170.692s, strict2. All passed without skips; original failures retained |
| B-BUG-005 | Fixed, verified and committed; released for reporter integration | `b158353`; [repair evidence](bugfix-replan-replay.md); 33 regressions, final 5 targeted cases, unchanged actual B124 Owner probe 142.046s, strict4 passed |
| C-BUG-001 | Fixed and accepted | C78 `c98d735`; actual native window opened |
| C-BUG-002 | Closed; C82 source integration accepted | [C82 evidence](../../desktop/docs/session-c-repair-integration.md); original failure exits 1 |
| C-BUG-003 | Superseded; source replacement accepted, installed acceptance pending | C108/C110 Send flow accepted; installed acceptance blocked by C-BUG-006; native pagination never accepted |
| C-BUG-004 | Closed; C82 source integration accepted | [Receipt evidence](bugfix-control-receipts.md); C independently passed 83 regressions |
| C-BUG-005 | Mitigated; programmatic native dialog dismissal open | C93 retains visible parent and joins OS Cancel; [evidence](../../desktop/docs/session-c-offline-model-settings.md) |
| C-BUG-006 | Startup repair available; C-specific acceptance remains open | A repair `41608a7` passed 11 original installed launch/restart checks with the unchanged 20s gate; [repair evidence](bugfix-a12-startup.md). C113 source-question workflow still needs acceptance; original failures preserved |

Commit update 2026-12-09: supervisor acquisition and focused tests were included
in `41a1cc7` by a concurrent shared-index commit, together with A's separate
validation-environment repair. The original commit is preserved. Remaining
verified B004 preparation/replay and B005 receipt changes were committed as
`b158353` through a dedicated index with only this chat's 19 explicit paths.
The shared index was then synchronized only for those committed paths; all
other staged and working-tree changes were preserved.

The queue remains open: B-BUG-004's other synchronous steps and broader
long-history latency, C-BUG-005's programmatic dismissal, and C-BUG-006's
C-specific acceptance remain. B-BUG-004's original five-step success consumer
now passes after the supervisor lock repair, with unchanged source hashes across
the isolated run. Other nodes still take 10-16 seconds synchronously; that
remaining latency is not marked fixed. B-BUG-005 retains its separate verified
source fix awaiting integration.
C-BUG-002/004 source fixes were accepted by C82. Feature ownership remains with
C; source acceptance does not imply installed acceptance.

## Fixed

### B-BUG-004: Logical preparation event-loop blocking

- Update 2026-12-09: current-source and acceptance checks now share only their
  original replay-verification scope. The isolated old-code failure loaded the
  shared trigger 5/8 times; same-time checks now load once, while later-time and
  subsequent calls revalidate. Four focused and 18 original source/history/
  compaction-successor regressions passed. During final Owner verification,
  the validation source subclass was found to omit the previously added
  preparation callback. Its exact optional callback is now forwarded; two
  real SQLite regressions and the unchanged four-request logical Owner success
  consumer passed (170.692s), with strict2. The old native-read consumer's
  catalog 12-versus-8 fixture failure is retained; it sent no model request.
  No timeout was raised and no full native-read acceptance or overall latency
  improvement is claimed for this round. [Replay evidence](bugfix-acceptance-replay.md),
  [subclass evidence](bugfix-validation-preparation.md).
- Update 2026-12-09: the original five-step B119 consumer first failed in 95.276s;
  a diagnostic failed in 126.863s and captured supervisor `database is locked`,
  shared storage fault and original model stop. Earlier passing worker/control
  scenarios did not establish full-history acceptance. The subsequent supervisor
  acquisition repair now passes that unchanged isolated consumer in 278.661s,
  no skips, with all original retirement/replay/accounting/terminal/claim checks.
  Forty-six regressions, the final 24-case targeted set and strict3 passed.
  Only BEGIN acquisition yields/retries; bodies are not replayed, external busy
  bounds remain, and pending freeze/cancel ownership is retained. Original
  failures remain recorded. [Commands and hashes](bugfix-supervisor-writer.md).
- The repeated-replay subproblem is fixed locally: one original `_current` or
  complete-group guard loads its replay once, retaining transaction/thread/time,
  data/schema mutation and full Run binding boundaries. 44 regressions, final
  8 focused cases and strict2 passed. Serial actor preparation was 5.977s ->
  4.567s; planner was 1.676s -> 2.543s, so no uniform speedup is claimed.
  [Commands, failures and hashes](bugfix-replay-validation.md).
- The complete ordinary/historical lineage traversal now retains one existing
  replay-verification scope. The actual Planner/Actor counterexample loaded its
  shared input twice before the fix, once afterward; successive calls and
  ancestor revocation still revalidate. Two focused tests, 16 original source/
  replay regressions and strict1 passed. No overall latency improvement is
  inferred from these counts. [Evidence](bugfix-lineage-replay.md).
- Moved original logical preparation to a retained worker. Lifecycle, model
  capture and drain continue to own it through repeated cancellation.
- Fixed the pause window discovered during this change: only the admitted
  preparation may finish while pause is requested. New preparation and model
  sends still require active admission; all current source checks remain.
- Passed 35 focused regressions, strict4, actual HTTP cancellation and actual
  pause/continue/SDK cancellation. Same-baseline planner/actor callback delays
  changed from 1.234s/4.082s to 0.0024s/0.0150s; total preparation did not speed up.
- Worker/replay source and tests committed in `b158353`; supervisor acquisition
  and focused tests are in `41a1cc7`. Other synchronous nodes still took 10-16s during full-chain
  acceptance. Broader responsiveness remains open.
  [Commands, failures and hashes](bugfix-preparation-responsiveness.md).

### B-BUG-005: Committed replan trigger replay

- An exact read-only receipt restores the original reason after plan invalidation
  but before graph checkpoint persistence. Full execution/decision/prepared-step
  binding remains required. Uncommitted stale proposals still return to input
  synchronization; new work retains current admission and source checks.
- Preserved the old failing case, then passed 33 graph/ledger regressions and
  5 final targeted cases including forged bindings and exhausted counter limits.
  The unchanged B124 actual Owner probe passed in 142.046s, including original
  reason in next planner purpose, no extra request/count, and complete cleanup.
- Four production modules pass final strict mypy. Repair committed in `b158353`,
  paths released. [Exact commands and hashes](bugfix-replan-replay.md).

### C-BUG-004: Same-Run interaction receipt mismatch

- Reproduced seven schema-valid wrong question/approval identity, revision,
  answer disposition/values and decision receipts being marked accepted.
- Main now correlates each receipt to the original interaction request.
  Mismatches preserve unknown and require the exact original retry.
- Strict module compilation and 83 control/IPC/HITL regressions passed with
  no skips in 4.0311118s. Full main build remains blocked by C's in-progress
  generation API changes. No backend or generation feature code was changed.
- Three paths released to C, no stage/commit or running command. Details:
  [bugfix-control-receipts.md](bugfix-control-receipts.md).

### C78 Electron failure exit

- The cleanup finally no longer quits before the outer failure handler.
  Success uses app.exit(0), failure sets process.exitCode=1 and app.exit(1).
- Actual hidden Electron assertion failure returned code 1 after cleanup,
  without opening a native prompt; private profile cleanup completed.
- Files released to C. Exact evidence and hashes:
  [bugfix-c78-handoff.md](bugfix-c78-handoff.md).

### A2 approval binding compatibility

- Scope: A2 isolated worktree only: `runtime/approval_arguments.py` and
  `tests/runtime/test_native_catalog_upgrade.py`.
- Cause: the new approval checker inferred a review name from `ToolRef.tool_id`
  and rejected the historical `native.test_patch` exact binding whose durable
  request still used `apply_patch`.
- Fix: retain the explicit historical `apply_patch` alias only when the exact
  ToolRef is present in the Run allowlist and the request is the old generic
  patch shape. Named text tools remain exact. The observation upgrade test now
  reads the implementation digest from `ObservationBinding.document()` and
  accepts the intentionally retained v1 input schema.
- Evidence: A2 consumed commit `f71a24d`; 2 patch gateway cases passed in
  20.684s, and the A2-1 observation upgrade case passed in 8.902s. The
  isolated worktree was released to A2 and is no longer being edited here.

### A64 queued controls and interaction receipt classification

- Scope: `runtime/desktop_controls.py`, existing
  `tests/integration/test_desktop_controls.py`, and
  `tests/integration/test_desktop_control_lifecycle.py`.
- Fixes: interaction commands do not construct a `GraphIdentity` for queued
  guidance; lifecycle tests query the confirmed Run explicitly and use the
  formal `run_result` message class; internal receipt replay validates the
  underlying 200/409 ledger status against the corresponding public schema,
  while malformed persisted JSON becomes `CONTROL_RECEIPT_CORRUPT` and dynamic
  answer validation remains a caller `ContractError`.
- Validation: queued replay and refusal cases passed, the malformed public and
  internal receipt cases passed, the internal-key collision passed in 10.036s,
  dynamic answer validation remained healthy in the question-control case
  (64.326s), and both lifecycle cases passed in 33.644s. The delayed-close SDK
  case first timed out before its first HTTP entry in 115.427s; that historical
  observation is retained. The same code and original 90/40-second gates then
  passed serially in 42.104s with the claim, close barrier, terminal result and
  replayed receipt verified. No timeout or business semantic was relaxed.

## Superseded

### C78 native summary readability

- Candidate now pages complete fields into at most 12 lines, retains Back and
  Cancel, and exposes authorization only on the final page. Small work areas
  and changes of display/scale/geometry are refused.
- Main TypeScript and 33 broker/dialog/C80 tests passed in 1.7461124s. Actual
  Windows first-page content fits; complete grouped-page navigation is not yet
  verified. Computer Use was stopped by the user's physical Escape. Failed
  native runs remain recorded, and all command/test processes ended.
- The last actual diagnostic exited 0 after first-page cancellation, with zero
  credential reads/uploads. Full page/DPI acceptance was never demonstrated.
- The user removed native generation confirmation from the required production
  flow. Native presentation acceptance is superseded, not marked passed; all
  feature implementation and paths are released to C.
- See [bugfix-c78-handoff.md](bugfix-c78-handoff.md).

## Fixed By A2

### B88 observation pause window

- Scope: B88 retained `RunDriver` candidate after `verify_tool_group` returns
  and before observation accounting.
- Reproduction: a second pause at that exact window yields
  `RUN_RECOVERY_REQUIRED`, `GRAPH_OPERATION_UNVERIFIED`, and an unknown graph
  segment. The likely path is `record_observation` to
  `AgentLedger._basis`/scheduler admission.
- Guardrails: do not relax unknown settlement, swallow arbitrary
  `AdmissionDenied`, fabricate a result, or migrate the old graph. Narrow
  reproduction by A2 captured RUN_PAUSED in 38.027s at AgentLedger._basis.
  A2's focused regression passed in 48.843s, actual Driver case in 181.541s,
  and three forged/unknown/revocation cases in 113.301s. Both changed runtime
  modules passed strict mypy. A2 committed the fix as `34fce81`; this chat did
  not rerun or edit the verified implementation.
