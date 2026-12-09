# B-BUG-004: Repeated Replay Validation

## Ownership / Status

Commit update: this verified replay repair was committed in `b158353` at the
user's request. The lineage-scope follow-up is tracked separately in
[lineage evidence](bugfix-lineage-replay.md).

2026-12-09: bugfix chat completed the narrow source/test follow-up in
`runtime/replay_sources.py`, `runtime/sources_v2.py` (read verification only),
and `tests/runtime/test_replay_sources.py`. The logical preparation worker
repair is preserved. No graph, model, control, source invalidation, provider or
catalog policy changes were made. Other chats' dirty files remain theirs.
These three paths have no running writer or test command. The combined
worker/replay repair subsequently passed the unchanged isolated B119
five-step consumer in 278.661s after the separate supervisor BEGIN acquisition
repair. See [supervisor evidence](bugfix-supervisor-writer.md) for exact commands,
hashes and verification. The original lock failures below remain historical
evidence. Other synchronous-node delays under B-BUG-004 remain open.

The existing replay traversal already reuses documents during recursive checks,
but it ends before the caller checks the same source's current version and
representation. The repair extends that bounded reuse across one synchronous
`_current` or `_guard` validation. No result authorizes a later transaction or
survives a mutation/time change.

## Cause And Repair

`GenericContextSourceService._current` called timed `replay.fact`, then its
parent called `_fact`, which repeated the same replay decoding and binding
validation without a time. The former traversal had already ended. An original
completed SDK/native-tool group reproduced two loads for one current-source
check; the one-load assertion failed on old code in 12.320s.

The synchronous verification scope retains the same Unit of Work, thread,
validation time and SQLite connection `total_changes`/`schema_version`. The complete Run row is
part of each document key. A nested untimed fact may reuse an already timed
validation, while a different time or transaction starts a new traversal.
Writes, including rolled-back writes, and schema changes invalidate reuse; writes during an active
document load refuse with `CONTEXT_REPLAY_VALIDATION_CHANGED`. Scope cleanup
uses the ContextVar token in `finally` and the original 128-depth/1024-document
bounds remain.

Every source still checks its current head, status, expiry, exact facts and
guard. Original adoption, retirement, mapping, protocol, hash and ancestor
validation are unchanged. Complete response/result aliases share their original
verified group, but physical artifact reads are not cached. Model/control
admission and publication transactions remain outside this scope.

## Verification

Narrow verification is complete. The original B119/B121 failures and measurements
remain in [the responsiveness diagnosis](session-b-responsiveness.md).

- Original OpenAI one-current-source regression passed after the repair in
  11.960s.
- Historical replay/ancestor revocation passed in the first four-test run
  (66.677s total). Three new boundary tests initially errored: the guard fixture
  was not sorted, and two corruption injections correctly hit the immutable
  database trigger. Only fixtures were corrected; the production trigger remains.
- The corrected three boundary tests passed in 51.826s, covering complete-group
  reuse with per-source invalidation, damaged binding, rollback, mutation during
  loading, original ancestor revocation, changed time/transaction and persistent
  corruption after a previous read scope.
- Strict nonincremental mypy passed both production modules.
- Full replay/new-envelope/generic-source regression: 44 passed, no skips,
  494.571s. This preceded the final schema-version hardening below.
- Final review found that SQLite `total_changes` excludes DDL. The new
  schema-only mutation test failed in 12.755s (one load instead of two). The
  verification revision now includes `PRAGMA schema_version`, without changing
  any schema or write policy. Final focused verification: 8 passed, no skips,
  120.571s. This reran all four scope-boundary tests, both provider deduplication
  tests, historical ancestor revocation and source expiry/accounting behavior.
- Final strict nonincremental mypy passed both production modules.
- Serial before/after measurements passed in the existing isolated B004
  worktree, retaining the original worker repair and unchanged B121 probe.
- The unchanged B119 five-step logical read/success consumer failed in 95.276s
  on the final isolated source: `refused/MODEL_LOCAL_STOPPING` at the next
  `prepare_role` boundary. No observation bound or semantic assertion was changed.
  A diagnostic rerun (126.863s) failed with `refused/BACKEND_NOT_READY` and
  captured `OperationalError('database is locked')` in the original supervisor,
  `RUN_SUPERVISION_STORAGE_UNAVAILABLE` health, then original global/model stop.
  It completed three actual model requests, all retired and closed once; the
  fourth evaluator step was prepared without a fourth send. The original cleanup
  passed. The diagnostic observes stop stacks and durable state before cleanup;
  it changes no production behavior or consumer assertions. Source fingerprints
  stayed identical. [Raw diagnostic](../../.local/bugfix-b004-read-diagnostic/report.json)
  and [entry](../../.local/bugfix-b004-read-diagnostic.py).

