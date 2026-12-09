# A109: Adopted Successor Execution

Status: implemented and verified in isolated branch `codex/a109-successor-execution`
at base `9a41a05` (the equivalent state11 adoption-reader change is on main as
`c02a3f2`). This round adds active execution for an adopted compaction
successor; it does not select the graph for production Runs.

## Execution Boundary

`ActiveSuccessorAdoption` retains the original `GraphCoordinator` and active
reader while checking the state11 adoption gate. It checks the complete saved
link, original adoption receipt, preparation receipt, source dependencies and
current Run/control admission before and after the retained graph proof.
The gateway, retry service and dispatch path require the original state11
checkpoint proof. An ordinary graph position, historical receipt or state10
checkpoint cannot authorize this send.

`SuccessorModelDispatch` loads and verifies the original registered bundle,
manifest, assembly, history, evaluation, exposure and source snapshot. It
measures the exact original request and uses the selected original Provider,
HTTP transport, meter and credential factories. Successful output returns to
the original root decision dispatch, preserving the original ordinary role
request. Retry uses the same adopted successor, step, ordinal and logical
preparation; it does not create a new preparation or count another logical
step. The original retry proof and current sources are checked before send and
again during retry resolution.

Settlement now has an explicit original-owner path that survives cancellation
of a passive caller. Storage/artifact failures from initial settlement or late
cleanup are broadcast through the shared health fault path and retain the
original claim/reservation instead of being hidden after the caller exits.
Idempotency conflicts remain business conflicts.

## Verification

Four `SuccessorExecutionTests` exercise real SQLite business state, the tracked
checkpoint saver, the actual state11 graph and offline ChatOpenAI transport:

- Original adopted successor sends once, registers its original role result,
  and replay adds no send or writes.
- Source invalidation after provider construction prevents the final send.
- Passive waiter cancellation and stop during provider close retain the
  original task, claim and reservation until close joins; settlement occurs
  once afterward.
- Retry reuses the original preparation and adoption without increasing the
  logical-step count or rebuilding the request.

All four passed individually: the positive case took 79.039s; source-change
and close-ownership cases passed in the subsequent three-case run; the final
retry case passed in 62.407s. The
settlement fault regressions reproduced two missing-table failures before the
fix (3.879s): one after passive caller cancellation and one during late cleanup
after the original owner returned. After the fix, the complete `test_models`,
`test_model_retry` and `test_architecture` suites passed: 53 cases in 196.776s,
no skips. Strict nonincremental mypy passed for all 11 changed production
modules; `git diff --check` passed.

Test fixture corrections and failed runs are retained in the session record:
the first successor fixture omitted planner response metadata; a retry
assertion expected `rejected` instead of the persisted `failed` status; and its
first retry clock advance was based on test start rather than the recorded
`retry_at`. These were test setup/assertion corrections; the implementation
was not weakened to satisfy them. The incomplete planner fixture failed twice
in 57.668s/57.583s; the three-case run took 639.375s and failed only its retry
status assertion. The first corrected retry run failed in 78.775s at its
incorrect clock assumption. The final clock uses recorded `retry_at + 1s`.

Commands ran from the isolated worktree using the shared virtualenv. For
unittest, local imports were fixed with `sys.path[:0]=["backend/src", "."]`
before constructing the suite with `unittest.defaultTestLoader.loadTestsFromNames`.
The actual test names are in `tests.runtime.test_successor_execution`; the
compatibility invocation loaded `tests.runtime.test_models`,
`tests.runtime.test_model_retry` and `tests.integration.test_architecture`.
The strict command used `python -m mypy --no-incremental --follow-imports=normal
--strict` and the 11 changed runtime modules (agent_sources, dispatch,
logical_steps, model_dispatch, model_retry, models, compaction_execution,
compaction_successor_authority, compaction_successor_dispatch,
compaction_successor_steps and compaction_versions). No unrelated SDK matrix
was repeated.

## Scope And Next Work

This is an actual graph/SQLite/offline-model consumer, not production
`AgentExecutionOwner`, retained `RunDriver`, normal CLI/bootstrap, desktop
startup or installed distribution acceptance. The fixture creates Run state
through its established SQL fixture and does not test a native generation
grant. No real credentials, paid requests, dependency changes, public API or
profile switch were made. State10 remains unsendable and historical Runs are
not rewritten. Overall A6/B6 acceptance remains open.

Next integration must explicitly select state11 and provide the production
Owner, retained pump, shutdown and profile/bootstrap wiring. It must also test
the actual user-facing lifecycle and source/control changes through that
owner; this round does not imply those gates are complete.
