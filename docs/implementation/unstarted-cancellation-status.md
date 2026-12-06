# A Unstarted Owner Cancellation

Internal continuation of `ec17d0d`, 2026-12-06. This completes an existing durable
cancellation intent for a dead original owner whose claimed Run has never
dispatched. It does not accept a user command, allocate another execution epoch,
construct a driver, relabel unknown history or enable public control.

`UnstartedRunCancellation(scheduler, store, projection_policy=...)` uses the
registered current owner and the original Run owner binding. Its
`settle_cancel(original_identity, expected_run_version=...)` requires the
existing `cancel_requested_at`, original root exit, same original stores and
leases, and the complete zero-history checks from `UnstartedRunRecovery`.
Pause and an elapsed deadline do not defeat the existing cancellation intent;
their original values remain historical facts.

B's actual same-thread absence hold remains active during artifact publication
and both business barriers. The final barrier repeats original owner identity,
exact Run version/epoch, claim, cancellation intent, controls and full business
history. Only checkpoint writes are fenced by the hold; business races still fail
the normal version/barrier checks. Root exit is not tree/writer evidence for any
previous execution, so even an empty checkpoint store cannot excuse a committed
graph reservation or another execution row.

The existing `commit_terminal` accepts no coordinator only when terminal graph
retirement is not requested. This path provides its independently verified
absence basis, then atomically commits original input dispositions, one formal
result, `cancelled`/events and claim release. It creates no model/tool/graph
retirement rows. Existing coordinator-based successful/failed/cancelled paths
retain their original checks. A storage/artifact failure closes health and
broadcasts actual owner stops; a published artifact is not a terminal receipt.

Seven actual Windows subprocess tests passed in 18.677 s without skips on the
first run. They cover original epoch/pause/input preservation, missing intent,
still-live owner, deadline cancellation priority, graph reservation, orphan
checkpoint writes, actual Message insertion followed by transaction failure,
health reconciliation and retry, and a business version race during projection
publication while the checkpoint hold remains active. Receipt replay performs
no probe/publication/epoch change. The helper uses actual `capture_current`,
registration/claim, kill/join and reopened leases, not manufactured dead facts.

The complete 20 zero-history takeover tests plus two architecture checks passed
in 64.649 s after sharing the cancellation-specific basis branch. Root strict
nonincremental mypy passed all 64 configured entries. Wider owned cancellation
and failure regressions passed all 25 tests in 111.943 s without skips. B's
independent read-only review found no concrete blocking issue: the actual hold
covers both artifact awaits and the final commit, each barrier rechecks the
original store/owner/history/intent, and no synthetic driver retirement is used.
Cancelling an artifact await may leave an unregistered object; it cannot commit
a terminal result or release the claim. A retry acquires a fresh absence hold
and repeats the full basis checks.

Paused/cancelled Runs with any execution history, unknown effects, actual old
checkpoint epoch migration, budget timing, active desktop shutdown and A7 remain
separate work. There is no public control or production scheduling activation.
