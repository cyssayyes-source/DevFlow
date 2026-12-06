# Held Checkpoint Store Backup

Internal B capability for A's coordinated backup producer. This does not freeze
business/artifact stores, prove runtime retirement, or publish a complete backup.
GraphPort and frozen wire schemas are unchanged.

```python
async with saver.hold_frozen_store() as frozen:
    frozen.require_held()
    await frozen.backup_to(new_absolute_staging_path,
                           max_bytes=256 * 1024 * 1024, timeout_seconds=30.0)
    frozen.require_held()
```

`runtime/ports/checkpoint_backup.py` contains framework-free protocols:
`CheckpointBackupPort.hold_frozen_store()` and `FrozenCheckpointStore` with
read-only `store_path`, `store_instance_id`, synchronous `require_held()` and
asynchronous `backup_to(Path, *, max_bytes=268435456, timeout_seconds=30.0) -> None`.
The capability refers to the original
opened saver and its OS lease; it expires on context exit. Serialized fields
cannot authorize a later copy. Operations require the original event loop.

Entry refuses any active graph driver, registered queued/in-flight write, prior
write failure, existing absence inspection, closing store or another whole-store
hold. The store gate is installed before the first await. It rejects all new
driver acquisition, checkpoint/pending writes, thread deletion, absence holds
and close. Existing read inspection remains available through the saver lock.
The consumer first drains actual runtime owners independently; entry does not
silently cancel them or manufacture a drain proof.

Source inspection verifies the actual connection path, committed boundary,
installed langgraph-checkpoint-sqlite 3.1.3 and exact supported checkpoint/write
DDL. There is no payload deserialization. `backup_to` uses the original SQLite
connection's backup API under the saver lock, verifies the copied standalone
layout and quick_check, checks the exclusive new target's regular-file identity,
and fsyncs it. All threads, namespaces, historical checkpoints and pending-write
rows are copied as opaque bytes, including rows that a later package verifier
may reject. A owns referential/package validation and compatible graph versions.

Targets must be absolute, newly created with O_EXCL, have ordinary non-link
parent directories, and have no preexisting SQLite sidecars. Existing files and
the source cannot be overwritten. A additionally owns trusted staging/source
directory identity and ACLs, exclusive process ownership and external-race
protection. This local adapter gate does not restrict raw SQLite connections,
hostile same-user code or another writer that bypasses the application lease.

Each copy has a retained original task. Repeated cancellation of its caller
joins real SQLite work, target verification and close before propagating the
cancellation. Context exit similarly joins an already started detached copy
before reopening writers; new copy requests during exit are refused. Store
close refuses throughout. Normal exit rechecks the actual lease after joining
copies. No timeout pretends an unfinished copy has stopped.
A must await `backup_to` successfully: a cancelled/failed operation can leave a
staging file, whose mere existence is not success and which A must discard.

Final verification: 48 backup/absence/saver/GraphAdapter cases passed in 25.497s
without skips; all three changed production modules passed strict mypy. Independent
review identified the lease recheck on normal exit, now covered by a real closed
descriptor regression. This primitive is one dependency of two-phase backup; it
does not complete G4/A7.

## Bounded Copy Increment

`max_bytes` must be an integer in 1..268435456; `timeout_seconds` must be finite
and in (0, 60]. Invalid arguments raise ValueError before scheduling copy work.
The monotonic deadline starts before the retained task is queued, so saver-lock
and SQLite queue delays count. The original source's logical page_count times
page_size is checked before any target allocation or integrity scan; this
includes committed WAL content. Each actual 128-page backup progress callback
rechecks logical size, unchanged page count, original source file identity and
lease, and the deadline. Source and target SQL progress handlers also bound
integrity scans. The source quick_check(1) reads SQLite structure only, never
checkpoint payload serialization. SQLite's empty internal temp database is
allowed; attached databases or nonempty temporary objects are refused.

The plain port exports `CheckpointBackupError(code)` for target IO, copy failures
not independently confirmed on the source, capacity and timeout. Known source
read/identity/layout/integrity errors raise `StorageError`, even when the clock
also expires or target cleanup fails. A deadline-related SQL interruption is an
export timeout only when the installed progress handler actually interrupted it.
Existing target/sidecar refusal now uses CheckpointBackupError rather than raw
FileExistsError; the existing file is preserved. Invalid relative paths still
raise ValueError. Cleanup attempts all acquired resources and cannot downgrade
an already confirmed source fault into a target error.

The deadline is cooperative, not a hard wall-clock guarantee for blocked native
IO. Expiry aborts at the next safe check; the original copy and cleanup must
still finish before the freeze can reopen. A cancelled caller likewise waits
for the original retained work. A passes its remaining export budget, retains
private directory ownership, and decides publication only after successful
copy/manifest verification. No backup file alone grants restore or execution.

Bounded-copy validation: 51 actual saver/absence/backup and original root capture
cases passed in 39.303s without skips; strict mypy passed the three production
modules. This includes 15 new limit/error/cleanup tests. Initial source integrity
integration rejected SQLite's newly initialized empty temp database; the exact
main binding now permits only that empty internal database and rejects other
attached or temporary schema objects.

Independent read-only review found no blocking issue, reran all 15 new tests in
5.680s, and confirmed a real btree-page corruption is a source StorageError
before any target allocation while the original freeze remains held.
