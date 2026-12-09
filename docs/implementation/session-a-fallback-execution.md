# A115 Original-Input Fallback Execution

2026-12-09. Continues A114 `e685c73` in the shared main checkout. No new
worktree, profile selection or installed runtime is part of this round.

## Interface

`FallbackModelDispatch(sources, scheduler=..., artifacts_factory=...,
credentials_factory=..., http_transport_factory=...)` explicitly selects the
registered ordinary input. It reuses the existing Provider, original raw
continuation, same-object request meter, credentials and cleanup ownership.
It requires `model-attempt.v1` and `langchain_attempt_v1`; the ordinary generic
dispatch refuses a registered fallback before allocating a Provider.

`ModelGateway(..., fallback_checkpoint_check=...)` accepts a callback with
`(identity, PreparedCompactionFallback) -> await GraphPosition`.
`ModelRetryService(..., fallback_checkpoint_check=...)` takes the complete
original outcome as a third argument. Both bind to
`GraphCoordinator.verify_fallback_step(identity, prepared, outcome=...)`.
That reader retains the original active driver and exact state12 leaf proof.

Preparation, original decision/input/basis, logical receipt and reserved
`fallback/request_once` segment are checked before reservation, during
original source loading, after byte reads/measurement, and at final send.
Retry checks the complete original outcome and unchanged fallback after its
live reader, then commits the ordinary wait/ready/superseded decision. No retry
rebuilds the original context, creates a role request or recounts a logical step.

The preparation command builder is shared with `LogicalModelSteps`. Historical
settlement verifies the original receipt without current-owner admission;
original fees and retirement remain possible after an epoch change. Sending
and fresh role adoption continue to require the current owner and sources.

## Verification

Seventeen distinct focused tests passed without skips. The tests use the existing SQL Run/source
fixture, actual state12 graph and tracked saver, real business SQLite and
artifact store, and offline ChatOpenAI summary/task requests. They do not
exercise production creation, Owner/RunDriver selection or installed desktop.

The first positive test completed send, role registration, replay and count
checks, then failed its final expected error-code assertion: the reused stored
receipt reader returns `COMPACTION_SUCCESSOR_CORRUPT`, rather than the asserted
fallback code. The test now requires the actual source `StorageError` category.
Initial run: 1 test, 63.999s, one assertion failure. It is not recorded as a pass.

Initial strict nonincremental mypy passed seven edited production modules.
Narrow independent static review requested a complete fallback comparison
after the retry reader; it is now present in the same decision transaction.
The subsequent static review found no further definite blocker in its scope.
It did not run tests or claim full runtime acceptance.

The seven-case batch passed five cases in 476.619s, without skips. It exposed
a missing immediate shared-health notification for a corrupt fallback receipt
before Provider allocation; the explicit Gateway entry now broadcasts that
source fault. The second failure was an incorrect test assertion: historical
request settlement does not authorize current Run retirement after its epoch
changes. The corrected case checks original fees/local cleanup while requiring
the old identity's Run retirement proof to remain refused.

Review of the actual role path found that RoleCandidateService does not call
Gateway.decision_source. Its original adoption/replay reader now also checks
the fallback preparation receipt; the positive test injects damaged original
receipt bytes and checks both fresh role preparation and existing-role replay.

The three-case follow-up passed the source-fault and final role checks in
250.408s. Its remaining failure was the epoch test expecting the later
`EXECUTION_EPOCH_CONFLICT` code after an unsuccessful drain had already cleared
the local drained flag. The actual first refusal is
`MODEL_RETIREMENT_UNVERIFIED`; the test now checks that exact gate. This was an
assertion correction, not a relaxation of Run retirement.

The final eleven-case batch passed in 198.304s, without skips: corrected epoch
settlement, ordinary logical receipt replay, ordinary attempt dispatch, old
protocol rejection, DeepSeek role-source invalidation/readback, original
compactor exchange, adopted successor, and four architecture checks. Together
with the other six successful new cases, this is seven new and ten existing
tests. Final strict nonincremental mypy passed all eight changed production
modules. The authority module is included in the configured strict targets.

Commands used `uv run --no-sync python -m unittest` with the seven methods in
`tests.runtime.test_fallback_execution` and selected methods from
`test_logical_preparation`, `test_attempt_dispatch`, `test_role_candidates`,
`test_compaction_execution`, `test_successor_execution`, plus
`tests.integration.test_architecture`. Final source/receipt/epoch assertions
were rerun after their respective changes. All command sessions and fixture
resources have ended; no paid request or real secret was used.

`tests.runtime.test_fallback_execution.FallbackExecutionFixture` is the stable
consumer fixture. `prepared_fallback()` stops at the real `request_once` with
the original ordinal2 preparation; `fallback_attempts()` reads its attempts.
It retains A114's actual continuation/preparation services and real sources.
The SQL Run/source seed and offline model content remain explicit fixtures.

## Remaining Boundaries

State12 successor execution, final nonretryable summary-failure classification,
automatic source selection, production Owner/profile/CLI integration and
installed compaction remain separate work. A6/B6 and the overall A goal remain
open. Old graph versions and historical Runs are unchanged. There is no paid
request, real credential, migration, public schema, dependency or distribution
change. User-deleted Langfuse is not restored or exercised.

Shared model cleanup, telemetry, desktop and design edits are not part of
this commit. Verification uses the shared checkout and therefore does not
claim a clean-build test of those unrelated edits.
