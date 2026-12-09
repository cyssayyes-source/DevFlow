# A7 Capture Coordinator Interface Review

Read-only review of the current shared tree on 2026-12-06. This document proposes
the next internal increment; no capture, publication, restore, migration or G4
acceptance is claimed. The existing lifecycle work is still being committed by
its owner. Private-directory fixes in `38d4322` are outside this review.

## Decision

The existing primitives can support a conservative online capture at a verified
boundary. The smallest implementation is one composition-owned coordinator, one
retained capture task, and a fixed set of original Run owner bundles. It must
refuse incomplete ownership, busy lifecycle work, unconfirmed receipts, unknown
execution or unsupported historical state. It must not create fresh gateways or
stop existing owners merely to make a backup appear quiescent.

Three missing production pieces remain: complete owner/store binding, bounded
business-image and manifest production, and retained private staging/publication.
The read-only verifier is the final package consistency check, not a substitute
for any of these pieces.

## Proposed Internal Shape

```python
@dataclass(frozen=True)
class RunCaptureOwners:
    identity: GraphIdentity
    coordinator: GraphCoordinator
    models: ModelGateway
    tools: ReadOnlyToolGateway
    supervisor: RunSupervisor | None

BackupCaptureCoordinator(
    *, database: SqliteDatabase,
    artifacts: LocalArtifactStore,
    checkpoints: CheckpointBackupPort,
    health: HealthGate,
    lease: DataDirectoryLease,
    owners: tuple[RunCaptureOwners, ...],
    backup_root: Path,
)

async def capture(*, timeout_seconds: float) -> CapturedBackup: ...
```

Names above are proposed, not existing APIs. The composition constructs the
tuple from its retained owner objects while ingress is open; no renderer or
model supplies it. Reuse the existing composition inventory if one is added;
do not create a second persistent owner registry. Refresh a changed inventory
only before starting a new capture. The coordinator generates its own bounded
backup ID, maintenance reason and absent staging/final names. It has one active
task; a second request either awaits that same operation or explicitly refuses.

The capture task needs private retained ownership, rather than
`health.lifecycle.spawn()` or an enclosing `lifecycle.operation()`: both retain
an operation token, so `hold_ingress()` would correctly reject its own capture
as busy. A cancelled caller must still join the original copying/cleanup task,
including repeated cancellation, before ownership or maintenance is released.

## Reusable APIs

| Existing API | Exact contribution |
| --- | --- |
| `HealthGate.hold/release`, `snapshot` | Own maintenance reason; retain concurrent fault/exit reasons. Hold/release do not change the health revision. |
| `LifecycleGate.hold_ingress` (`lifecycle_gate.py:136`) | Atomic busy refusal, external command exclusion and immutable original watcher tuple. It does not suspend watcher writes. |
| `RunSupervisor.hold_updates` (`supervision.py:112`) | Original watcher acknowledges joint graph/model/tool quiescence, performs its final timer checkpoint, then stops periodic writes. |
| Original `wait_quiescent` and `quiescence_check` methods | Passive original-task completion plus exact persisted ownership/retirement checks. Fresh owners cannot certify historical work. |
| `DataDirectoryLease.require_held` (`sqlite/instance.py:72`) | Retained backend lock identity; does not prove arbitrary execution stopped. |
| `WriteBarrier.hold` and `WriteFreeze.require_held` (`write_barrier.py:68`) | Reject new synchronous writers and wait for existing ones. Business initialization/transactions and artifact publication participate. |
| `SqliteDatabase.snapshot` (`sqlite/database.py:188`) | Actual read-only business transaction, including while business writes are fenced. |
| `CheckpointBackupPort.hold_frozen_store` | Exact original saver/lease, same loop, no driver/writes/absence inspection/failure; retained standalone SQLite backup. |
| `LocalArtifactStore.read_internal/read_catalog` (`artifacts/store.py:197,249`) | Registered owner/hash/size verification for both raw/projection Run data and application catalog data. |
| `BackupManifest`, `encode_manifest`, `verify_backup` | Closed bounded package encoding and independent read-only consistency verification. |
| `create_private_directory`, `verify_private_directory` (`private_directory.py:282,296`) | New protected DACL and exact observed identity. Neither function retains a directory lease after return. |