The off-loop preparation now overlaps real supervisor writes. Long validation
transactions and the unchanged 5000ms SQLite busy timeout therefore need a
separate concurrency repair before accepting this combined worker candidate.
The trace proves the supervisor lock exception and stop, without tracing the
individual writer acquisition/held interval. Do not increase the timeout, swallow
arbitrary storage errors, suppress supervision or weaken source validation to
obtain a pass. The replay deduplication result is locally verified; the original
five-step success consumer was **not passed at this stage**. No source fix was
claimed here for that newly observed concurrency failure. The later independent
[supervisor repair](bugfix-supervisor-writer.md) closes this specific blocker and
passes the unchanged isolated consumer in 278.661s; it does not erase either
earlier failure or close all remaining synchronous-node latency.

## Serial Measurement

Both runs used isolated baseline `9749245a85c5ce981ae3cd7e6ea42aa75a36c761`,
the same six worker-repair source/test paths and the unchanged probe
`352bf82ed0df8a48d8e0c80c81d5d99609bebc8bd827c578e7e8602803b39db2`.
Only this repair's two production hunks were added between runs. The newer
shared compaction-version integration in `sources_v2.py` was not copied into
the isolated baseline. B005 and shared telemetry changes were also excluded.
Each probe's before/after source fingerprints were identical within that run.

| Role | Before / After Preparation | Before / After Posted Callback Delay |
| --- | --- | --- |
| Planner | 1.676315s / 2.543475s | 0.009270s / 0.014859s |
| Actor | 5.977484s / 4.567300s | 0.024126s / 0.003564s |

The original probe passed before in 55.217s and after in 48.330s. Both retained
two physical fixture requests, one response, exactly one close per transport,
actual cancelled/not_run terminal, original retirement and claim release.
The actor sample improved while the planner sample was slower. This establishes
neither a general latency bound nor a uniform wall-time speedup. The regression
tests independently establish removal of duplicate loading in one `_current`
and complete-group guard. The probe does not profile the retained worker CPU.

Raw reports: [before](../../.local/bugfix-b004-replay-before/report.json),
[after](../../.local/bugfix-b004-replay-after/report.json). Their tracked source
diff fingerprints are respectively
`7cf0d1de9174df98f84dc8272c832859153e58270bdd8d584009af1d9c5f7157` and
`fa8f1e4a229863e73e61d220cabd5593ad0a0e189a8e31c150195a993f52194d`.

## Commands And Final Files

Shared root:

```powershell
$env:PYTHONPATH='backend/src'
& .venv/Scripts/python.exe -m unittest tests.runtime.test_replay_sources tests.runtime.test_attempt_replay tests.runtime.test_sources_v2 -v
& .venv/Scripts/python.exe -m unittest tests.runtime.test_replay_sources.ReplayValidationScopeTests tests.runtime.test_replay_sources.OpenAIReplayTests.test_one_current_source_check_loads_its_original_replay_once tests.runtime.test_replay_sources.DeepSeekReplayTests.test_one_current_source_check_loads_its_original_replay_once tests.runtime.test_replay_sources.AgentHistoricalReplayTests tests.runtime.test_sources_v2.GenericSourceTests.test_source_invalidation_and_expiry_do_not_poison_accounting_uow -v
& .venv/Scripts/python.exe -m mypy --follow-imports=silent --no-incremental backend/src/devflow/runtime/replay_sources.py backend/src/devflow/runtime/sources_v2.py
```

Isolated worktree, run serially with a new output directory for each probe:

```powershell
$env:PYTHONPATH='C:/Users/24586/.codex/worktrees/bugfix-b004/DevFlow/backend/src'
& 'D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe' -m tests.agent.prepare_responsiveness_probe --output D:/Desktop/python_learn/DevFlow/.local/bugfix-b004-replay-after
& 'D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe' -m unittest tests.models.test_logical_owner_read_success -v
```

The first command below the Shared Root heading ran before schema hardening;
the second verifies the final hardening and affected paths. All commands have
ended. No file was staged or committed by this chat. Scoped diff checks pass.

| Shared File | SHA-256 |
| --- | --- |
| `runtime/replay_sources.py` | `8c84d4d509a77d718f122f41501e6a7ba88a0b5b6b55560b55526d854084e4aa` |
| `runtime/sources_v2.py` | `72e7fa9825ccd9e6729d7e5ce3a8e91c45a6ba5780e77b33feefc7999707c9f2` |
| `tests/runtime/test_replay_sources.py` | `a85ef7bd40538e38d25236f515f520a27f9a22206ed07b595ba4239432bfe547` |
