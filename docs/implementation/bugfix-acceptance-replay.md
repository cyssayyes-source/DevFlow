# B-BUG-004: Acceptance Replay Verification

2026-12-09 (Asia/Shanghai). Bugfix chat owns this narrow follow-up in
`runtime/agent_sources.py`, `tests/runtime/test_lineage_replay_scope.py` and
this evidence. Broader B004 responsiveness remains open. Reporter-owned
intake files are read-only here.

## Reproduction

An actual Planner/Actor/Evaluator SQLite and offline installed OpenAI SDK
composition commits a semantic acceptance and prepares the original reporter
context. One source check then reloads the shared trigger five times, while
one acceptance check reloads it eight times. The original role snapshots load
4/2/1 and 1/7/4/1 times respectively. No live provider or real credential is used.

The first shared-checkout reproducer failed in 48.681s. Its first candidate run
failed two load-count assertions among four tests in 120.476s, because the
fixture's scheduler clock advances during evidence checks. The other three
tests passed. The original candidate still correctly reloaded at those newer
times: shared-trigger counts were 2/3 instead of 5/8. No production clock or
expiry behavior was changed to satisfy that assertion.

The corrected test explicitly separates same-time reuse from later-time
revalidation. On an isolated archive of `34017c3` with only the new test copied
in, the old code failed both original duplication assertions in 28.948s with
the same 5/8 shared-trigger counts. That failure is retained. This isolated
source is `.local/bugfix-acceptance-source`; it excludes all shared dirty
telemetry, desktop and A-owned model-dispatch edits.

## Repair

One `AgentSourceService.source_check` or `acceptance_check` now retains the
existing `ReplaySourceService.verification` scope across its constituent
checks. All original methods, checks, timestamps and SQL statements remain.
There is no new cache or off-thread work. Same-time replay decoding may be
reused only within the original synchronous transaction/thread/data/schema
revision and complete Run row. Later-time evidence checks retain their fresh
scope. Subsequent calls, writes, rollback and DDL still revalidate.

The new tests also reject a changed current evidence digest and an original
acceptance source revoked after a successful check in the same transaction.
Every successful or failed public call must leave its replay scope released.
This changes neither admission nor plan/acceptance invalidation policy.

## Verification

Four focused tests passed in 77.859s, and 18 original source/history/replay/
compaction-successor regressions passed in 439.869s, all without skips. Same-time
source and acceptance checks now load each shared source once. The same test
requires fresh shared-trigger reads at a later timestamp; subsequent calls
and source revocation also revalidate.

The original four-request logical Owner consumer subsequently passed in
170.692s after the separately reproduced
[validation-source compatibility repair](bugfix-validation-preparation.md).
It verifies four completed original attempts, exact streamed bytes and
continuations, 80 measured tokens, no remaining reservation, settled graph
segments, one formal succeeded/not_run result/event, released claim and
idempotent post-terminal reads. Final strict nonincremental mypy passed both
production modules. No total workflow speedup or overall responsiveness bound
is claimed from these runs.

The earlier unchanged five-request read consumer failed in 7.084s at its fixed
catalog-version assertion (actual 12, expected 8), before Owner start or model
HTTP. The assertion and consumer were not changed. This round does not claim
new native-read success acceptance; the previous isolated B119 evidence remains
separate. The four-request consumer's first failure was the concrete subclass
signature regression recorded in the companion repair, not a timing failure.

Commands use the original `.venv/Scripts/python.exe` with `PYTHONPATH=backend/src`.
The final isolated candidate consists of the `34017c3` archive plus the two
production modules and two tests listed in this record and the companion
validation-source repair. The 18-case regression invocation preceded the
validation specialization change; the final Owner consumer includes both fixes.

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -m unittest tests.runtime.test_lineage_replay_scope.LineageReplayScopeTests.test_acceptance_and_current_checks_reuse_replay_only_at_the_same_time -v
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -m unittest tests.runtime.test_lineage_replay_scope -v
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -m unittest tests.runtime.test_agent_sources tests.runtime.test_replay_sources.AgentHistoricalReplayTests tests.runtime.test_replay_sources.ReplayValidationScopeTests tests.runtime.test_successor_execution.SuccessorExecutionTests.test_original_adopted_successor_sends_and_registers_its_role_once tests.runtime.test_successor_execution.SuccessorExecutionTests.test_final_send_rechecks_current_sources_after_original_factory -v
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -m unittest tests.models.test_logical_owner_read_success -v
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -m unittest tests.models.test_logical_owner_success -v
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -m mypy --follow-imports=silent --no-incremental backend/src/devflow/runtime/agent_sources.py backend/src/devflow/runtime/validation_agent_sources.py
```

The first command is the preserved isolated old-code failure. Final production
SHA256 is `5b31c2c06a4a4d4fb153ef8af00fe78b5749cf9892f0e9257ce12fbddcaff9a6`;
test SHA256 is `2cf18af76fdbab290fcdf6547ff6dadced868655fe115c9c1c3ef3503412c57d`.
Both shared and isolated copies matched before and after final verification.
All commands and original test resources ended. Repair paths are released;
the reporter-owned intake was not edited.
