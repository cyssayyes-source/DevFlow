# A111: Durable Non-Useful Summary Fallback

Status: implemented and verified in
`codex/a111-compaction-fallback`, based on stable `0348b22`. This is an internal
decision and suppression increment. No existing graph, profile, Owner, CLI or
desktop automatically takes this route.

## Published Internal Boundary

`runtime.compaction_fallback.CompactionFallbackService(coordinator, runtime)`
requires the original coordinator and runtime. Its asynchronous
`register(expected: GraphPosition)` retains the original stopped compaction
reader until artifact reads, measurement, current-source checks and the final
SQLite transaction have finished. It accepts no caller text, reason or input.

Only an accepted original summary with a previously registered ready and
replacement evaluation is eligible. `no_benefit` and `capacity_exceeded` are
positive evaluation facts; useful candidates are rejected. The service reads
the original summary exchange and all four ordinary context artifacts,
reconstructs the replacement, and measures both requests with the same lazy
Provider. It verifies the original input still fits the frozen capacity and
rechecks the original source/configuration/control facts before committing.
No credential resolution or new model request is performed.

The return is `RegisteredCompactionFallback` with complete original
`StoppedCompactionResult`, `original_input_ref`, `evaluation_ref`, disposition,
`decision_ref`, suppression hash and canonical immutable binding bytes.
`original_input_ref` is the ordinary task input from A97, never the summary
input in `CompactionRequest.context_ref`. The ordinary role request ID remains
unchanged. `load_fallback_record(tx, identity, summary_request)` verifies the
historical SQL relationships and returns the original record or None; it
neither checks present admission nor authorizes sending.

Migration `0047_compaction_fallbacks.sql` adds an immutable retained row and
source/artifact guards. Fallback and successor registrations are mutually
exclusive in both insertion orders. The original ordinary step cannot already
exist when fallback is registered. This does not prohibit a later explicitly
authorized ordinary step. A fallback creates no successor, link or adoption,
does not refund the summary ordinal, and does not allocate a new task ordinal.
An exhausted last slot remains subject to the existing typed limit.

## Repeated Sources

The suppression key is Run-local and excludes role request, assembly,
selection, unit ID and absolute unit ordinal. It retains ordered complete
SourceVersion records, original formal status/message/version/hash/size,
whole-unit bytes hash, original reference, workspace/session/configuration,
selection policy, fixed instruction and output-schema hashes, and complete
coverage policy. Thus a new task request cannot repeatedly summarize the same
unchanged selected sources. Changed source validity or frozen configuration
does not silently reuse the old key. This does not mark any source removable.

`require_summary_not_suppressed` validates retained records before matching
the key, including index projections. Registration checks before building a
new summary context and again in its final transaction. The original logical
step transaction also checks before a new summary limit/preparation receipt;
already recorded preparation and same-step retry replay use the existing
prior-receipt path. Persisted malformed identities/requests become StorageError;
the explicit `COMPACTION_SAME_SOURCES_SUPPRESSED` remains a business refusal.

## Verification

The fixtures use actual SQLite, tracked saver, original source/ready/evaluation
services and one offline LangChain summary request. The additional later-role
source fixture is explicitly a role-ledger setup, not evidence of a new graph
route. It constructs actual current material and checks suppression before
the summary-context builder can be invoked.

Migration upgrade/reopen, original table/schema/rowid retention, two injected
failure rollbacks and invalid-source insertion: three tests passed in1.507s.
The first last-slot/replay/suppression test passed53.134s. A three-case run in
123.154s passed pause/source invalidation and transaction rollback, while the
capacity case failed because its fixture patched asyncSetUp although frozen
settings are created by setUp. After fixing that test setup, capacity,
retained caller/owner cancellation, damaged original input, damaged receipt
and useful-result refusal all passed: five tests in202.889s, no skips.

Narrow independent static review found a persistent scan decode escaping as
ValueError/KeyError. The repair initially also caught AdmissionDenied (a
ValueError subclass), causing two suppression tests to fail in111.697s. The
conversion now preserves only the explicit same-sources refusal. The two
affected cases and four existing compactor/logical-preparation compatibility
cases then passed152.867s, no skips. After adding actual SQL assertions for
both fallback/successor insertion orders, the two changed cases passed122.374s.

In total, nine distinct new runtime cases, four existing compatibility cases,
three migration cases and four architecture cases passed. The final migration
plus architecture invocation passed seven tests in4.234s. Final strict
nonincremental mypy passed all four production modules. Independent final
narrow static review found no remaining definite blocker; its scope and source
hashes are retained in `a111-review-result.md`. No command remains running.

Commands use the shared `.venv/Scripts/python.exe` from this isolated checkout
with `sys.path[:0]=['backend/src','.']`. New suites are
`tests.runtime.test_compaction_fallback` and
`tests.storage.test_compaction_fallback_migration`. Strict nonincremental mypy
covers compaction_fallback, compaction_fallback_records, compaction_requests
and logical_steps. Architecture checks use the existing integration suite.

## Remaining Work

B144's minimal future graph value remains
`CompactionFallback(result, original_input_ref, decision_ref)`. The graph must
select an explicit useful-successor or registered-fallback route; a missing
successor, false value or caught exception cannot select fallback. B still
owns the versioned route/transition/prepared/retry proofs. A must consume the
full decision and current sources again at ordinary preparation/send/retry.
State9/10/11 and their old checkpoints retain their existing behavior.

Accepted schema/factual candidate rejection needs separate intact-exchange
evidence that completes the inspector's postchecks even on candidate rejection.
Final nonretryable failure needs explicit original failed-attempt/retirement
classification. An `unavailable` outcome can mean unsettled or unverified
cleanup and is not sufficient. Retry_wait, stale sources, pause/cancel,
revocation, unknown ownership and storage faults remain ineligible.

Automatic source selection, the future graph route, production composition
and installed end-to-end compaction remain open. This does not close A6/B6,
does not replace historical Run inputs, and adds no paid calls, real credential
access, public capability, dependencies or distribution replacement.
