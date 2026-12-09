# A-BUG-015: Selected Interpreter Environment Binding

Date: 2026-12-09. This is the A1/A2 bugfix writer's evidence. The reporter-owned
intake and its original failed acceptance history are unchanged.

## Authorization And Scope

The user approved sampling and freezing the selected project interpreter before
human approval, then comparing execution and current applicability with that
baseline. The backend interpreter is not evidence for a different interpreter.

The new mode applies to newly prepared frozen unittest selectors. Direct legacy
validation requests retain parent comparison. Historical requests and validation
records are not rewritten or automatically upgraded. A-BUG-013 remains open;
this repair does not change its timeout or dispatch validation.

## Implementation

- The selected executable runs the original report runner with an additional
  `--environment-only` flag. This branch samples environment facts without test
  discovery, test-module imports or report-file creation.
- A separate original Windows Job owns each probe. It uses an exact local
  reservation, bounded stdout, a deadline and cleanup through the existing
  Windows execution backend. Probe approval is not test-execution approval.
- The probe verifies its original PID/creation time, stopped process tree,
  drained writers, exit status, nonce, exact argv and selected executable and
  runner hashes. Invalid, missing, truncated, foreign or stderr-contaminated
  output refuses preparation. Interpreter and runner bytes are checked again.
- The full probe binding is included in the canonical validation request before
  its existing hash/seal and original human approval. Request replay reuses the
  original baseline. The actual test still requires its original durable process
  authorization and approval consumption.
- The evidence collector compares the test child's before/after fingerprints
  with the frozen selected-interpreter fingerprint. A difference adds
  `CHILD_ENVIRONMENT_DIFFERS_FROM_EXPECTED`; legacy requests still use
  `CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT`.
- Parent environment documents remain in the original evidence closure. For
  bound requests, parent dependency-inventory incompleteness is diagnostic:
  dependency completeness is assessed from the bound child. Unverified parent
  process identity, observed parent changes and child/parent host-scope checks
  still block acceptance. Selected-child uncertainty is never discarded.
- Current applicability probes the same selected interpreter again and compares
  it with both the baseline and recorded child observations. Environment or runner
  drift, unavailable probes and incomplete reports remain inconclusive.
- The production ToolCycle awaits Gateway-owned preparation workers. Local stop
  and cancellation fence the probe; drain waits for the worker and original Job
  cleanup. Cancellation cannot detach a running probe or publish a fresh approval.

The durable observation record intentionally retains `validation_status =
inconclusive`: collection is not an acceptance decision. Only a subsequent,
current applicability assessment can report `passed`. The positive test verifies
that the existing completion-policy recheck accepts that assessment; it does not
claim to complete a whole Run or install the desktop application.

## Actual Acceptance

All commands use the existing `.venv/Scripts/python.exe` from the repository.
Tests use private copies of the real Windows interpreter and installed dependency
files. The positive fixture excludes the shared editable installation and the
repository-root egg-info; it does not replace environment facts with passing mocks.
The SDK mapping test uses its existing offline response and original verifier,
approval, process journal and Windows backend. No paid request or real credential
is used.

| Command / Scope | Result |
| --- | --- |
| `-m unittest tests.integration.test_validation_child_environment tests.integration.test_frozen_validation_calls -v` | 14 passed in 109.505s, no skips. |
| `-m unittest tests.tools.test_validation_evidence tests.tools.test_validation_environment tests.tools.test_unittest_report -v` | Original 31 cases passed in 67.590s, no skips. |
| Two additional bound-parent identity/change cases plus the original SDK positive case | 3 passed in 55.010s, no skips. Includes the final parent-change preservation adjustment. |
| `-m unittest tests.runtime.test_tool_cycle tests.integration.test_mapped_tool_cycle tests.integration.test_architecture -q` | 14 passed in 167.133s, no skips. |
| `-m unittest tests.integration.test_process_validation tests.integration.test_validation_applicability tests.integration.test_validation_requirements tests.adapter_contracts.test_runtime_validation tests.runtime.test_workspace_validation tests.api.test_workspace_validation tests.integration.test_workspace_validation_start -q` | 56 passed in 601.147s, no skips. Legacy records, quotas, revocation, process cleanup, both execution factories, backup and policy/API compatibility remain covered. |
| Strict `-m mypy --no-incremental` on the eight changed production modules | Passed. |
| Scoped `git diff --check` | Passed. |

