# Active Budget Failure

Own only runtime/failure.py, tests/integration/test_active_budget_failure.py and
docs/implementation/active-budget-failure-status.md. Do not commit. Root owns
runtime/activity.py/active_time.py and the upcoming supervision.py. Base f5e078f
has unified real-owner active time and settled idle boundaries.

Add RunFailureService.request_active_failure(identity) -> original receipt.
No caller duration, error code or proof is accepted. Require the exact attached
RunActivityService bound to this same scheduler/coordinator/models/tools. In the
short intent transaction checkpoint that original timer, establish total_ns >=
fixed limit_ns and an actual persisted interval, record immutable original
measurement facts (identity, interval_id, owner token or bound persisted facts,
mode, version, total/high-water/limit, trusted observed_at). Idle enrollment cannot
be used to claim exhaustion. Before due must refuse without stopping owners or
committing a tick. Original committed receipt replay must not read a new clock or
replace its observation. Keep existing failure scope collision rules and cancel
priority. A storage fault still broadcasts actual stop. Missing/replaced timer
owner must not fabricate elapsed time or safe failure facts.

Extend _intent only for RUN_ACTIVE_TIME_EXCEEDED. Verify original measured
interval and current durable state/history (total/high-water can grow during
cleanup; closed status can change). It must not need live monotonic readings to
replay the cause; no arbitrary user-supplied snapshot. Original measurement must
remain exact and refer to the fixed Run limit. Reuse actual failure stop/drain,
terminal-only graph proof, artifacts, two business barriers and atomic terminal
commit. Do not duplicate termination or modify original unknown graph segments.
Close the active interval only after actual cleanup, so overrun tail is billed.

Tests should reuse actual AgentRuntimeFixture/active-time boundaries (module
imports to avoid inherited accidental discovery), two SQLite stores and actual
RunGraph. Cover before/exact due, original cause replay without clock, paused
idle not exhausted, source owner lost, intent rollback with original stop,
terminal rollback/retry and cancel priority. Include delayed SDK close showing
no early terminal/claim release and cumulative tail; no paid network requests.
No watchdog or public API changes in your files. Root implements periodic wakeup
and receives this fixed method. Run focused tests and normal-import strict mypy,
record initial failures honestly, then send actual result and diff summary.
