# A Owner Recovery Increment

Root is implementing backend/migrations/0028_backend_owners.sql,
runtime/owners.py, runtime/unstarted_recovery.py and the narrow scheduler owner
binding. Migration 0028 is reserved. Retry consumer work remains exclusively with
continuation_sources in runtime/models.py and tests/runtime/test_model_retry_advice.py.

Use trusted BackendProcessProbe.capture_current for immutable registration before
scheduling. Bind the actual data directory lease and business/checkpoint store
paths. Run claim acquisition must atomically bind this original registration to
run/epoch/worker. Legacy unregistered schedulers remain ineligible for recovery;
no backfill may infer an original PID.

The recovery method must hold B's actual hold_absent_thread while performing the
business CAS. It must reject all graph/model/tool/wait/input-application/agent
execution history, old owner alive/unknown, wrong stores, any pause/cancel/stop,
and deadline expiry. Preserve Run/thread/claim/input/budget and increment epoch
exactly once with an immutable receipt. This is internal only, no public control
or bootstrap scheduling capability. Existing checkpoints must never be relabelled.

Tests must use actual data-directory/checkpoint leases, business SQLite and a
real subprocess that registers and schedules then is killed. Negative cases
include alive registered owner, missing original registration, any stored graph
or orphan writes, business history, stale version/epoch, control intent, rollback,
receipt replay, and old callbacks. C root facts do not prove tool/process-tree
retirement, so all execution history stays blocked.