These acceptance invocations cover 117 distinct test cases (118 executions,
because the original SDK positive case was repeated after the final parent-change
adjustment). All acceptance commands completed with exit 0. No test or product
timeout was increased.

The 14 new/updated integration cases prove:

- A healthy separate interpreter yields one actual approved test execution and
  a passed current scope assessment. Receipt replay does not rerun that test.
- The baseline exists before any process authorization or test report. Repeated
  preparation reuses it without another environment probe.
- Import-path drift after approval yields a verified test report but an
  inconclusive assessment. Drift after a successful assessment invalidates current
  applicability while leaving the historical row byte-for-byte unchanged.
- Changing selected dependency bytes without changing its version is detected as
  `DISTRIBUTION_RECORD_MISMATCH`. Editable metadata remains inconclusive.
- Probe output, nonce, argv, request selection and original run/workspace/epoch
  identity refusals remain enforced. A legacy request has no implicit binding.
- The environment-only probe does not import a test module with an import-time
  sentinel or create a report. A blocked startup times out and its Job is disposed.
- Cancellation and local stop hold an actual probe cleanup behind a test barrier:
  Gateway drain returns false until the barrier is released, then the original
  backend has no process/workspace handles and no authorization/request/report was
  published. The event loop remains available to signal stop.

## Retained Development Failures

These failed development runs are not acceptance evidence:

- The first real selector case failed in 23.255s because wire decoding retained
  the nested process identity as a dict. The fix explicitly reconstructs it.
- A 26.462s rerun removed parent mismatch but correctly found editable metadata
  and incomplete backend facts. A 22.910s fixture refinement still found the
  repository-root egg-info. The final fixture avoids both sources of editable
  metadata; the separate editable negative remains covered.
- A ten-case 78.875s run had two test errors from reading durable requests before
  planning. Tests now inspect the original prepared request at that stage.
- A five-case 72.408s run incorrectly compared unpublished process-manifest
  artifact IDs across preparation. The assertion now checks the exact frozen
  validation document/hash; durable execution replay is independently checked.
- The first type check after adding async ownership found one redundant cast.
  It was removed and the eight-module strict check passed.
- A standalone diagnostic invoked fixture setup without its asynchronous cleanup
  runner and emitted a temporary-directory lock cleanup warning. The diagnostic
  process exited; all acceptance commands use unittest's normal owned cleanup.

## Limits

Sampling remains non-atomic and controlled-local. Python startup hooks may run
when starting a selected interpreter; this is not an isolation boundary. The
existing selected-distribution and file-attestation limits remain. An environment
that cannot be fully verified does not gain passed status from this repair.

No other chat was messaged. This round does not commit the shared dirty worktree
or change the unrelated SQLite follow-up repairs.

## Source Snapshot

The shared worktree HEAD at this snapshot is
`3fba5bde821c10dc65763cc2a34cb96ae82af719`. These hashes identify this writer's
candidate; unrelated worktree changes are outside this acceptance.

| File | SHA-256 |
| --- | --- |
| `backend/src/devflow/runtime/validation_child_environment.py` | `2807913D18162681266C8C285D5316F4A35A67D6948E77625CBFCC1B85AEB919` |
| `backend/src/devflow/runtime/validation_records.py` | `56242AAD5418C3D9538CBDAB6DA1A830298A750166AFF46C493BF551403D0EB2` |
| `backend/src/devflow/runtime/validation_applicability.py` | `0FC016D78E14E2AB70AA971C0E61D314225C4281AB90E62F70A02DEBAD40BC4D` |
| `backend/src/devflow/runtime/validation_tool_calls.py` | `DDC80FC7C7441BFFBF8C4B75725D8190C1A7092732975451F4AAA34AE174AAE8` |
| `backend/src/devflow/runtime/tool_cycle.py` | `FF06C3965DD858A5264B9786E805C2010E8DB8F01138A13EC4F9A21117D8E6A2` |
| `backend/src/devflow/runtime/tools.py` | `2C4D6146A925D6AB4D61DA5C0BEFAA8525A873DF574C1AE1F8F6F11B67045956` |
| `backend/src/devflow/tools/validation_evidence.py` | `58C7D8CE079E3EB83D528682056780EB53F5A96B13895FD1EC35A4B0E66EF8D8` |
| `backend/src/devflow/tools/unittest_runner.py` | `54CEB0730E2E696E2EF236DA9E72614E8D39D59B36544939F56F6BD59154842E` |
| `tests/integration/test_validation_child_environment.py` | `458D848CAD77058CB99452FEA0BB16901BCA95DE519CE8B3F7D260135F39A66F` |
| `tests/integration/test_frozen_validation_calls.py` | `3EBE290BEE788C123D2C463C901D8BE6D81E501F6BD475E13B055C20CCBC377F` |
| `tests/integration/test_process_validation.py` | `E2D7D9DFAF59569B224D49BDAC8FC6CA76A3C5B091C6F372076E2CD565A03688` |
| `tests/integration/test_mapped_tool_cycle.py` | `5EBBF2887E1AC642A57D62BB866A110A68A6553F82EAD3B9FA9F4D28B1B64A7F` |
| `tests/runtime/test_tool_cycle.py` | `41798FA0D3337DEB55C0D1D83D9BCB95F29E51F786286E2978359B2B587D131A` |
| `tests/tools/test_validation_evidence.py` | `24D2C29A3FB73F826ADDA5ABF9B0415C928DC1E669C816D4F84CBD3069D34858` |

