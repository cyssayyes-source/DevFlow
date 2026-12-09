# B151: DeepSeek Combined Tools Through Formal Success

Baseline: fbc064f. Isolated checkout:
`C:/Users/24586/.codex/worktrees/b151-deepseek-success/DevFlow`.
Consumer: `tests.models.test_deepseek_combined_success`.

This extends B150's actual compose_desktop_execution/AgentExecutionOwner,
original RunDriver, Windows workspace, PatchJournal and ProcessJournal. The
explicit DeepSeek thinking/streaming profile uses installed ChatDeepSeek and
the original attempt adapter. HTTP response payloads/framing are offline
fixtures; no live endpoint or real credential is read.

## Scope

The trusted Run has max_loops=5. Original planner and actor fixtures produce
one three-call read_file/apply_patch/execute_process group. The patch and
process each require a separate original approval. The remaining actor,
evaluator and reporter responses select the actual registered step candidate,
not arbitrary tool evidence. No production role/source/authorization logic is
patched or replaced.

The consumer checks:

- Five logical steps in order: planner, actor, actor, evaluator, reporter.
- One patch, original read and real Windows Job; original stdout, stopped tree,
  drained writers and environment disposal remain recorded.
- Third HTTP request reuses the original three-call assistant response,
  DeepSeek reasoning and exact provider IDs/results from registered history.
- Five completed/accepted/retired attempts, each attempt_no=1; 100 tokens,
  no reservation left, no extra request or tool execution.
- Unique formal succeeded result and run.finished event, original report hash,
  settled graph segments and released Workspace claim.
- Validation remains not_run. Semantic acceptance and process exit do not
  establish machine validation.
- Driver/result replay and terminal release do not change business bytes;
  all original HTTP transports and SSE streams close.

## Verification

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.models.test_deepseek_combined_success",verbosity=2)'
```

The 1800-second test observation bound matches the existing B logical
full-success consumer. It does not change the frozen profile's per-call
timeout, protocol capacity or runtime behavior. Initial setup/graph synchronous
warnings remain evidence of B-BUG-004, not a responsiveness fix.

First run: **1 passed in 676.966 seconds, no skips**. All acceptance assertions
above passed, including original tool-history equality and unchanged business
dump after result/wait replay and terminal release. No retry or production
timeout adjustment was needed. Synchronous warnings included setup25.391s,
logical preparation73.578s, completion transition64.938s and final lifecycle
work40.219s/39.844s. These observations are recorded separately in
session-b-responsiveness.md and do not establish acceptable control latency.

This is a trusted in-process composition consumer. Installed Electron/send
authorization, live model quality, machine acceptance, old-epoch recovery and
the full G3 task matrix remain outside its evidence. No public profile,
catalog, frozen schema, dependency or production source is changed. B6
fallback waits for A111's stable record and explicit route agreement; this
round does not implement a fallback compiler.
