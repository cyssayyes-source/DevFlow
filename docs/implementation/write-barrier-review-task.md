# A Storage Write Barrier Review

Read-only review task for tool_progress. Do not change files or commit.
Inspect new infrastructure/write_barrier.py, changes in sqlite/database.py and
artifacts/store.py, and tests/storage/test_write_barrier.py. Independently test
only concrete races/risks. Goal is an INTERNAL same-process canonical-path write
fence, not full backup/ACL/executor retirement. Existing DataDirectoryLease and
actual quiescence plus independent saver fence will be required by later export.

New UoWs lazily connect only after acquiring their original writer scope; hold
rejects new writes/migrations, waits boundedly for original transaction exit.
Snapshots use mode=ro and remain available. Raw/projection/catalog publication
all use original _publish_bytes boundary through fsync/validation/temp cleanup.
Duplicate adapters for canonical path share weak-registry gate. Timeout releases
only its hold; nested/reentrant holds reject; live proof expires on exit.

Focus on lost ownership, reuse/reentry, pending writer gates, error cleanup,
unexpected connection creation or content mutation while frozen, compatibility
with original failure/rollback guards. Explicit limitation: this API alone does
not defend against raw sqlite3, second processes, deliberate hardlink aliases,
external replacement or hostile same-user writes; later package producer must
verify actual no-link identities plus exclusive ownership. Do not require backup
export/restore/ACL/GC code in this increment. Send findings with repro/line refs.
