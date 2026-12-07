# C82 Released Repair Integration

This round integrates two released B/C repairs independently from the Send
feature. It does not include the unaccepted native-pagination candidate,
Provider/vault UI, A/B runtime changes or any new generation capability.

## C-BUG-004

RunControlBroker now binds successful answer/approval receipts to the original
target, revision and submitted values/decision in addition to Run/session/root
selection. Mismatch remains unknown/BACKEND_INVALID_RESPONSE with the original
key/body retained. Existing exact schema checks and reference-approval proof
requirements remain. The two affected fixtures now return the original answer
or denial rather than an unrelated schema-valid receipt.

The original repair author's seven failing counterexamples, final83 tests in
4.031s and intermediate failures are preserved in
docs/implementation/bugfix-control-receipts.md. C reviewed those exact three
code/test paths, copied the staged blobs into the C81 isolated source, and ran
full main TypeScript followed by the three relevant suites. Compilation passed;
83 tests passed in3.078s without skips. No network or paid requests were used.

The first C integration command omitted DEVFLOW_CONTRACT_PYTHON, causing the
human-interaction and IPC fixture loaders to fail ENOENT before their tests;
47 control cases passed and2 loader cases failed in2.481s. The final command
sets the existing repo .venv-contracts interpreter explicitly. No production
source or assertion was changed for this test setup failure.

## C-BUG-002

Only the test exit-status repair is staged from
desktop/tests/native-generation-dialog.electron.mjs. Cleanup no longer calls
app.quit before the outer error handler, success exits0 and failure exits1.
The test-only --verify-failure-exit switch creates a hidden original window and
throws TEST_EXPECTED_ENTRY_FAILURE inside its original try/finally. The120s
watchdog and normal cancellation assertions remain unchanged. Native paging,
Screen injection and formatting changes are excluded.

The actual Electron child ran this staged fixture against the original stable
NativeGenerationDialog in the isolated source. It exited1, signal null, emitted
the expected failure and never emitted native_prompt_opening. Therefore no
native prompt, credential read or upload occurred. The child fully exited. Its
private test profile remains under .local/c82-failure-exit-profile; no recursive
cleanup bypass was attempted after the earlier tool-policy denial.

## Scope

Both source repairs are integrated by this C82 commit. Installed distribution
acceptance is separate; C62 remains the installed baseline. C-BUG-003's native
presentation requirement was superseded by the user, but the replacement
Send/vault/loop-only/conversation workflow is still under implementation.
