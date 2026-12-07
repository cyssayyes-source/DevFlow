# Terminal tool component handoff

Date: 2026-12-07. These components are not production-enabled tools.

## Components and ownership

- `tools/terminal.py`: `ExecuteShellTool` delegates the exact prepared spec and
  committed reservation to the existing foreground implementation. `GitTools`
  uses C's fixed `GitObserver` and separately reserved `SupervisedGitRunner`.
- `tools/terminal_contracts.py`: independent v1 input/output schema proposals.
  No frozen contracts, runtime owners, dependencies or C adapters are edited.
- `git_status` returns bounded structured NUL-porcelain records, HEAD/index
  facts and explicit omitted/excluded coverage. Path authorization precedes
  scope observation and filters listing results before exposure.
- `git_diff` returns restricted `GitDiffFacts.raw_diff`. A must save the exact
  bytes, verify same-Run artifact ownership, then call `native_observation(ref)`.
  The method checks classification, captured hash and byte length.

## Exact diff scope is a missing production capability

Git literal pathspecs still recurse through historical directories. A missing
path cannot be assumed to be one deleted file. Even an existing regular file can
replace a directory recorded in HEAD/index, so one current `stat` is insufficient.
The tool rejects missing paths with `GIT_DIFF_SCOPE_UNVERIFIED` before invoking
Git. It also requires an injected `ExactGitDiffScope.hold(comparison, paths)`
context manager from the trusted owner; no default implementation is provided.

C/A must implement this ordinary capability over the exact original workspace
and comparison sources. It must prove every selected path is a single file in
the relevant tracked sources, reject descendant expansion, and retain the
HEAD/index identities and versions for the entire observation. Rechecking only
after Git reads content does not satisfy authorization-before-read. The capability
cannot trust a model path assertion, a current file stat or an unlocked inventory.
No current C profile publishes this capability, so production `git_diff` remains
unavailable even for existing targets until C/A consume and verify this boundary.

For current files, T retains C's `locked_file` contexts across the complete scope
lease and observation. Windows read handles deny writes/deletion, preserve the
parent chain, and reject changes from regular file to directory between the
initial metadata check and handle acquisition. This is a bounded Windows sharing
guarantee during the call, not a permanent snapshot or generic OS isolation.
Retained current images have a 32 MiB total bound plus C's per-file read bound.
Missing/deleted files and directory-wide comparisons remain unsupported; they
need a separate verified tracked-file/source binding, not a relaxed fallback.

The positive test lease owns a known temporary loose-ref repository, holds actual
HEAD/branch/index handles and inspects fixture-owned tracked names. It is a test
implementation, not a production Git profile or complete integration delivery.

## Remaining integration

- A installs independent immutable definitions and exact implementation digests
  in the trusted management transaction, initially disabled. Gateway reservation,
  original approval, journal/result publication and recovery remain with A.
- `runtime/processes.py` consumes only `process.prepare/execute`; a new explicit
  binding may inject `ExecuteShellTool(ForegroundProcessTool(backend))` while
  retaining the original process journal, output artifacts, disposal and unknown
  evidence. The current C backend verifies direct argv only; interpreter shell
  mode is explicitly unavailable. Background execution and manage_process require
  A's resource ledger and B's graph gates and are not enabled here.
- Git output still passes C's strict UTF-8 text profile. Binary patches and
  non-UTF-8 raw diff acquisition are not implemented or claimed. A separate C
  byte-output/profile proposal is required before promising those formats.

## Verification

The first hardened 16-case run had one test expectation mismatch: Windows'
non-directory open rejects a swapped directory as `FILE_ACCESS_CONFLICT` before
the later explicit type check. The refusal/no-Git/content-preservation assertions
passed; the test now checks the actual adapter's exact error code. No production
checks or authorization requirements were relaxed.

Final named-tool suite: `.venv/Scripts/python.exe -m unittest
tests.tools.test_terminal -v` passed all 16 cases in 7.984 seconds without skips.
This includes actual supervised Windows Git/process work and four additional
deleted-directory/history/type-race/held-handle cases. Strict normal-import mypy
passed both production modules; scoped whitespace checks passed. The prior
32-case process/Git regression remains valid for its earlier component version;
it is not reported as a rerun of this scope-lease hardening.

Final review fixes original-argument mutation during trusted access callbacks:
status/diff now own their complete parameter snapshots before any callback.
New terminal/Git limit fields also reject integral floats before platform I/O.
The final 19 cases passed within the 86-case affected run in 14.356s, without
skips, including actual public/secret Git changes and callback mutation refusal.
The user's first interpreter is Windows PowerShell 5.1 with original-script and
actual-exit-code behavior; C70/C71 evidence and remaining environment/encoding/
Gateway requirements are recorded in tool-powershell-handoff.md.