## Binding And Coverage

At construction and again under all fences, require the exact live data lease,
original health object, original database and original saver. Bind resolved
business/checkpoint/artifact locations to the trusted data-directory layout and
reject aliases, links/reparse components, duplicate file identity, or a target
inside any source store. Saver `store_path` comes from actual SQLite `main` and
its held store lease; preserve and compare `store_instance_id` throughout.
Business `path` and artifact `write_barrier.path` alone are names, not retained
file identities. The business copier must check actual SQLite `main` against
the expected ordinary source identity. Artifact reads already recheck the
original root identity, but a narrow public root-binding accessor is preferable
to coordinator access to `_root`/`_root_identity`.

For every bundle, verify that all owners use this database, health and lease,
the same scheduler/worker, and the exact Run/thread/epoch/graph/state identity.
An installed supervisor must reference that same activity/failure/coordinator/
model/tool group. Compare the exact supervisor objects against
`LifecycleHold.watchers`; checking only equal Run IDs is insufficient.

Reconcile the bundle set with a read-only business snapshot: configured
nonterminal Runs, workspace claims, current epochs/workers and active-time
registrations/intervals must have the required original owners/watchers. A
missing watcher is not an idle Run. Also include composition-retained owners
whose Run already became terminal but whose cleanup can still be running.
Historical terminal rows need not acquire invented owners. Already stopped
local terminal owners require their original retirement evidence; normal
`wait_quiescent` intentionally rejects stopped owners. First scope may refuse
such mixed states until this separate terminal-coverage rule is implemented.

Unconfigured queued Runs can be included only after checking their zero
execution/clock history and lack of local pending work; absence from the tuple
alone is not proof. Existing human waits are valid stable boundaries after
original receipt confirmation and joint quiescence. Old-epoch/recovering Runs
without the original ownership evidence must be an explicit refusal in this
first online path, not omitted from the manifest. Current bootstrap exposes
observation only and has no production Run-owner inventory; do not assume an
empty tuple makes a database containing historical active Runs capturable.

## Acquire And Release Order

1. Validate bounds and trusted paths and retain one capture task. Reject
   unhealthy state. The first implementation refuses busy ingress before
   introducing maintenance, so existing root operations do not hit a new
   maintenance admission failure halfway through their bounded work.
2. Acquire `health.lifecycle.hold_ingress()`. It may refuse because a terminal
   task or queued callback remains active. Snapshot/check the exact watchers and
   all owner coverage. Outstanding graph receipt confirmation must already have
   completed; calling its external gated API now is correctly refused.
3. Record a unique `backup:<id>` maintenance reason, preserving user pause and
   every other reason. Original execution must already be at a verified idle
   boundary. A future bounded wait policy must preserve in-flight work; the
   initial busy-refuse path does not add that policy.
4. Sequentially enter every original watcher `hold_updates(reason, timeout=...)`
   in deterministic identity order. Partial acquisition failure must unwind the
   already acknowledged watchers. Then recheck ingress, every watcher proof,
   health revision/status/reasons, lease and original joint owner quiescence.
5. Freeze business writes, artifact publication, then the original checkpoint
   store in one fixed order. Recheck every live proof and full coverage using
   read-only snapshots. The synchronous barriers must not block this event loop
   waiting for work that itself needs the loop. After actual quiescence their
   entry should be immediate; otherwise use a bounded retained acquisition
   worker or refuse. Do not abandon a `to_thread(__enter__)` on cancellation.
6. While all fences remain held, copy the committed business image using SQLite
   backup and `frozen_checkpoints.backup_to(stage/checkpoints.sqlite3)`. Copy all
   authoritative registered artifacts, generate the manifest from the copied
   images, run `verify_backup`, recheck source/hold/target identity and health,
   then publish by a no-replace same-volume atomic directory rename. Publication
   is the last operation while the consistency boundary is still held.
7. In all outcomes, join all real copy/write workers, close target connections,
   then release checkpoint, artifact and business fences. Only afterwards exit
   watcher holds and await each original resume acknowledgement, keeping ingress
   and maintenance closed. Release every acquired watcher even if one fails.
