# Desktop Lifecycle Consumer Review

## Round 10 Owner Watch Implementation (Complete, Awaiting Root Commit)

Owner: `/root/owner_watch`. The production entry is
`python -m devflow --desktop --data-dir <trusted-absolute-dir> --owner-fd 3`.
The option is fixed to CRT fd 3; no other descriptor, path or OS handle is accepted.
Without this option, existing desktop-v1 remains component/test mode.

Implemented independent desktop-v2 handshake uses `protocol_version: 2` with
`owner_watch: {"transport":"inherited_pipe","descriptor":3}` in StartupRequest.
Listening returns the same object plus `"verified":true`; its capabilities include
`desktop.owner_watch`. The backend constructs this evidence only after verifying
the original inherited Windows pipe and making it noninheritable. HMAC domain is
`devflow-desktop-listening-v2\0`. Explicit v2 selection rejects v1; no downgrade.
The single frame plus EOF stdin/stdout framing remains unchanged. Lifecycle and
projection HTTP routes and bodies retain their frozen desktop-v1 definitions;
v2 only extends the private startup handshake and lifetime ownership contract.

The fourth pipe has no payload: EOF, bytes or a read failure fences admission and
initiates local stop plus best-effort durable cancellation. An asyncio-owned,
nonblocking reader avoids stranded reader threads on ordinary safe shutdown.
Already-started Runs retain conservative recovery/claim facts. Parent hard-kill
may prevent EOF handling; next startup reconciliation remains authoritative.

`api/pipe.py` now accepts explicit `protocol_version` (default 1) for startup and
listening; this small dependent integration change is included in this round.
No frozen-v1 schemas or release metadata changes. The schema and codec are in
`contracts/schemas/desktop-v2/desktop.schema.json` and `contracts/desktop_v2.py`.
Both startup.required_capabilities and listening.capabilities must contain
`desktop.owner_watch`; all integer fields reject float/exponent spellings.

Verification: the combined lifecycle/HTTP/pipe/bootstrap/v1/v2 suites pass
**53 tests**, no skips. This includes 3 desktop-v2 contract tests, 7 owner boundary
tests and 5 actual Node-owned backend integration tests. Real Windows child tests
cover CRT fd3, duplicate stdin object rejection, regular file/invalid handle,
noninheritability, EOF/payload, cancelled watcher cleanup with no reader thread,
v2 signed handshake, frozen HTTP-v1 readiness/safe exit, no downgrade, restart,
and started-Run claim retention. The database-lock test keeps a real SQLite write
transaction open across parent-pipe EOF: the backend exits after the bounded
cancel-intent failure and local stop, without a false shutdown evidence row;
the data-directory lease is available only after cleanup, and restart succeeds.
Six changed production modules pass strict `mypy --no-incremental`. A follow-up
UTF-16 rejection regression passes, retaining strict UTF-8 protocol bytes.

Owned additions: `api/owner.py`, `contracts/desktop_v2.py`,
`contracts/schemas/desktop-v2/desktop.schema.json`,
`contracts/tests/test_desktop_v2.py`, `tests/api/test_owner.py`,
`tests/integration/test_owner_bootstrap.py`. Owned changes: `api/desktop.py`,
`api/pipe.py`, `bootstrap.py`, `__main__.py`, this status file. No commit made.
Root still owns public schema release/baseline/package-data and C integration.
Tests load actual workspace Python code using the base interpreter; C's separate
installed-wheel tests establish deployment packaging, not these component tests.

## Historical Review (Fixes Already Committed)

Review owner: `/root/lifecycle_review`. Read-only production review; no production
or test edits and no commit. Findings reproduced on Windows / Python 3.12.

## Findings Requiring Fix

Follow-up review 2026-12-06: finding 1 is fixed and verified. Finding 2's missing
PK/default/nullability/index/collation variants are fixed, but full compatibility
validation still has the residual constraint gap detailed below.

