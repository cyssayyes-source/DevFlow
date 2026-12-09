# B-BUG-004: Lineage Replay Verification

2026-12-09: fixed and verified; all commands ended. Bugfix chat changed only
the narrow replay verification scopes in
`runtime/agent_sources.py` and new `tests/runtime/test_lineage_replay_scope.py`.
No other production or reporter-owned path is part of this follow-up.

The former replay scope ended at each guard. One original agent lineage check
can visit several guards with the same input ancestors. The repair first
established a real composition counterexample, then reused the existing transaction/thread/time/
revision-bound verification scope across only that single lineage call. No
authorization result, decoded plan or source version is cached across calls.

The original code reproduced the duplication in a real Planner/Actor composition
with SQLite, installed OpenAI SDK offline HTTP, durable role adoption and plan
commit. Both ordinary and historical lineage checks loaded the same trigger
twice in one traversal; the new regression failed in 17.497s. The complete
load counts were 1/2/1 for the two role snapshots and shared trigger.

The production change wraps only `ledger_source_check` and `replay_source_check`
in the already-verified replay scope. The original lineage traversal, every
ancestor check, current-versus-historical semantics and caller-supplied clock
remain. The scope checks full Run-row identity, transaction, thread, time and
data/schema revision. Writes, rollback, DDL or a different clock still invalidate
reuse. No model/tool/control or transaction admission policy is changed.

Two focused tests passed in 42.775s. Each shared source now loads once within one
call, and both successive calls in the same transaction still load their facts
again. Revoking the original planner's ancestor after a successful traversal
immediately refuses both ordinary and historical checks; failure leaves no scope
behind. Broader agent-source/historical-replay/scope regressions passed: 16 cases
in 331.702s, no skips. Final strict nonincremental mypy passed the changed
production module. No wall-clock speedup or universal responsiveness bound
is claimed from these load-count assertions.

Earlier accepted repairs are committed in `b158353` and the supervisor portion
in `41a1cc7`. Broader B004 synchronous latency remains open.

## Commands

Working directory is the repository root, `PYTHONPATH=backend/src`. All SDK HTTP
is the existing offline fixture; no real credentials, external model requests or
paid calls are used.

```powershell
& .venv/Scripts/python.exe -m unittest tests.runtime.test_lineage_replay_scope.LineageReplayScopeTests.test_complete_lineage_loads_shared_source_once_and_does_not_reuse_between_calls -v
& .venv/Scripts/python.exe -m unittest tests.runtime.test_lineage_replay_scope -v
& .venv/Scripts/python.exe -m unittest tests.runtime.test_agent_sources tests.runtime.test_replay_sources.AgentHistoricalReplayTests tests.runtime.test_replay_sources.ReplayValidationScopeTests -v
& .venv/Scripts/python.exe -m mypy --follow-imports=silent --no-incremental backend/src/devflow/runtime/agent_sources.py
```

The first command is the preserved old-code failure. The next two commands passed
18 distinct tests in total: focused 2/42.775s and original regressions 16/331.702s,
all without skips. Strict type checking passed for the final production module.
The original regressions cover four-role plan/evidence/acceptance/completion,
dependent-step acceptance, current input and control refresh, exact scope binding,
original-source/evidence revocation, replan history, historical input heads,
corrupt writes/rollback, schema mutation and time/transaction scope changes.

Source/test hashes remained unchanged from before the final regression run.
All repair paths are released for integration. The user's requested commit uses
a dedicated index containing only the two repair paths, this evidence and the
bugfix chat's status/commit updates. Other staged/working changes are preserved.

Final source/test SHA256:

| Path | SHA256 |
| --- | --- |
| backend/src/devflow/runtime/agent_sources.py | 76f70ea516107c221090f148b918259c829007b0b7e5484c87f19c9421824c27 |
| tests/runtime/test_lineage_replay_scope.py | 49c1437013eb400b261f148a2340dbcd1466c490f9c103d2859e8308a3bf3d08 |
