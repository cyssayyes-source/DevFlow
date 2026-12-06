# A7 Internal Backup Export

This increment exports one self-contained package from the original runtime's
verified frozen boundary. It consumes RuntimeCapture e7e8864, actual graph/store
binding 1aba49c and bounded checkpoint copy be1179c. It does not restore a Run,
grant execution ownership, migrate a database, enable desktop/public operations,
or establish complete G4 acceptance.

## Entry Points

Trusted composition constructs `BackupExporter(capture, parent)` on the original
event loop. `parent` is an existing trusted application-owned local directory,
never a renderer/model path. `await exporter.export(timeout_seconds=60,
acquisition_timeout=5)` returns immutable `ExportedBackup(path, backup_id,
manifest_sha256, checkpoint_rows, write_rows)`. Total deadline is in `(0, 120]`
seconds; acquisition timeout is in `(0, 60]`. An in-progress export refuses a
second start. Cancelling an export caller or `wait()` only stops that caller's
wait; `await exporter.wait()` rejoins the retained original operation. Calling
`export()` again after completion explicitly requests a new independent export.

`devflow.infrastructure.backups.verify_backup(path)` independently verifies a
package. It does not load checkpoint payloads or authorize restored execution.
The live capture proof is not serialized as such an authority.

`FrozenRuntime.backup_business_to(path, timeout_seconds=...)` joins the original
bounded synchronous copy worker. `backup_checkpoints_to` passes the remaining
deadline to the original B frozen store on its own event loop. Both recheck the
live capability before and after copying. The business primitive checks the
original write freeze, actual readonly connection, file identity, migration/DDL,
logical WAL page size and integrity before copying; it performs no source
migration, journal change or WAL checkpoint.

## Capture And Publication

The exporter creates a fresh `pending_<uuid>` with a protected current-user/SYSTEM
DACL and an `artifacts` child. Original ancestors, parent and stage native handles
remain held. It enters the original RuntimeCapture ingress/watcher/three-store
freeze, copies both databases to standalone images, and copies every registered
Run/catalog artifact by its exact owner, classification, length and SHA256.
Unregistered blobs are excluded. Registered raw evidence and its display
projections are both retained. Credential references remain references; vaults,
startup secrets and workspace contents are not traversed.

The closed version-1 manifest is written last, using the unchanged bounded format
in [backup-status.md](backup-status.md). It includes the full migration history,
pinned saver layout, Run versions/event watermarks/graph positions and registered
artifact inventory. All writes are flushed/fsynced and closed. Full package
verification and live source/destination checks precede publication.

Publication is one native no-replace rename from the original stage HANDLE to
the original parent HANDLE. Windows refuses this rename with any open descendant;
the validated artifacts guard is therefore closed immediately before rename,
while original stage/parent/ancestor guards remain held. After success the final
`backup_<uuid>` path is recorded before any fallible check, then the artifacts
guard is reopened and its original identity/ACL rechecked. Existing destinations
are never replaced. No fallback path rename or recursive cleanup is used.

Known publication followed by postcheck/handle-release/runtime-resume failure
raises `BackupPublishedError`, whose `result` retains the exact published path
and verified manifest hash. It must not be treated as absence of a backup or as
permission to retry a rename. Pre-publication failures retain a pending directory;
even a valid manifest in a pending directory is not a publication receipt.

Release joins all copy workers, releases the three storage gates, and waits for
the original watchers to account active time/process deadlines before reopening
external ingress. Backups preserve captured Run states, not post-release states;
an original Run can legitimately reach its budget/deadline during the freeze and
be terminated by the original watcher on release.

## Failure Boundaries

Definite source storage/identity/artifact failures trigger the shared health
stop before releasing the frozen boundary. Target IO, package limits, deadlines,
destination collisions and copied-package verification failures do not by
themselves change source health. Business copy preserves confirmed source faults
when a deadline or later target cleanup error also occurs. Only a SQLite
interrupt attributed to the recorded progress cancellation becomes a timeout.
All original cleanup callbacks are attempted. Watcher resume faults remain
visible without erasing the original copy error.
Copied artifact metadata is compared with the live trusted registry before
using an artifact reader. A damaged copied hash/owner/reference is an export
failure; it does not masquerade as a failed source read and stop healthy owners.

The ACL and retained handles implement the documented controlled-local boundary.
They do not prevent every hostile same-user change-and-restore race in path-based
SQLite/file operations. File fsync plus native rename is not evidence of parent
directory durability after power loss. Deadlines bound SQLite progress and IO
boundaries; they do not interrupt a blocked OS call. Process-kill recovery of a
published package and production restore/upgrade are still separate work.

## Verification

Initial normal publication failed with native error 5 because the artifacts
child HANDLE remained open. The release/reopen sequence above fixed that actual
Windows failure; C reran both execution factories successfully (2, 26.650 s).
B independently reproduced two business-copy P1s: deadline masking known source
IO, and target close masking an already confirmed source fault. Both were fixed
with permanent regressions; B's original-window review passed 6 cases in 1.500 s.

Initial full A selection: 24 business copy + 26 native staging + 5 materialization +
8 exporter + 14 existing capture tests, all 77 passed in 59.838 s without skips.
The earlier 42-case run included the existing 32-case verifier suite and passed
in 44.031 s; a direct fixture-class import caused that extra suite to be collected
and has been changed to a module import. Root nonincremental strict mypy passed
79 source entries, including the new exporter. Native tests ran on Windows;
remote CI and Linux publication are not claimed.

Independent final review reproduced a third P1: the materializer's copied-stage
SQL exception handler also caught live artifact registry failures, leaving source
health healthy. The exact live Run/catalog readers now classify SQLite/OS errors
as StorageError before the stage handler can see them. A real SQLite authorizer
refusing the source artifact SELECT verifies shared health stop and no published
backup; both owner kinds also have actual source SQL failure regressions. The two
new tests passed in 2.464 s, then all affected materializer/exporter tests passed
(15, 28.914 s, no skips). Final two-module strict mypy also passed. These new cases
bring the selected coverage to 79 distinct cases; the 77-case run above remains
the historical pre-fix result, not a claim of a second full-suite execution.
B independently reran the two source regressions and the destination-error
positive case (3, 5.586 s), confirming the source-health/target-failure distinction
without further findings in that window.

Final review also reproduced copied-registry hash damage being mistaken for a
source fault; the live-record comparison above fixes that reverse classification.
Another actual teardown regression initially failed (1, 2.130 s): cancelling the
export owner itself left capture copying after stage guards had closed. The
exporter now joins the original capture before releasing the stage even under
repeated owner cancellation. Its regression passed (1, 2.260 s). B independently
passed owner cancellation and post-publication resume failure (2, 4.848 s), plus
a source-error-during-cancel probe (1, 2.125 s) that retained the original error,
guards and health-stop semantics.
Final affected-suite run: 11 exporter and 7 materialization cases passed in
33.493 s without skips; both production modules passed strict mypy again. This
brings the distinct selected coverage to 82 cases, retaining the earlier suite
results and failure records above.

Integration covers exact whole-package closure, missing registered raw evidence,
target failure/retry, cancelled passive callers retaining all freezes, total
deadline expiry after actual copies, verifier refusal, no-replace collision,
and known successful publication surviving an original watcher resume failure.
C additionally exercised postprocess-busy/unknown refusal and complete registered
process/validation evidence through both execution factories. Its independently
owned evidence is recorded in its consumer handoff.
