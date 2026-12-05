# Round 13 patch review

No actionable defect found in the reviewed patch implementation and integration
hooks as of 2026-12-06. This is a review of the current uncommitted Round 13
implementation, not acceptance of the complete A3b/G2 workflow.

## Reviewed boundaries

- `runtime/patches.py`: exact approved argument/policy/path scope, latest approval
  revision and confirmed original graph consumption before reservation; immutable
  preflight images and manifest; per-file committed intent before real Windows
  writes; root/parent/file identity and content checks; no transaction spanning
  filesystem mutation; durable result before proceeding to another file.
- `runtime/tools.py`, `runs.py`, `inputs.py`: explicit exact-ToolRef write opt-in,
  shared reservation and result ledger, cancellation with worker drain, unchanged
  pause/guidance semantics for a reserved call, and atomic retirement of
  undispatched plans when an input supersedes them.
- `0015_patch_journal.sql`: populated schema-14 upgrade preserves call, audit,
  observation and invalidation facts/rowids; foreign keys and old trigger
  behavior survive rebuilding; rollback preserves the original schema;
  authorization and file journals retain immutable identities and terminal facts.
- `runtime/native_patch_catalog.py`: initially disabled immutable definition,
  bounded closed schemas, explicit write requirements, reuse after restart,
  and rejection of replacing an existing version with a different implementation.

## Verification

Executed independently on Windows with the project `.venv`:

```text
python -m unittest tests.runtime.test_patches tests.integration.test_patch_gateway -q
22 tests passed in 149.793s; no skips.

python -m unittest tests.runtime.test_native_patch_catalog -q
4 tests passed in 21.811s; no skips.
```

These exercise real nested Human graph consumption, dual SQLite stores and
Windows writes, including stale target/root, expired/denied/unconsumed/newer
approval, revoked tool, pause/guidance, partial cancellation/deadline, missing
images, before-intent and post-write SQLite failures, lost/invalid post-write
results, real adapter post-read failure, restart result reuse, create/delete and
UTF-16 preservation. Storage or observation uncertainty retains the conservative
call slot and stops subsequent writes instead of silently retrying them.

## Remaining scope

Full Run baseline/Git, undo, process execution, production approval redaction,
source provenance and A6 reconciliation remain explicitly outside this patch
round. In particular, retaining `unknown`/`started` evidence is verified here;
automatically resolving those states after a process crash is not. This review
does not enable production write capability or claim those later workflows are
complete. No production or test files were edited by this review.
