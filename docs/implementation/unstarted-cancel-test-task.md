# A Unstarted Cross-Process Cancellation Tests

Root owns runtime/unstarted_cancellation.py, unstarted_recovery.py minimal shared
basis option, termination.py optional coordinator. No new migration is needed.
Implement exclusive tests/integration/test_unstarted_cancellation.py using the
real subprocess/helper/facts from test_unstarted_recovery; avoid inheriting all
its TestCase methods unintentionally. No production edits or commits.

API: UnstartedRunCancellation(scheduler, store, projection_policy=trusted policy)
.settle_cancel(original_identity, expected_run_version=original current version).
It only consumes existing durable cancel_requested_at. No new epoch or fake
driver is made. Original root must be dead and all business execution history
absent; actual same-thread checkpoint hold spans publication and final commit.
It uses actual commit_terminal with coordinator=None, terminal_graph=False.

Positive: actual child capture/register/claim, pause and real guidance persisted,
existing cancellation via DesktopLifecycle._cancel_intents, then original child
kill/join, re-open/registered new owner, settle -> unique cancelled/formal
result/finished/not_run/claim release, original epoch/worker/pause/control/input
content preserved; pending guidance not_applied. No driver/provider/tool created,
no new checkpoint rows. Reopen and repeat returns exact receipt without probes,
artifact writes/events or new epoch.

Negative: live original root, absent cancellation intent, expired deadline should
not block an existing cancel, unknown/root mismatch, original graph reservation,
actual orphan checkpoint writes. Transaction fault after run_result insertion
must rollback terminal/message/dispositions/claim (published artifacts may be
retained), close health, then reconcile and same request retry. Concurrent version
change during artifact projection must fail final barrier and preserve original
intent, then retry current version. Second process competing commit returns one
receipt or conflicts with actual hold, never double result. Use exact real leases.

Run focused cases, existing owned cancellation/failure terminal regressions as
appropriate, strict production imports. Report initial failures/final evidence.
