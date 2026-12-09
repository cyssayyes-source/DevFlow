# A7 Read-only Backup Verification

Implement the first internal, bounded verification increment from the completed
A7 audit. Own only infrastructure/backups/*, tests/storage/test_backup_verification.py,
docs/implementation/backup-status.md, and the smallest required read-only migration
inspection addition in infrastructure/sqlite/database.py. Do not commit. Root owns
release/configuration/status and will review. B/C paths must remain untouched.

No backup creation/export/restore publication, public route, automatic execution,
global freeze, or GC is authorized by this increment. The verifier accepts an
already self-contained local package and returns verified facts, not execution
permission. Fixture packages must use actual SQLite backup APIs and real registered
Run/catalog artifacts; they are not a production exporter.

Use an internal versioned closed manifest and bounded standard structured parsing.
Fix database names and artifact relative locations; reject extra/duplicate keys,
duplicate artifact IDs/paths, unknown manifest version, non-exact counters, path
traversal, links/reparse/hardlinks and changed identities/bytes. Include business
migration history/checksums, saver layout/version, source graph/state versions,
Run status/version/event watermark/thread and durable graph position references,
and every registered Run/catalog artifact with length/hash/classification/owner.
Do not deserialize arbitrary checkpoint payloads or import LangGraph into runtime.
Reuse B's existing compatibility knowledge through ordinary data checks, not
private saver internals. Rejected/unavailable/unknown layout must fail explicitly.

The business reader must really open mode=ro and avoid initialize/WAL changes or
database creation. Validate migration history, integrity/FK checks, exact manifest
vs copied database state, checkpoint reference closure and every registered raw,
projection and catalog blob. A raw missing with its projection present is failure.
Reject incomplete packages, sidecar/WAL dependencies and unsupported versions.
Verify source bytes/identity remain unchanged across inspection. Do not claim
that self-consistent manifest hashes prove an untrusted author captured a valid
online boundary; trusted backup provenance/freeze will be a later capability.

Tests: actual valid dual-store package including WAL source contents exported by
SQLite backup; source files unchanged on validation; missing raw/catalog; mismatched
DB pair/reference; wrong hash/size; foreign/newer/tampered history; corrupt FK;
unsafe paths/hardlinks; bounded schema errors. Keep test scope meaningful and run
focused tests plus normal-import strict typing. Document rejected first attempts
and residual trust/ACL/export restrictions. Report exact files/checks for root.
