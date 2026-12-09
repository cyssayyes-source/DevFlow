# Independent Backup Verifier Review

Read-only review of new infrastructure/backups/{manifest,verify}.py and
SqliteDatabase.inspect_migration_history plus test_backup_verification.py.
No production edits/commit. Focus actual defects, boundedness, source immutability,
checkpoint reference closure, raw/catalog closure and avoiding false readiness.
This is only a package-consistency verifier, not trusted capture/ACL/export.

Specific concern to verify: business migration metadata is checked but actual
sqlite_schema is not compared with expected bundled schema. A dropped retained
trigger/FK or replaced table can have unchanged schema_migrations, integrity_check
and foreign_key_check may still pass. Determine if the verifier should reject
this as unsupported schema rather than call such a package current. Give a real
small regression if reproduced; do not invent execution guarantees.
Also inspect inventory/hash/SQLite open race and timeout/bounds. Run only targeted
meaningful tests; report exact evidence and remaining limitations to root.
