# Checkpoint Preflight Before Desktop Startup

A50 consumes B61 `998764d` without changing its saver or public contracts.
The desktop bootstrap's former `mode=ro` connection could create WAL sidecars
before rejecting an unrelated database. A hot rollback journal also requires
refusal before SQLite opens a recoverable source connection.

`_checkpoint_preflight` now holds the actual checkpoint store lease and uses
`ReadOnlyPreflight` with explicit cleanup. Without a surviving nonempty WAL it
inspects the immutable main database. With WAL it delegates to B's source-checked
private copy and lets SQLite interpret the copy; it never silently ignores WAL.
The pinned layout includes application/user identity and exact table definitions.
Hot rollback journals remain unsupported and require explicit recovery.

The preflight still runs before business initialization or artifact directory
creation. Unsupported storage remains `MigrationError` for existing callers.
All source main/WAL/SHM/journal files and the store lock are checked for ordinary
private-file shape. A successful inspection must close before normal saver open.

If inspection cleanup fails, bootstrap retains the original inspection object,
checkpoint lease, and data-directory lease. Normal ExitStack unwinding does not
release the latter. The process must not admit another backend while the original
connection or cleanup is unverified; tests explicitly clean injected resources.
This does not authorize journal recovery, upgrade, or old Run execution.

## Evidence

- Six new real SQLite/bootstrap cases plus two existing preflight cases passed
  in 6.731 seconds, with no skips.
- Actual desktop entrypoint handshake, single-instance rejection, workspace and
  session persistence, and safe shutdown passed in 30.286 seconds.
- Bootstrap nonincremental strict mypy and whitespace checks passed.
- B independently reviewed the retained-resource boundary and reran the real
  close-failure and surviving-WAL cases: two tests, 1.659 seconds, no skips or
  remaining findings in that scope.

New cases cover closed foreign WAL without new sidecars, live and crash-surviving
foreign WAL with exact unchanged source bytes, a child-produced hot journal,
foreign application IDs, a valid schema existing only in WAL, and an injected
close failure retaining the real readable connection and both leases.