## Follow-Up: Preparation Failure During Cancellation

Date: 2026-12-09. Subsequent inspection found a defect in the async preparation
added above: after a caller cancellation, `task.exception()` was retrieved and
discarded. A worker's original storage failure became `CancelledError`. Without
cancellation the error propagated, but this entry did not close the health gate.
This is an additional A-BUG-015 candidate defect, not an A-BUG-013 timing fix.

The correction changes only `runtime/tools.py` production behavior. After joining
the original preparation/cleanup worker, storage, SQLite and artifact failures
take priority over cancellation and propagate as the original exception object.
They close the existing shared health gate with `TOOL_STORAGE_UNAVAILABLE` and
stop the Gateway. A previously recorded storage-fault reason is preserved.
`IdempotencyConflict` is handled separately: it remains a caller conflict and
does not fault storage. Ordinary admission refusal and successful cancellation
retain their original behavior. No timeout, approval, schema, model dispatch or
process-stop evidence requirement was changed.

Reproduction and verification use the existing `.venv/Scripts/python.exe`:

| Invocation | Result |
| --- | --- |
| New `tests.integration.test_validation_preparation_failures` against the preceding production candidate | Six cases in 18.114s; five failed. Repeated cancellation replaced three storage-error families and an idempotency conflict with `CancelledError`; the uncancelled storage failure left health healthy. |
| `-m unittest tests.integration.test_validation_preparation_failures tests.integration.test_frozen_validation_calls -v` after the correction, before adding the final three cases | 13 passed in 138.927s, no skips. Includes the original offline SDK/approval/Windows execution positive, environment drift, incomplete evidence, and real probe cancellation/stop cleanup. |
| Three additional targeted cases: preserved prior fault reason, ordinary admission refusal, real corrupt source artifact | 3 passed in 10.904s, no skips. |
| `-m mypy --no-incremental backend/src/devflow/runtime/tools.py` | Strict normal-import check passed. |
| Scoped `git diff --check` | Passed. |

The new failure tests hold the original worker behind an explicit thread barrier
and cancel the caller twice. Gateway ownership remains busy until the worker is
released and joined. No validation request, capture, result, tool call or process
authorization is published, and the original workspace claim remains retained.
SQLite/artifact exception routing is injected in those barrier cases; this is
not evidence of physical disk failure. The additional corruption case modifies
an actual private fixture artifact's bytes and uses the real store verifier. It
proves that corruption faults health before any environment probe or test start.

All commands completed. This follow-up covers 16 distinct passing cases. The
preceding 117-case acceptance and source hashes are retained as historical
evidence; the updated candidate hashes for this correction are:

| File | SHA-256 |
| --- | --- |
| `backend/src/devflow/runtime/tools.py` | `1606F57515DA8D3EF44FDE9762B7E5A3C80883CACEF10BB71E20B91FA6ACD05A` |
| `tests/integration/test_validation_preparation_failures.py` | `10BA657184B7256CB04816E709192B89417B1B475CAA7946232ACB512758D0AE` |

The reporter-owned intake remains unchanged. No other chat was messaged and no
commit was created. A-BUG-013 remains open: its original 10-second synchronous
interval has not been established by this round, and its sending checks remain
unchanged.
