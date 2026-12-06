# A7 Read-only Backup Verification

This increment inspects an existing self-contained local package. It does not
create/export backups, restore/publish directories, migrate stores, acquire
execution ownership, open public routes, freeze writers, or delete data.

The subsequent internal producer is documented separately in
[backup-export-status.md](backup-export-status.md); the verifier's authority and
format boundaries below remain unchanged.

`devflow.infrastructure.backups.verify_backup(path, timeout_seconds=30)` returns
an immutable `VerifiedBackup` containing the decoded manifest, manifest SHA256,
and checkpoint/write row counts. It raises a bounded `BackupVerificationError`.
The result is evidence of observed package consistency, never execution permission
or proof that a trusted producer captured an online boundary.

## Supported Format

Internal manifest version 1 has a closed object shape and immutable typed values.
The only root entries are `manifest.json`, `business.sqlite3`,
`checkpoints.sqlite3`, and `artifacts/`. Each artifact is exactly
`artifacts/<registered-id>.blob`. The manifest records the full business migration
history/checksums; pinned saver name/version/layout; each Run's status, version,
event watermark, thread, graph/state versions and all persisted graph-segment
position hashes/references; and all registered Run and application-catalog
artifacts, including raw/projection relationships and exact owner/hash/length.
Non-secret configuration is preserved inside the business database. Credential
references are not resolved. No vault, environment or startup secret is read.

Limits are 8 MiB manifest, 256 MiB per database, 64 MiB per Run artifact, 1 MiB
per catalog artifact, 1 GiB total payload, 1,024 Runs, 8,192 artifacts, 16,384
positions, and 100,000 rows in each checkpoint table. The inspection deadline is
bounded to 120 seconds, applies during file reads and through SQLite's progress
handler, and is not a promise to interrupt a blocked filesystem system call.

The reader opens SQLite with `mode=ro&immutable=1`, disables extension loading,
sets query-only/untrusted-schema mode, and never calls `initialize()`. WAL/SHM/
journal files and every unlisted entry are rejected. Integrity and FK checks,
current exact migration history, pinned saver 3.1.3 DDL, graph-position references,
checkpoint parent/write closure, event bounds, and exact registered artifact
inventory must all match. Unknown business versions and saver layouts fail.
The actual business DDL is compared with trusted bundled migrations rebuilt only
in an in-memory reference. Checkpoint parent chains must be acyclic. Event
versions cannot exceed the Run version or decrease with sequence; the final
event version need not equal the current Run version.
Checkpoint payloads are opaque; no arbitrary serialized state is deserialized.
Graph version strings are retained and compared, not declared executable.

Paths, parents and file handles are checked for ordinary identity, links,
Windows reparse points and hardlinks. File lengths and SHA256 values are checked
before SQLite inspection and again afterwards; directory and file identities are
rechecked. This detects ordinary concurrent replacement/change, not an adversarial
same-user process capable of changing and restoring a file between observations.
There is no writer lease or verified ACL claim in this increment. Future export/
restore must supply those boundaries and trusted backup provenance independently.

## Verification Record

Fixtures use actual `sqlite3.Connection.backup` on both live WAL databases,
the production tracked saver, real Run/catalog artifact registration, and real
raw/projection bytes. The fixture exporter is test-only. A running Run is retained
as running in the verified facts; verification never clears its claim or authorizes
resume. Expected failures include omitted raw with projection still present,
missing catalog data, wrong hash/size, mismatched database/checkpoint references,
orphan writes/parents, corrupted FK/database, foreign/newer/older/tampered migration
history, unlisted sidecars, manifest path traversal/duplicate keys/inexact counters,
hardlinks, a real Windows junction, replacement during inspection, and time bounds.

Initial attempts are retained here: the first 23-case run failed during fixture
setup because an unopened SQLite pager did not keep a source WAL alive. Reading
the keeper's schema fixed that test assumption. The first valid-package runs then
identified Windows `DirEntry.stat` lacking link-count facts and Python 3.12
`lstat/fstat` disagreeing about deprecated `ctime`; production checks now use
`Path.lstat`/handle identity and size/mtime/hash instead. All 23 original cases
subsequently passed. The expanded 27-case suite passed in 23.806 seconds with no
skips. Six existing migration tests passed in 7.333 seconds, covering WAL/read-only
snapshots, atomic rollback, A0 upgrade, history races and migration authorizers.
Normal-import nonincremental strict mypy passed for the four changed production
modules. No test result is an online backup or restore acceptance claim.

Root review reproduced missing business triggers being accepted despite intact
migration rows. Exact DDL comparison fixes this; the first reference reconstruction
attempt hit the migration authorizer's transaction restriction, then was corrected
to begin explicitly before enabling that authorizer. The next 28-case suite passed
in 21.454 s. Independent review also reproduced a checkpoint self-parent cycle and
an event version exceeding its Run version. Bounded iterative parent-chain checks
and ordered event-version checks now reject both, including two-node cycles and
version regression. Final expanded suite: 32 tests passed in 27.897 s, no skips.
Normal-import nonincremental strict passed the backup/database modules together
with the latest active-time/tool changes (six entries).

No complete recoverability, atomic online capture, ACL enforcement, secrets
inspection, old-executor retirement, workspace restoration, upgrade, or GC claim
is made. An untrusted author can create mutually consistent database/hash/manifest
bytes; that does not prove historical execution facts or a valid freeze boundary.
