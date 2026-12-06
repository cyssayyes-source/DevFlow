# Parent-bound workspace access (Round 45)

WindowsWorkspace now traverses every component from the retained volume/parent
handle with NtCreateFile, opens reparse points without following them, refuses
reparse traversal and verifies the actual opened name. Existing file identity,
exact spelling, hardlink, Unicode, journal and before/after-image checks remain.
File creation still uses create-only disposition; an existing file is not replaced.

## Confirmed Defects

The old implementation retained directory handles but opened children by their
full paths. Directory sharing does not prevent all attribute changes. In owned
temporary directories, an attribute-only directory redirection after parent
validation could create a file in a different directory or expose its contents.
Restoring the original directory before the read returned did not prevent this.

The two regressions were run against the committed pre-fix module loaded only in
memory. Both failed as expected: the outside file existed, and the redirected
read returned instead of being rejected. Current files were not reverted. The
same cases pass against the new implementation, including locked metadata reads.

## Native Operations And Consumers

Only the local volume root is opened by full path. Child traversal, ordinary
file opens, create/delete/write handles and metadata opens use the original parent
handle. UTF-16 name lengths are checked before constructing native strings. Each
returned handle is checked before ownership transfer, and failure closes it.

Directory enumeration uses bounded 64 KiB FileIdBothDirectoryInfo pages from the
held directory. Names are validated; metadata is read only when a consumer asks
for it after its existing access guard. DirectoryScan rejects use after its context
ends. Metadata uses Python os.fstat on a duplicated original handle, preserving
the original Python volume/file identity representation, timestamps and link count.

Read/list/search, input-manifest samples, selected Python environment files,
validation root checks and the Git profile's metadata scan now consume these
operations. The manifest retains its parent hold across before/read/after samples.
Traversal budgets, sticky uncertainty, output limits and restricted evidence
classification remain with their existing owners. Git process execution still
uses its existing fixed profile and supervised reservation path.

## Verification

- 66 workspace, Git, read-only, manifest and environment component cases passed
  in 9.753 seconds without skips. They include four new native cases: redirected
  create, redirected read/locked read, directory/stat binding, and multi-page
  Unicode enumeration with exact Python metadata and post-context refusal.
- Nine actual Windows validation collector cases and twenty patch Gateway cases
  passed. Their combined command also contained a nonexistent test_native_readonly
  module, so that command was correctly nonzero (29 passed, one loader error).
  The actual test_readonly_gateway suite then passed all seven cases in 36.534s.
- After the final environment stat changes, two actual approved validation ledger
  cases passed in 17.953s: complete restricted document closure and original-
  candidate settlement after transactional rollback.
- Nonincremental strict mypy passed all six modified production modules. Focused
  whitespace checks passed. All command sessions and test-owned processes exited.

```powershell
.venv/Scripts/python.exe -m unittest tests.workspace.test_parent_handles tests.workspace.test_windows_workspace tests.workspace.test_git_observer tests.tools.test_readonly tests.tools.test_input_manifest tests.tools.test_validation_environment tests.tools.test_process.GitToolTests -q
.venv/Scripts/python.exe -m unittest tests.tools.test_validation_evidence tests.integration.test_readonly_gateway tests.integration.test_patch_gateway -q
.venv/Scripts/python.exe -m unittest tests.integration.test_process_validation.ProcessValidationTests.test_exact_approved_request_precedes_real_start_and_all_raw_documents_close tests.integration.test_process_validation.ProcessValidationTests.test_result_transaction_rollback_retries_original_candidate_only -q
```

## Integration Handoff

A's native catalogs hash implementation sources. Existing persisted definitions
must not be rewritten to match these changes; a future product upgrade needs new
immutable native tool versions and catalog migration. This also applies to the
Round 44 process-source change. No catalog version, frozen schema, bootstrap
capability, installed runtime or distribution was changed by this round.

These are file-access and evidence-boundary fixes. They do not establish OS
isolation for arbitrary commands, complete lifecycle backup/recovery, public
desktop control, current machine acceptance or fixed-build G3 release.
