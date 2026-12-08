# A107a Historical Logical Preparation Receipts

## Published Boundary

`LogicalModelSteps.read_receipt(tx, identity, request, *, document, maximum)`
reuses the existing logical preparation validator without current-owner
admission. The caller must reconstruct `document` and `maximum` from verified
original records. This is a historical read primitive, not permission to count,
prepare, adopt or send. The existing `prior()` still calls `_request()` first
and retains its original identity, owner, graph and source-record checks.

The shared validator checks the original receipt scope/key/request hash,
response status and exact preparation, including decision reference, limits,
step fingerprint and ordinal. A missing receipt with an existing step is
corruption. A typed limit cannot become a prepared step. It writes no SQL and
does not recreate missing facts. Mutable step state, attempt state and current
owner are deliberately outside this historical check.

This extraction supports the A108 draft's historical adoption loader. The
loader now reconstructs the original successor preparation command and compares
the entire verified preparation to its saved link. Its previously reported
static integrity gap is closed in the isolated candidate. Full A107 preparation
and A108 adoption remain unpublished, pending B137's actual state10 compiler
and original readers; this commit does not enable them.

## Verification

A clean detached `b61cba6` checkout contained only the shared validator change
and the new test file. Imports were explicitly checked to originate there.
The combined suite ran 18 cases in 48.884s: three new historical cases, eleven
original logical-preparation cases and four architecture cases. Seventeen
passed; one new corruption subcase incorrectly queried an already failed UoW
after the expected request-hash conflict. The production validator correctly
rejected the conflict. The test now compares the original SQLite connection's
`total_changes` without executing more SQL in that failed transaction. The
affected test passed separately in 2.697s; all 18 distinct cases are therefore
verified, with no skips. No unaffected matrix was repeated.

The three new cases cover:

- Original history remains readable after an owner change, while executable
  replay still rejects the changed owner; no receipt or model I/O is created.
- Missing receipt, wrong request hash/scope/status, malformed response,
  changed ordinal/maximum/decision/limits and step fingerprint are rejected
  without reconstruction. Each fault is rolled back to the original record.
- The original N+1 typed limit reads repeatedly without a new step or receipt;
  changing its response status cannot turn it into a preparation.

Strict nonincremental mypy passed for `logical_steps.py`. Repository-normalized
source/test blobs match the isolated copies. Whitespace checks passed. An
independent final static review found no remaining definite issue in the
extraction or A108's added original-receipt check; it did not run tests or
validate the actual adoption graph. All test commands and the review ended.

Commands used the main virtual environment with isolated imports:

```text
python -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(name) for name in ("tests.runtime.test_logical_receipt_history","tests.runtime.test_logical_preparation","tests.integration.test_architecture")); result=unittest.TextTestRunner(verbosity=2).run(suite); sys.exit(not result.wasSuccessful())'
python -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.runtime.test_logical_receipt_history",defaultTest="HistoricalPreparationReceiptTests.test_missing_or_changed_original_receipt_is_never_reconstructed",verbosity=2)'
python -m mypy --strict --no-incremental backend/src/devflow/runtime/logical_steps.py
```

These are real SQLite and original preparation-service tests with explicit
SQL Run fixtures. They make no model request or credential read. They do not
claim an actual state10 link, adoption, post-send consumer, production Owner,
desktop flow or B6 completion.

## Parallel Work

A107 remains in `codex/a107-successor-preparation`; A108 remains in
`codex/a108-compaction-adoption`. Their production candidates are not copied
to main by this round. A1 retains the original preparation/adoption/source
work. A2's tool, indexing, validation and telemetry integration remains
separate; its settlement hunks must preserve the preparation work in models.

Migration `0045_compaction_adoptions.sql` remains reserved for A108. A2's
reported `0046_workspace_validation_policies.sql` allocation does not conflict.
Both candidates must be integrated in migration order; this prerequisite
commit adds no migration and does not apply either candidate to user data.

Only the validator, its test and two A progress/evidence documents belong to
this commit. Other shared edits and staging are preserved. No dependencies,
public contracts, production profiles, CLI selection, paid calls or shared
distribution change. The overall A objective remains active.
