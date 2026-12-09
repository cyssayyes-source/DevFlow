# Current A7 Review Task

Latest assignment: read a7-export-tasks.md. The capture review below is complete,
fixed and committed as e7e8864. /root/a7_audit now owns the read-only staging
boundary review described in that file; /root/continuation_sources owns the
business backup primitive there. Do not repeat completed capture/catalog work.

Staging review follow-up is now authorized in a7-export-tasks.md: implement only
new staging.py and test_backup_staging.py after the review; signatures are there.

Business primitive follow-up: a7-export-tasks.md now contains B's reproduced
source IOERR/deadline priority bug. /root/continuation_sources fixes it in its two
owned files and tests; no other files or commit.
It also contains B's second reproduced cleanup masking P1; preserve source-error
priority while every close is attempted. This follow-up is implementation, not
only review.

## Current Assignment (2026-12-06)

For /root/a7_audit: review the uncommitted runtime/capture.py and the new
capture_checkpoint_binding/capture_idle hooks in dispatch/models/tools and
lifecycle_gate execution-owner registration. Read-only; do not edit production
or tests. The capture coordinator now binds B's actual checkpoint_store_binding
from constructed drivers; zero-driver capture is refused. Source storage faults
must broadcast before storage/watch holds unwind; acquisition timeout with a
successful original resume remains healthy. Check the precise scope for
remaining bugs, especially owner inventory and retained cleanup. Twelve actual
root capture tests pass. Write findings to
docs/implementation/a7-capture-review-result.md (your only output). This is a
whole-store freeze callback, not an exporter, staging lease, or G4 delivery.

Earlier tasks below are historical and already complete.

For /root/a7_audit: private-directory review and its two fixes are committed in
38d4322. Do not repeat it. Read-only next-step audit: read backup-status.md,
infrastructure/backups verifier/manifest, private_directory.py, write barriers,
runtime lifecycle_gate.py/supervision.py and design07 section 5. Propose the
smallest concrete whole-capture coordinator interface and ownership checks using
the existing stable primitives. Focus on data-directory binding, exact all-Run
owner inventory, unfinished task refusal, two-DB and registered-artifact closure,
retained private staging handles and atomic publication. Do not implement.
Write findings to docs/implementation/a7-capture-interface-review.md (your only
owned output). Root is finishing the ingress gate commit in parallel.

For /root/continuation_sources: NEW TASK: read native-version-task.md and
implement only the three catalog modules and new upgrade test listed there.
The following gate review is already complete; do not repeat it.

For /root/lifecycle_gate_review: read-only review the next lifecycle boundary.
Inspect runtime health, supervision, failure, cancellation, finalization,
unstarted_cancellation, dispatch and desktop_runtime. Propose exact minimal hooks
for a shared same-loop gate that prevents new lifecycle operations and watcher
registrations, tracks actual shielded terminal tasks, and allows original watcher
resume before maintenance admission reopens. No code edits. Focus on nested
operations and cancellation where an outer waiter can finish before inner work.

The root owns implementation and shared progress. Preserve all other chat edits.

Current design under consideration: a HealthGate-owned local lifecycle gate.
Close ingress atomically with checking no active scoped operation (busy rejects
capture rather than cancelling real work). Register exact supervisor objects;
closed ingress rejects new registration. Track inner shielded settlement tasks
with a token acquired before create_task, held to actual completion. Original
watcher may write while acquiring per-watcher holds and on acknowledged release;
the hold validates no active operations again before freezing stores. Foreign
callers cannot use watcher privileges. A later capture coordinator combines these
facts; this narrow increment is only ingress ownership, not complete exporter.

Update: implementation now exists in runtime/lifecycle_gate.py and hooks in
health/supervision/dispatch/failure/cancellation/finalization/pause/
unstarted_cancellation/unstarted_recovery/desktop_runtime. Review those exact
changes. In particular spawn reserves before scheduling and releases on real
task completion; unstarted cancellation is shielded so its to_thread publication
and absence hold cannot escape on caller cancellation. Existing domain checks
remain authoritative. Current tests: 18 gate/root/watch-freeze pass; 22 extra
desktop/supervision/unstarted tests pass; 49 cancellation/pause/finalization/
unstarted-recovery pass; root strict 73 passes. No complete capture/export claim.
Write your findings into docs/implementation/lifecycle-gate-review-result.md if
inter-agent message payloads are empty; you own that review document only.
