# Internal Storage Write Barrier

The same-process business and artifact adapters now expose `write_barrier`.
Adapter instances for the same resolved canonical path share this gate.

```python
with database.write_barrier.hold(timeout=5) as business:
    with artifacts.write_barrier.hold(timeout=5) as blobs:
        business.require_held()
        blobs.require_held()
        # A future lifecycle coordinator must also hold the actual saver fence.
```

This is a synchronous storage primitive. Calls that wait for writers must run off
the application event loop. A successful hold first rejects new writers, then
joins original writers up to the bounded timeout. Timeout or an exception releases
only that hold. Concurrent/reentrant holds are rejected; a proof used after its
context exits is invalid. New writes raise `WriteBarrierError`, distinct from a
durable storage failure, and are never buffered or acknowledged as accepted.

Business UoWs open their connection only after entering the writer gate. Their
scope includes BEGIN, repository access, commit/rollback and connection closure.
Even a UoW constructed before the hold cannot enter afterwards. Initialization
and migrations use the same gate. Read-only snapshots explicitly use SQLite
mode=ro and query_only, so a missing database is not created by a read request.

Raw, projection and catalog publications use the same artifact writer boundary,
including temporary creation, fsync, atomic link, final verification and temporary
cleanup. The gate does not replace artifact registration in the business UoW;
after both gates are held, a later coordinator must fix references from the frozen
business snapshot. Unregistered original blobs can still be omitted from backup.

This primitive is not an online backup, retirement proof or execution admission
capability. It does not stop original executors, flush checkpoints, freeze GC,
suspend supervisors, establish ACLs or protect against another process or hostile
same-user writes. Later export must retain the exclusive data-directory lease,
validate actual no-link file identities, drain actual owners first, suspend all
background updates, and acquire the checkpoint store's own gate. Deliberate raw
sqlite3 access, hardlink aliases and external replacement are outside this local
adapter boundary. It must not be treated as a portable or persisted freeze proof.
No bootstrap, HTTP, public control, exporter or restore path is enabled here.

## Verification

Seven new real SQLite/filesystem tests passed in 1.279 seconds. The combined
new/SQLite/artifact/catalog suite ran 57 tests in 13.272 seconds: 56 passed; the
existing symlink test skipped because the host did not permit creating its link.
The three production modules passed normal-import nonincremental strict mypy.
The matrix covers preconstructed and duplicate-adapter UoWs, original writer
commit/rollback and delayed publication, concurrent/reentrant/expired holds,
timeout release, connection failure, all publication classes and missing-DB reads.

Root review additionally ensured a failed connection close does not release its
writer scope. An actual wrong-thread SQLite close keeps freeze unavailable until
the original thread closes the connection; all eight expanded tests then passed
in 1.367 seconds. B independently passed them in 1.238 seconds and found no
remaining concrete defect. B's separate real queued-BEGIN check passed in 0.234
seconds; the repository suite now retains that case as well. All nine final
barrier cases passed in 3.311 seconds. The existing backup
verification and active-time rollback suites passed all 56 tests in 51.979 seconds.
