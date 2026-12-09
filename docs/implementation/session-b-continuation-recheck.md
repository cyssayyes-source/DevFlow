# B159 Continuation Cancellation Recheck

2026-12-09, shared main at `a37ccf7`. No worktree was created. This consumes
the existing A113 state12 continuation test rather than duplicating its matrix.

## Actual Result

The unchanged
`CompactionContinuationTests.test_cancelled_dispatch_retains_reader_until_original_worker_ends`
passed: one test, 63.205 seconds, no skips. Its original offline summary request,
two SQLite stores, tracked saver and graph coordinator ran on current workspace
source. No real credential or paid model request was used.

The test blocks the original verification worker, cancels the dispatch caller,
and checks that the reader remains live and capture refuses. Termination drain
times out while that worker is blocked. After release and join, termination
drain succeeds, strict drain remains false, exactly one unknown graph segment
remains, and the selected immutable business rows and original send count are
unchanged. Fixture cleanup completed and the process exited zero.

This resolves the outstanding recheck on this workspace. It does not establish
why an earlier drain assertion failed, prove latency or old-owner recovery, or
enable fallback preparation/send, production compaction or B6.

## Environment And Reproduction

The main virtual environment is absent. System Python could not collect the
test because aiosqlite was absent; pytest was also absent from the old isolated
environment. This test uses unittest, which requires no pytest installation.
The existing desktop runtime provides Python and installed dependencies, while
the first import paths explicitly select current main source and tests:

```powershell
& desktop/.backend-runtime/python/python.exe -c "import sys,unittest; sys.path[:0]=['backend/src','.','desktop/.backend-runtime/application']; unittest.main(module='tests.runtime.test_compaction_continuation',defaultTest='CompactionContinuationTests.test_cancelled_dispatch_retains_reader_until_original_worker_ends',verbosity=2)"
```

Verified aiosqlite 0.22.1, langgraph 1.2.25, langchain-openai 1.8.7 and
langchain-deepseek 1.2.1. `devflow.__file__` resolves to main's backend/src.
No dependency, lockfile or desktop runtime file was changed. This is a source
test using existing dependencies, not installed-application acceptance.

Main contained other chats' uncommitted changes, including model_dispatch.py
and models.py. They were neither modified nor committed by B. Post-run SHA-256
values below identify these bytes; they are not an assertion of a clean commit
test or a pre/post immutability measurement:

| File | SHA-256 |
| --- | --- |
| backend/src/devflow/runtime/models.py | 26d9cc8247a4ce1778234fdf98dd2e1fd9c295a42143b3ad1a968e2c8087d2e5 |
| backend/src/devflow/runtime/model_dispatch.py | 12d04aa74016f75ca6fb35bc23f468fe130a0eb6044595fdf5a5331f65984d76 |
| tests/runtime/test_compaction_continuation.py | ab1b43cdc4f352e4876556fa274442388e7a18fd5705625e4a2406fa1c063806 |
| backend/src/devflow/runtime/dispatch.py | 9dbe8f22a28432cfe23c04f9a843f0b28d605961ab5254e794f206274475ffc4 |

Asyncio reported a 12.547-second synchronous send-task interval during setup.
The pass therefore does not close B-BUG-004 or any responsiveness requirement.
