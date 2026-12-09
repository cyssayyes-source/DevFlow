# A Retry Advice Consumer

Implement the A consumer of B commit 7807b71 in runtime/models.py and a new
tests/runtime/test_model_retry_advice.py (or tests/integration if actual SDK
fixtures fit better). These are your exclusive implementation/test paths. Do not
commit, modify B/C files, shared release files, or session-a-progress. Root is
finishing deadline failure in failure.py and tests/integration/test_run_deadline.py.

Read docs/implementation/session-b-retry-advice.md and the production codec first.
Existing runtime/models.py _verify_result reads registered original response
outside the UoW; _settle rechecks exact persisted request/ref and computes jitter.
Preserve this ordering and the existing failure/retirement/fee behavior.

Eligible failed HTTP rate/service result with a retry response_ref must decode
the 4 KiB canonical original-bound advice through B's decoder. Do not reinterpret
normal/partial model evidence as advice. Registration, same Run, hash, size and
the exact original request/result must remain checked, with no artifact I/O inside
the UoW. Invalid/foreign advice cannot control time or create a retry.

At the original settlement persist retry_at=max(settlement UTC+jitter,
verified received_at+delay_seconds), retaining existing jitter/limit behavior and
the original response evidence. Advice does not authorize retry, bypass source,
pause/cancel/health/retirement/step/Run budgets, reopen unknown, or create another
attempt. Rebuild must reuse the original persisted time rather than recompute.
Maintain existing conservative active-time accounting for the effective backoff;
do not expand this task into the separate global active timer implementation.

Use real registered artifacts/SQLite, and actual offline SDK fixtures when useful.
Cover hint longer/shorter than jitter, HTTP-date/cleanup elapsed, no hint, invalid
binding/hash/foreign ref, restart preserving the original retry_at, and stopped or
superseded results retaining evidence/fees without retry. Reuse existing exact
counter-version/context/dispatch mechanisms. No paid requests. Run appropriate
targeted Gateway/SDK regressions plus normal-import strict mypy; document initial
failures and final evidence in a new A retry-consumer status doc, then report paths
and results to root for independent review/commit.
