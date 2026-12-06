# Held Checkpoint Store Backup

Internal B capability for A's coordinated backup producer. This does not freeze
business/artifact stores, prove runtime retirement, or publish a complete backup.
GraphPort and frozen wire schemas are unchanged.

```python
async with saver.hold_frozen_store() as frozen:
    frozen.require_held()
    await frozen.backup_to(new_absolute_staging_path)
    frozen.require_held()
```

`runtime/ports/checkpoint_backup.py` contains framework-free protocols:
`CheckpointBackupPort.hold_frozen_store()` and `FrozenCheckpointStore` with
read-only `store_path`, `store_instance_id`, synchronous `require_held()` and
asynchronous `backup_to(Path) -> None`. The capability refers to the original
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