1. **P2: a transient shutdown failure permanently disables retry.**
   `runtime/desktop_runtime.py` `request_shutdown` returns immediately for the
   original request ID, and `_start_shutdown` only creates a task when its field
   is `None`. The completed task is never reset or retried. Injecting one failure
   in `_cancel_intents`, awaiting shutdown, restoring persistence, and posting the
   same request again produces `intent_attempts=1`, `local_stop_calls=1`, no
   evidence references, and `business_flushed=False`. All later polls remain
   draining even for an empty instance. This contradicts the protocol's same-ID
   retry and the desktop timeout/retry behavior. Retry must retain the original
   identity and hold while performing a fresh, serialized cancellation/drain/
   evidence pass; successful durable shutdown should remain idempotent. Also
   cover a first `_stop_local` or evidence-write failure, not only intent failure.

2. **P2: checkpoint compatibility accepts tables missing identity constraints.**
   `bootstrap.py:_checkpoint_preflight` compares only sets of column names.
   Creating `checkpoints` and `writes` with exactly those names but no primary
   keys/NOT NULL constraints passes preflight and `open_checkpoint_store.setup`.
   The saver then changes `journal_mode` from `delete` to `wal`; two real `aput`
   calls for the same checkpoint create two rows because `INSERT OR REPLACE`
   has no conflict target. This permits apparent ready state with incompatible
   storage and breaks deterministic replay. Reproducer used real
   `empty_checkpoint()` plus the real B `TrackedSqliteSaver`; output:
   `{'preflight': 'accepted', 'before_mode': 'delete', 'after_mode': 'wal',
   'same_checkpoint_rows': 2}`. Validate the full supported table signature
   (column types/nullability/defaults and ordered primary keys), reject unexpected
   triggers/views/index definitions as appropriate, and test rejection before WAL
   mutation. Do not infer compatibility solely from column names or quick_check.

### Remaining P2 After Follow-up

The improved `bootstrap.py:_checkpoint_preflight` accepts extra `CHECK`
constraints, which `table_xinfo`/`table_list`/`index_xinfo` do not expose. Rebuild
the real saver's CREATE TABLE definitions with only
`checkpoint BLOB,` changed to `checkpoint BLOB CHECK (0),`; all new signature
checks and quick_check pass. The real saver sets WAL successfully, but its first
`aput` raises `sqlite3.IntegrityError: CHECK constraint failed: 0`. Reproduced
output is `{'preflight': 'accepted', 'journal_mode': 'wal',
'first_checkpoint_write': 'CHECK constraint failed: 0'}`. The `sql` field is read
from sqlite_master but never compared or inspected. Require the full supported
table definition, including constraints/conflict semantics absent from PRAGMAs,
before accepting the file. An exact allowlist/fingerprint of the pinned saver's
supported CREATE TABLE definitions can fail closed without inventing a SQL
parser. Include a rejecting test and preserve the pre-WAL no-mutation assertion.

Shutdown retry review found no remaining issue: callbacks run on the owning
event loop; duplicate posts while a task is active cannot create another task;
failed intent/stop/evidence stages permit a new same-ID pass after completion;
verified success returns the original evidence without another pass. The added
`run.finished` references the same atomic formal result message.

## Verification

Follow-up command (same four suites below): **23 tests passed**, no skips,
including the new retry stages and six incompatible-schema variants. The
remaining CHECK-constraint case was executed as an independent ad hoc real-saver
reproducer with TemporaryDirectory cleanup; it is not yet in the root tests.

`.venv/Scripts/python.exe -m unittest tests.runtime.test_desktop_runtime
tests.api.test_server tests.api.test_pipe tests.integration.test_desktop_bootstrap
-q`: **21 tests passed**, no skips. Existing tests do not cover the two cases
above. Reviewed C's real wheel deployment consumer, which covers nominal startup,
private pipe EOF, ready, missing projection, duplicate owner, safe exit, restart,
and absent capability negotiation; it also does not exercise these failure cases.

No defects found in the reviewed nominal auth/frame/response-flush sequence.
This conclusion is limited to the advertised lifecycle/projection composition.
Unavailable execution APIs and conservative retention of already-started Runs
are documented scope boundaries, not findings in this review.

The ad hoc transient-failure reproducer retained its temporary fixture directory
`C:/Users/24586/AppData/Local/Temp/tmp4tpeq4yh` after unittest cleanup was invoked
outside its runner context. The process has exited; the directory contains only
the generated `.backend.lock` and test `business.sqlite3`, no credentials.
Automatic approval review rejected the explicit recursive cleanup command with
`blocked by policy`; no alternate deletion method was attempted.
