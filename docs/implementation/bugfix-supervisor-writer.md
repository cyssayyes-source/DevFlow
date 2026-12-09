# B-BUG-004: Supervisor Writer Contention

## Ownership / Status

2026-12-09: locally repaired and verified. The unchanged isolated five-step B119
consumer passed in 278.661s with no skips. The 46-case regression run, final
24-case targeted run and strict three-module check passed. All commands ended;
the exact paths below are released for integration. The user then requested a
source commit containing this repair and its focused tests/evidence only.
Other synchronous graph-node delays remain under B-BUG-004.

Bugfix chat owned the narrow SQLite transaction acquisition helper in
`infrastructure/sqlite/database.py`, a new private local-writer registry,
`runtime/supervision.py`, and focused storage/supervision tests. Preserve the
existing A-owned database cleanup changes and unrelated shared dirty files.
No model, source, graph, schema, authorization or external busy-bound policy changed.

The earlier full-history failure captured a real supervisor SQLite lock exception
followed by shared storage fault/model stop. The repair makes only supervisor
transaction acquisition cooperative. Once acquired, its original synchronous
transaction, time accounting, deadline/limit checks and fault behavior remain.
Ordinary synchronous writer busy semantics must remain unchanged. Actual local
writers may be awaited without blocking the loop; unknown/external contention
retains the database's existing busy bound. No transaction body may be replayed.

## Reproduction / Candidate

The unchanged five-step B119 consumer failed in 95.276s, then its diagnostic
failed in 126.863s. The original supervisor caught
`OperationalError('database is locked')`, broadcast
`RUN_SUPERVISION_STORAGE_UNAVAILABLE`, and stopped the original model gate.
The diagnostic retained three completed, retired offline requests, three single
transport closes, and an evaluator preparation without a fourth send. Original
failures remain in [replay evidence](bugfix-replay-validation.md).

The new real-writer supervisor regression failed against the original code in
8.385s: the event loop's synchronous BEGIN waited for the configured 5000ms,
then the original watcher had already faulted before the test's callback ran.
The first candidate passed that same regression in 8.843s.

The candidate retains one original connection and write-barrier registration
while acquiring BEGIN cooperatively. Only SQLite's numeric SQLITE_BUSY family
is eligible for acquisition retry. The original transaction body runs once on
the event-loop thread, with its original PRAGMAs restored before entry. An
unregistered writer, or a nested writer on the same thread, keeps the original
busy bound. No SQL statement, model request or accounting body is replayed.

The supervisor awaits only acquisition; accounting, deadline/limit checks and
fault propagation remain synchronous inside that acquired transaction. A hold
whose caller cancelled while acquisition waited is rechecked before it can
be acknowledged.

## Verification

- Six focused real SQLite tests passed in 1.195s. They cover a sibling adapter's
  local writer beyond its 60ms busy bound, external and same-thread contention,
  cancellation/connection close/freeze release, a pending freeze retaining the
  original queued writer, and a real SQLITE_BUSY from the transaction body
  rolling back without retry. The initial test run had three Windows cleanup
  errors from a fixture sqlite3 context that committed without closing; the
  fixture now explicitly closes its setup connection. Production was unchanged.
- The original deadline and long-held-writer cases passed in the expanded
  four-case run. Two new fixture errors were corrected: the public supervisor
  flush bound is 1s, and inspecting time while a writer holds SQLite must use a
  read-only snapshot rather than the fixture's synchronous writable facts API.
  The corrected active-limit and cancelled-hold cases passed in 7.508s.
- Existing supervisor, freeze, loop-supervision, new contention tests, the
  original write barrier and four original SQLite busy/rollback cases passed:
  46 tests, 159.792s, no skips.
- A final real counterexample exposed a candidate ownership-bookkeeping gap:
  after a local transaction committed but retained its connection, an external
  writer was still exempted from the busy bound. The original test failed in
  0.630s at its 0.5s guard. Successful commit/rollback now releases only the
  actual SQLite-lock registry; the original freeze writer remains registered
  until connection close. Failed rollback/foreign-thread close still retains
  ownership. Final storage/write-barrier/busy/rollback/supervisor-writer checks
  passed: 24 tests, 26.514s, no skips.
- Final strict nonincremental mypy passed all three changed production modules.
- The unchanged isolated B119 consumer passed: 1 test, 278.661s, no skips, with
  the original 1800s passive observation bound. Before/after tracked source diff
  SHA256 was identical:
  `5857db811cdd102f4a65dd9cc8ef2485eb269277b7abb08731feccf4aba4a685`.
  The private writer module is untracked, so its explicit SHA256 is recorded
  separately below; its hash and the two tracked production-module hashes also
  stayed unchanged. No isolated source was edited during the consumer.

