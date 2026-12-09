# A114 Original-Input Fallback Preparation

2026-12-09. Continues A113 `6b433f3` in the shared main checkout. No new
worktree is created. This round implements state12 preparation only.

## Interface

`ActiveFallbackPreparation(coordinator, runtime).prepare_fallback_step(identity, fallback)`
returns the original `PreparedLogicalModel` or `ModelLoopLimit`. The coordinator
must be the runtime's original scheduler owner. Its retained active reader
verifies the exact `prepare_fallback_step` leaf before and after the worker.
The worker checks the corresponding reserved graph segment, full registered
decision, accepted summary and retirement, current control and sources,
original input/capacity, and original dispatch specification.

`FallbackContextVerifier` shares the existing evidence checks. Its default
route still refuses an already prepared ordinary step. Only the dedicated
preparation path permits revalidation of a previously prepared step; the
Gateway then checks its original receipt and immutable request fingerprint.
Evidence reads do not republish artifacts or rebuild the original context.

`ModelGateway.register_fallback_step` uses the sole existing model-step
transaction. The ordinary request ID/input/basis remain unchanged. The
logical receipt additionally binds the registered fallback decision and
complete binding hash. Step insertion, ordinal and receipt commit together.
If the summary consumed the last slot, a typed limit receipt is committed
without an ordinary step, attempt or new artifact. Prior preparation is
replayed only after the same active-position/current-source checks.

Ordinary runtime/Gateway preparation rejects a registered fallback before
its early prior/limit paths. Original lookup follows the summary registration,
checks its SQL/JSON identity, then validates both fallback forms and orphan
receipts. Ordinary sending explicitly refuses with
`COMPACTION_FALLBACK_DISPATCH_NOT_ENABLED`.

## Verification

The nine new tests cover original input and count replay, typed last-slot
limit, rejected candidate preparation, actual SQL rollback, control/source
changes after evidence reads, corrupt receipts/projections and cancelled
waiters retaining the original worker. No fallback request is sent.

- Initial positive test reached successful preparation/reentry, then failed
  because the assertion treated the accounting dictionary as a DTO
  (1 error, 88.342s). The assertion now uses the actual accounting projection.
- The nine-test batch passed eight tests in 513.884s. Its sole error was a
  fixture lacking the coordinator's optional loop-limit reader, after the
  typed limit had been committed and checkpointed. The test now consumes the
  actual `StoppedModelLoopReader`, as the existing successor fixture does.
- Four architecture checks passed in 2.207s, without skips.

Independent narrow static review identified two lookup weaknesses: filtering
by the fallback's projected original ID could hide a damaged/missing row,
and trusting the summary JSON ID could redirect the lookup. Both are fixed
before release. The final focused test includes damaged projection, orphan
receipt and changed summary-ID cases in real rollback-only transactions.
The reviewer found no remaining definite blocker in the final narrow diff;
this review did not claim additional dynamic coverage.

The empty local virtual environment was restored with
`uv sync --frozen --extra agent --extra dev`. Initial strict checking found
five missing optional index imports, so the same locked environment was
completed with `--extra index`. No dependency version or lockfile changed,
and telemetry/Langfuse was not installed. Initial missing executable/import
failures are environment failures, not passing checks.

The final eight-case command passed in 311.699s, without skips: the corrected
typed-limit case, all three lookup-corruption subcases, three ordinary
logical-preparation regressions, original state10 successor preparation and
both state12 continuation routes. Together with the earlier successful new
cases and architecture checks, 19 distinct tests passed in focused runs.
Strict nonincremental mypy passed all seven changed production modules. The
new module is included in the repository's configured strict target list.

Commands use `.venv/Scripts/python.exe -m unittest` with the methods in
`tests.runtime.test_fallback_preparation`, selected methods from
`tests.runtime.test_logical_preparation`,
`tests.runtime.test_successor_preparation_live`,
`tests.runtime.test_compaction_continuation`, and
`tests.integration.test_architecture`. Validation ran in the shared checkout;
pre-existing model cleanup and other writers' changes were preserved, not
committed as A114. All commands and test fixture resources have ended.

## Remaining Work

Fallback send/retry, role adoption, production Owner/profile/CLI selection
and installed compaction remain unimplemented. The existing state12 graph
may save this preparation and stop before request_once, but that does not
authorize a model request. Successor state12 execution and the separately
specified final failed-summary fallback classification also remain open.
A6/B6 and the overall A goal are not complete.

Tests use the existing SQL Run/source fixture, actual state12 graph and
tracked saver, real SQLite/artifacts, and one offline ChatOpenAI summary per
case. This is not normal desktop creation or latency acceptance. No paid
request, real secret, schema/migration, dependency version, distribution or
historical Run change is part of this round. Langfuse was deleted by the user
and is not restored or exercised. Concurrent model cleanup, telemetry,
desktop and design edits remain outside this commit.