8. Release ingress last, then remove only this capture's maintenance reason.
   Preserve any concurrent health fault, shutdown or pause. If watcher resume
   cannot be verified, do not silently reopen healthy dispatch: retain a fault
   or explicit maintenance condition through the existing failure policy.

Watcher resume accounts elapsed time and can schedule a due budget/deadline
settlement. Its acknowledgement is not proof that this new settlement finished.
Do not call the old ingress proof after resume and interpret its now-changed
watcher/task membership as a corrupt already-published package. Releasing the
gate must still leave those real settlement tasks tracked and external dispatch
subject to the current health/stop state. If the package was published before a
resume error, report the published result and cleanup failure separately; never
silently generate a second package on a retry.

## Producer Details And Blocking Gaps

The business backup adapter is not yet implemented. Reuse a genuine read-only
`SqliteDatabase.snapshot()` connection and SQLite backup into an exclusively
created ordinary target, then close, validate standalone state and fsync it.
WAL file copying is not sufficient. A worker owns creation, connection, copied
file descriptor and close on the same worker thread; the coordinator retains
the actual task through cancellation. Current checkpoint backup already provides
the corresponding ownership and target verification behavior.

Extract Run/migration/artifact inventory from the copied business DB, not from
live projections or a directory glob. Use exactly the registered
`artifacts UNION ALL catalog_artifacts` set, including necessary restricted raw
bytes and projections; omit unpublished blobs. Derive all segment-position
hashes and root/child checkpoint references from the same copied records.
The verifier's `_business`/`_position` show the exact existing interpretation;
factor a narrow shared bounded extractor if needed rather than duplicating
its rules or importing a test exporter. Keep checkpoint values opaque. Copy
non-secret configuration already in the DB and never resolve credential refs.

`create_private_directory` returns after closing the leaf and ancestor handles;
repeated `verify_private_directory` is observation, not continuous ownership.
Add a narrow held private-directory capability covering trusted parent, stage
and artifact child through writes, verification and publication. Preserve
Windows protected ACL inheritance for children; reject existing destination,
links and identity changes. The final rename must be relative to the retained
trusted parent/identity, no-replace and same volume. Ordinary `os.replace` can
overwrite and does not supply that contract. Handle-share flags and rename
access must be designed together so the retained guard does not accidentally
prevent its own legitimate publication. Declare the supported Windows crash
durability behavior explicitly instead of equating atomic visibility with
directory metadata persistence.

There is currently no GC implementation to pin. Verify that fact at composition
time; any future deletion/GC path must acquire the same artifact/business fence
or an explicit retained-reference capability before it is enabled. Likewise,
validation pre/post-capture workers must remain inside the original tool task
and cleanup ownership; no extra untracked sampler may be assumed stopped from
an idle process result. A source SQLite/OS failure invokes existing health-stop
policy. A capacity/destination/permission refusal does not by itself mean the
live source store is faulty.

## Required Focused Evidence

- Real two-Run watchers and owners; omitted owner/watcher, wrong DB/lease/saver,
  old epoch, unresolved receipts and unrelated pending cleanup all refuse.
- Healthy running boundary, paused Run and actual nested human wait capture;
  original user control/identity/claim remains unchanged after release.
- In-flight model/process/validation work settles before freeze; a bounded busy
  failure neither stops nor discards it. No writer can run after the final fence.
- Both databases have live WAL data; captured rows, events, checkpoint references,
  raw/catalog bytes and manifest exactly match. No vault secret is requested.
- Cancellation during each acquisition/copy/verification/release stage retains
  workers and handles; source writes reopen only after real cleanup completes.
- Stage/parent swap, junction/hardlink, existing final name, malformed inventory,
  missing raw, disk-full and publication failure never yield a listed backup.
- Fault during freeze releases storage before fault settlement; a deadline due
  during freeze is handled by original watcher resume before admission reopens.
- Reopen the published package with `verify_backup`; an interrupted stage is
  absent from the completed listing. This does not establish restore or resume.

No tests were rerun for this proposal. Evidence here is code inspection of the
current implementations and their recorded component tests, not execution of a
capture coordinator that does not yet exist.