The full consumer verified the same original Driver and supervisor, five
completed first attempts (planner/actor/actor/evaluator/reporter), five single
transport closes, original native-read bytes and continuation/tool history,
exactly one observation, 5 logical steps/5 attempts/100 measured tokens with no
remaining reservation, all graph segments settled, one formal succeeded/not_run
message/event and released claim. Repeated wait/start/result reads left both
business rows and saver checkpoints unchanged; terminal-owner release passed.

This closes the observed supervisor contention failure for the combined worker
and replay candidate. It does not close all B-BUG-004 latency concerns: the
actual run still reported other synchronous nodes taking 10.406s, 12.906s,
13.797s and 15.703s. This is a semantic/concurrency acceptance result, not a
controlled before/after performance benchmark or installed-desktop acceptance.

No reporter-owned intake edit. The existing A-owned snapshot
and rollback cleanup hunks in database.py remain preserved and are not part of
this repair's isolated acceptance candidate.

## Commands

Main workspace, with `PYTHONPATH=backend/src`:

```powershell
& .venv/Scripts/python.exe -m unittest tests.integration.test_run_supervision tests.integration.test_supervisor_freeze tests.runtime.test_loop_supervision tests.integration.test_supervisor_writer tests.storage.test_async_transactions tests.storage.test_write_barrier tests.storage.test_sqlite.SqliteTests.test_bounded_busy_fails_without_partial_write tests.storage.test_sqlite.SqliteTests.test_explicit_commit_and_error_rollback tests.storage.test_sqlite.SqliteTests.test_constraint_error_cannot_be_caught_and_committed tests.storage.test_sqlite.SqliteTests.test_rollback_failure_cannot_be_caught_and_committed -v
& .venv/Scripts/python.exe -m unittest tests.storage.test_async_transactions tests.storage.test_write_barrier tests.storage.test_sqlite.SqliteTests.test_bounded_busy_fails_without_partial_write tests.storage.test_sqlite.SqliteTests.test_explicit_commit_and_error_rollback tests.storage.test_sqlite.SqliteTests.test_constraint_error_cannot_be_caught_and_committed tests.storage.test_sqlite.SqliteTests.test_rollback_failure_cannot_be_caught_and_committed tests.integration.test_supervisor_writer -v
& .venv/Scripts/python.exe -m mypy --follow-imports=silent --no-incremental backend/src/devflow/infrastructure/sqlite/database.py backend/src/devflow/infrastructure/sqlite/writers.py backend/src/devflow/runtime/supervision.py
```

Isolated `C:/Users/24586/.codex/worktrees/bugfix-b004/DevFlow`, detached baseline
`9749245a85c5ce981ae3cd7e6ea42aa75a36c761`, with its own `backend/src` on PYTHONPATH:

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -m unittest tests.models.test_logical_owner_read_success -v
```

This combines only the previous retained preparation/replay repairs with this
supervisor repair. It excludes shared A cleanup, telemetry and B005 hunks. It
uses five real installed-SDK requests against the offline HTTP fixture, the
original Windows read handler, Owner, Driver, SQLite and finalizer. It does not
read APIKEY.txt, use user secrets or contact a paid provider.

## Source Hashes

Main workspace SHA256, 2026-12-09:

| Path | SHA256 |
| --- | --- |
| infrastructure/sqlite/database.py | c0044839a47459020d4ed7f2fccfb78b1c166a18cefe105c6215fc485f04325f |
| infrastructure/sqlite/writers.py | 8606685a28d7fc51316a2c649a2e8d469b87f2f0b3ae2409125d7c28ad6ebd53 |
| runtime/supervision.py | fa0ed2eabbdc4aa869c92b4d8570fe90ac3dc7fcc544b078256bcddfa8210d58 |
| tests/storage/test_async_transactions.py | 282c47b6da4302db137cc926f503c3f6f7cae954f43353bbaae7ebd6081bb024 |
| tests/integration/test_supervisor_writer.py | b5451c64eba8bc2fb61b99bdca77e40e04e48b844d999c27a9e4422c997ac6da |
| tests/integration/test_supervisor_freeze.py | 529b47132aa55fa0df65746fbf340c74ab13dc1df67194caae850e3e1554529a |

The isolated database.py hash is
`4c2f45e9b6ec243590e6084830fea3dae543b823a014836239fc341b859ff93e`:
it intentionally omits A's shared cleanup hunks. Writer/supervisor hashes match.
